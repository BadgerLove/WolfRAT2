"""Global TAC MMR, stats and ranks (global_stats.py, global_panel.py and the hooks in the collector,
the career box, the Linked names window and the web admin) - Dale 2026-12-13.

The hub here is a small fake on 127.0.0.1 that can be down, slow, busy (429) or broken (500); the
real hub is tested against this client in Jointops_64Hz/global-stats/tests/test_end_to_end.py and
the split test.  Nothing here reaches any live service.
"""

import json
import os
import socket
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from wolfrat import career, global_stats as gs, mmr_core
from wolfrat.mmr_rating import Ratings


# ---- a fake hub ---------------------------------------------------------------------------------

class FakeHub:
    def __init__(self):
        self.mode = "ok"               # ok | 500 | 429 | slow | 401 | bad_item
        self.uploads = []              # every item the hub accepted
        self.ips = []
        self.table = {"version": 1, "ratings": {"strength": {"ann": 2.0, "bob": 0.5}, "duels": {"ann": 300, "bob": 300},
                                                "team": {"ann": 12.0}, "main": {"annalt": "ann", "ann": "ann"}},
                      "career": {"ann": {"name": "Ann", "xp": 5000, "kills": 100, "deaths": 50},
                                 "bob": {"name": "Bob", "xp": 900, "kills": 10, "deaths": 90}},
                      "rules": {"maps_out": ["dm-redneckchristmas.npj"], "team_play": True,
                                "ladder": [["Rookie", 0], ["Pro", 1000], ["Ace", 5500]]},
                      "names": {"ann": "Ann", "bob": "Bob"}, "team_stats": {"ann": [3600, 5, 2]},
                      "links": {"groups": [["ann", [["ann", "same network"], ["annalt", "same network"]]]],
                                "apart": [], "together_seen": []},
                      "link_history": [[1.0, "linked automatically (same network)", "annalt", "ann"]],
                      "min_duels": 100, "splits": {"3": {"bob": "bob [s3]"}}}
        self.hello = {"server_id": 3, "name": "Test TAC", "on": True, "seeded_through": None, "held": False}
        hub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, code, obj, extra=()):
                raw = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in extra:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def _gate(self):
                if hub.mode == "slow":
                    time.sleep(1.5)
                if hub.mode == "401" or self.headers.get("X-TAC-Key") != "tac_good":
                    self._send(401, {"error": "This key is not known to the hub."})
                    return False
                return True

            def do_GET(self):
                if not self._gate():
                    return
                if self.path == "/api/v1/hello":
                    return self._send(200, hub.hello)
                if self.path == "/api/v1/table":
                    etag = '"v%d"' % hub.table["version"]
                    if self.headers.get("If-None-Match") == etag:
                        self.send_response(304)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    return self._send(200, hub.table, (("ETag", etag),))
                if self.path.startswith("/api/v1/player"):
                    return self._send(200, {"key": "newbie", "main": "ann", "strength": None, "duels": 0})
                self._send(404, {})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if not self._gate():
                    return
                if self.path == "/api/v1/ip":
                    hub.ips.append(body)
                    return self._send(200, {"ok": True, "entry": {"key": body["name"].lower(), "main": "ann"}})
                if hub.mode == "500":
                    return self._send(500, {"error": "boom"})
                if hub.mode == "429":
                    return self._send(429, {"error": "busy"}, (("Retry-After", "7"),))
                items = body.get("items") or []
                if hub.mode == "bad_item" and any(i.get("local_id") == 99 for i in items):
                    return self._send(400, {"error": "bad"})
                hub.uploads.extend(items)
                self._send(200, {"ok": True, "stored": len(items), "version": hub.table["version"]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def hub():
    h = FakeHub()
    yield h
    h.stop()


def dead_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return "http://127.0.0.1:%d" % port


# ---- match records to send ----------------------------------------------------------------------

def make_matches(path, rounds=3, open_round=False, start=1):
    db = mmr_core.open_db(path)
    now = time.time()
    for i in range(start, start + rounds):
        db.execute("INSERT INTO rounds (id, started, ended, mission, game_type, mode, seconds) VALUES (?,?,?,?,?,?,?)",
                   (i, now - 5000 + i * 100, now - 4900 + i * 100, "AS-Test.npj", 0x10010, "AAS", 90.0))
        for name, team in (("ann", 1), ("bob", 2)):
            db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, xp, kills, deaths,"
                       " counters_json) VALUES (?,?,?,?,?,?,?,?,?)",
                       (i, name, name.title(), team, 90.0, 10 * i, i, 1, json.dumps([0] * 42)))
        db.execute("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (?,?,?,?,?)",
                   (i, now - 4950 + i * 100, "kill", "ann", "bob"))
    if open_round:
        rid = start + rounds
        db.execute("INSERT INTO rounds (id, started, mission, game_type, mode) VALUES (?,?,?,?,?)",
                   (rid, now - 60, "AS-Open.npj", 0x10010, "AAS"))
    db.execute("INSERT INTO sessions (name_lower, name, slot, join_tick, joined, left, ip_hash) VALUES"
               " ('ann', 'Ann', 1, 5, ?, ?, 'h1')", (now - 6000, now - 100))
    db.commit()
    db.close()


def link_for(tmp_path, url, key="tac_good", mmr=True, stats=True, pid=None, mod="revx02", **kw):
    folder = str(tmp_path)
    matches = os.path.join(folder, "wolfrat_matches.db")
    if not os.path.exists(matches):
        make_matches(matches)
    link = gs.GlobalLink(folder, matches, server_pid=lambda: pid, mod_of_pid=lambda _pid: mod, **kw)
    link.configure(use_mmr=mmr, use_stats=stats, key=key)
    link.settings["hub"] = url
    return link


def hello_only(link):
    """The hub says hello (and the first mark is set) but nothing is scanned or sent yet."""
    link._say_hello(link._client_now(), time.time())
    link._ensure_mark()


def run(link, turns=20):
    for _ in range(turns):
        link._next_send = link._next_scan = 0.0
        link.step()


# ---- the queue on disk --------------------------------------------------------------------------

def test_outbox_replaces_waiting_items_and_a_partial_never_replaces_a_final(tmp_path):
    box = gs.Outbox(str(tmp_path / "o.db"))
    assert box.enqueue("round:1", {"v": 1}, final=False)
    assert box.enqueue("round:1", {"v": 2}, final=False)
    assert box.enqueue("round:1", {"v": 3}, final=True, **{"sent:3": 1})
    assert not box.enqueue("round:1", {"v": 4}, final=False)
    rows = box.due(time.time())
    assert len(rows) == 1 and json.loads(rows[0][2]) == {"v": 3}
    assert box.get("sent:3") == "1"
    box.close()
    again = gs.Outbox(str(tmp_path / "o.db"))
    assert again.length() == 1                      # survives a restart


def test_sent_item_is_only_removed_if_not_replaced_while_sending(tmp_path):
    box = gs.Outbox(str(tmp_path / "o.db"))
    box.enqueue("round:1", {"v": 1}, final=False)
    (item_id, _key, payload, _t), = box.due(time.time())
    box.enqueue("round:1", {"v": 2}, final=True)    # the final arrives while the partial is on its way
    box.done([(item_id, payload)])
    assert box.length() == 1 and json.loads(box.due(time.time())[0][2]) == {"v": 2}


def test_backoff_grows_and_stops_at_five_minutes():
    waits = [gs.backoff(n, rand=lambda: 0.5) for n in range(10)]
    assert waits[0] == pytest.approx(5.0) and waits[1] == pytest.approx(10.0)
    assert waits == sorted(waits) and waits[-1] == pytest.approx(300.0)


# ---- sending -----------------------------------------------------------------------------------

def test_only_rounds_that_start_after_the_box_is_ticked_are_sent(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    run(link, 3)
    assert link.mark() == 3                          # the three old rounds stay home
    assert [u for u in hub.uploads if u["kind"] == "round"] == []
    db = sqlite3.connect(link.matches_path)
    now = time.time()
    db.execute("INSERT INTO rounds (id, started, ended, mission, game_type, mode, seconds) VALUES (4,?,?,?,?,?,?)",
               (now - 100, now - 10, "AS-New.npj", 0x10010, "AAS", 90.0))
    db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, xp, counters_json) VALUES"
               " (4, 'ann', 'Ann', 1, 90, 40, ?)", (json.dumps([0] * 42),))
    db.commit()
    db.close()
    run(link, 3)
    rounds = [u for u in hub.uploads if u["kind"] == "round"]
    assert [r["local_id"] for r in rounds] == [4] and rounds[0]["final"] is True
    assert rounds[0]["counts"] == {"mmr": True, "stats": True}
    link.stop()


def test_seeded_server_sends_everything_after_the_import(tmp_path, hub):
    hub.hello["seeded_through"] = 1
    hub.hello["seeded_sessions"] = 0
    link = link_for(tmp_path, hub.url)
    run(link, 5)
    assert sorted(u["local_id"] for u in hub.uploads if u["kind"] == "round") == [2, 3]
    assert any(u["kind"] == "sessions" for u in hub.uploads)
    link.stop()


def test_open_round_waits_until_it_ends(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    make_matches(os.path.join(str(tmp_path), "wolfrat_matches.db"), rounds=2, open_round=True)
    link = link_for(tmp_path, hub.url)
    run(link, 4)
    assert sorted(u["local_id"] for u in hub.uploads if u["kind"] == "round") == [1, 2]
    db = sqlite3.connect(link.matches_path)
    db.execute("UPDATE rounds SET ended = ?, seconds = 50 WHERE id = 3", (time.time(),))
    db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, counters_json) VALUES"
               " (3, 'ann', 'Ann', 1, 50, ?)", (json.dumps([0] * 42),))
    db.commit()
    db.close()
    run(link, 3)
    assert sorted(u["local_id"] for u in hub.uploads if u["kind"] == "round") == [1, 2, 3]
    link.stop()


def test_hub_down_keeps_the_queue_and_says_so_once_then_sends(tmp_path, hub):
    logs = []
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url, log=logs.append)
    hello_only(link)                                      # hello while the hub answers
    link.settings["hub"] = dead_url()                # then it goes away
    run(link, 4)
    assert link.outbox.length() >= 3 and link.answering is False
    assert sum("not answering" in l for l in logs) == 1
    assert "not answering" in link.describe_now()
    link.settings["hub"] = hub.url
    run(link, 4)
    assert link.outbox.length() == 0 and link.answering is True
    assert sum("answering again" in l for l in logs) == 1
    assert sorted(u["local_id"] for u in hub.uploads if u["kind"] == "round") == [1, 2, 3]
    link.stop()


def test_500_waits_longer_each_time(tmp_path, hub, monkeypatch):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    hello_only(link)
    hub.mode = "500"
    waits = []
    for _ in range(3):
        link._next_send = 0.0
        link.outbox.retry_now()
        before = link.wait_clock()
        link.step()
        waits.append(link._next_send - before)
    assert waits[0] < waits[1] < waits[2] and link.outbox.length() >= 3
    hub.mode = "ok"
    run(link, 3)
    assert link.outbox.length() == 0
    link.stop()


def test_429_waits_as_long_as_the_hub_asks(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    hello_only(link)
    hub.mode = "429"
    link._next_send = 0.0
    before = link.wait_clock()
    link.step()
    assert 6.5 <= link._next_send - before <= 8.0
    assert link.outbox.length() >= 3
    link.stop()


def test_slow_hub_is_given_up_on_and_the_queue_waits(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    hello_only(link)
    hub.mode = "slow"
    link._client.timeout = 0.5
    link._client.close()
    link._next_send = 0.0
    before = time.time()
    link.step()
    assert time.time() - before < 8
    assert link.answering is False and link.outbox.length() >= 3
    link.stop()


def test_one_bad_item_is_dropped_and_the_rest_go(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    link.step()
    link.outbox.enqueue("round:99", {"kind": "round", "local_id": 99}, final=True)
    hub.mode = "bad_item"
    run(link, 3)
    assert link.outbox.length() == 0
    assert 99 not in [u.get("local_id") for u in hub.uploads]
    link.stop()


def test_restart_with_a_full_queue_sends_it_all(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    hello_only(link)
    link.settings["hub"] = dead_url()
    run(link, 3)
    waiting = link.outbox.length()
    assert waiting >= 3
    link.stop()
    link.outbox.close()
    again = link_for(tmp_path, hub.url)
    run(again, 4)
    assert again.outbox.length() == 0
    assert sorted(u["local_id"] for u in hub.uploads if u["kind"] == "round") == [1, 2, 3]
    again.stop()


def test_cache_survives_a_restart_with_the_hub_down(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    assert link.view_mmr() is not None
    link.stop()
    link.outbox.close()
    again = link_for(tmp_path, dead_url())
    again.step()
    view = again.view_mmr()
    assert view is not None and view.ratings.value("ann") is not None
    assert view.career("ann").xp == 5000
    again.stop()


def test_bad_key_and_no_key_and_not_tac_do_nothing_and_say_why(tmp_path, hub):
    link = link_for(tmp_path, hub.url, key="")
    link.step()
    assert link.view_mmr() is None and link.describe_now() == gs.NO_KEY
    link.configure(key="tac_wrong")
    link.step()
    assert link.view_mmr() is None and "refused" in link.describe_now()
    link.stop()
    os.makedirs(str(tmp_path / "x"), exist_ok=True)
    other = link_for(tmp_path / "x", hub.url, pid=1234, mod="")
    other.step()
    assert other.tac is False and other.view_mmr() is None and other.describe_now() == gs.NOT_TAC
    assert hub.uploads == []
    other.stop()


def test_mod_from_the_command_line():
    assert gs.mod_of('"C:\\x\\Jointops.exe" /exp revx02 /w /SERVEONLY') == "revx02"
    assert gs.mod_of('"C:\\x\\Jointops.exe" /w /SERVEONLY') == ""
    assert gs.mod_of(None) is None
    assert gs.is_tac("revx02") is True and gs.is_tac("") is False and gs.is_tac(None) is None


def test_unticked_boxes_send_nothing_and_give_no_view(tmp_path, hub):
    link = link_for(tmp_path, hub.url, mmr=False, stats=False)
    run(link, 3)
    assert link.view_mmr() is None and link.view_stats() is None and hub.uploads == []
    link.stop()


# ---- the leaver and addresses -------------------------------------------------------------------

def test_leaver_partial_has_the_same_columns_as_the_final(tmp_path):
    db = mmr_core.open_db(str(tmp_path / "m.db"))
    tracker = mmr_core.Tracker(db, log=lambda t: None)
    t0 = 1_000_000.0
    counters = [0] * 42

    def frame(t, players, over=0):
        return mmr_core.Frame(t, "4010:1", "AS-Test.npj", 0x10010, over, players)

    def player(slot, name, team, kills):
        c = list(counters)
        c[mmr_core.NAMED["kills"] - 1] = kills
        c[mmr_core.NAMED["xp"] - 1] = kills * 5
        return mmr_core.Player(slot, name, 6, team, 100 + slot, c)
    tracker.step(frame(t0, [player(1, "Ann", 1, 0), player(2, "Bob", 2, 0)]))
    for i in range(1, 20):
        tracker.step(frame(t0 + i, [player(1, "Ann", 1, i), player(2, "Bob", 2, 0)]))
    open_round = json.loads(json.dumps(tracker.round))
    partial = gs.partial_item(db, tracker.round, {"mmr": True, "stats": True})
    tracker._save(t0 + 19)
    from_db = gs.round_item(db, tracker.round["id"], False, {"mmr": True, "stats": True})
    assert partial["spans"] == from_db["spans"]
    assert partial["round"]["started"] == from_db["round"]["started"]
    assert partial["round"]["game_type"] == from_db["round"]["game_type"] == 0x10010
    assert open_round["id"] == partial["local_id"]


def test_collector_tells_the_link_when_a_player_leaves_mid_round(tmp_path):
    from wolfrat.mmr_collector import MatchCollector
    col = MatchCollector(str(tmp_path))
    col._db = mmr_core.open_db(str(tmp_path / "wolfrat_matches.db"))
    col._tracker = mmr_core.Tracker(col._db, log=lambda t: None)
    seen = []

    class Link:
        def on_leave(self, open_round, db):
            seen.append(sorted(open_round["spans"]))

        def view_mmr(self):
            return None
    col.global_link = Link()
    c = [0] * 42
    a = mmr_core.Player(1, "Ann", 6, 1, 101, c)
    b = mmr_core.Player(2, "Bob", 6, 2, 102, c)
    f = lambda t, ps: mmr_core.Frame(t, "4010:1", "AS-Test.npj", 0x10010, 0, ps)   # noqa: E731
    for t, ps in ((1.0, [a, b]), (2.0, [a, b]), (3.0, [a])):
        col._tracker.step(f(t, ps))
        col._leavers(f(t, ps))
    assert seen == [["ann|1", "bob|2"]]


def test_address_goes_in_memory_only_never_to_disk(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    link.step()
    link.on_address("Ann", bytes([203, 0, 113, 77]), "h1")
    run(link, 2)
    assert hub.ips == [{"name": "Ann", "ip": "203.0.113.77", "local_hash": "h1"}]
    link.stop()
    link.outbox.close()
    for name in os.listdir(str(tmp_path)):
        if name.startswith("wolfrat_global"):
            with open(os.path.join(str(tmp_path), name), "rb") as f:
                assert b"203.0.113.77" not in f.read(), name


def test_ip_text():
    assert gs.ip_text(bytes([1, 2, 3, 4])) == "1.2.3.4"
    assert gs.ip_text(b"\0\0\0\0") == "" and gs.ip_text(b"") == ""


# ---- the hub's numbers in WolfRAT ---------------------------------------------------------------

def test_view_rating_is_wolfrats_rating_from_the_same_numbers(hub):
    t = hub.table
    view = gs.GlobalView(t, None)
    same = Ratings(t["ratings"]["strength"], t["ratings"]["duels"], main=t["ratings"]["main"],
                   team=t["ratings"]["team"])
    for name in ("ann", "annalt", "bob", "nobody"):
        assert view.ratings.text(name) == same.text(name)
        assert view.ratings.balance(name) == same.balance(name)
    assert view.ratings.value("annalt") == view.ratings.value("ann")


def test_view_career_ranks_and_splits(hub):
    view = gs.GlobalView(hub.table, 3)
    assert view.find("an").xp == 5000                # a part of a name, as !stats does
    assert view.position(5000) == (1, 2) and view.position(900) == (2, 2)
    assert [r.name for r in view.ranks] == ["Rookie", "Pro", "Ace"]
    assert view.career("bob") is None                # bob is a different person on this server
    assert gs.GlobalView(hub.table, 4).career("bob").xp == 900


def test_collector_reads_the_hubs_numbers_only_with_the_box_on(tmp_path, hub):
    from wolfrat.mmr_collector import MatchCollector
    col = MatchCollector(str(tmp_path))
    local = Ratings({"zed": 1.0}, {"zed": 500})
    col.ratings = local
    assert col.ratings is local and not col.links_managed_centrally
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    col.global_link = link
    assert col.ratings is link.view_mmr().ratings
    assert col.links_managed_centrally and col.link_history()[0][2] == "annalt"
    assert col.balance_rating("ann") == link.view_mmr().ratings.balance("ann")
    assert col.team_stats == {"ann": [3600, 5, 2]}
    link.configure(use_mmr=False)
    assert col.ratings is local and col.local_ratings is local
    link.stop()


def test_join_lookup_and_address_answer_fill_in_a_newcomer(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    link.on_address("Newbie", bytes([10, 0, 0, 1]), "hx")
    run(link, 1)
    assert link.view_mmr().ratings.key("newbie") == "ann"     # his network's player


def test_career_box_uses_the_hub_and_its_ladder_and_announces_global_rank_ups(tmp_path, hub, qapp):
    from wolfrat.career_panel import CareerPanel
    said = []
    panel = CareerPanel(str(tmp_path), announce=said.append, chat_limit=lambda: 118)
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    panel.global_link = link
    lines = panel.reply("!rank", "Ann", 118)
    assert "Ann: #1 of 2" in lines[0] and "Pro" in lines[0] and "5k XP" in lines[0]
    assert [r.name for r in panel.ranks()] == ["Rookie", "Pro", "Ace"]
    assert panel.peek("Bob") is None and panel.peek("Ann").xp == 5000
    # Ann has 5000 globally and 0 here; 600 XP of play on this server takes her past Ace (5500)
    slot = type("Slot", (), {})()
    slot.key, slot.name, slot.state = "1:5", "Ann", 6
    slot.counters = tuple([0] * 42)
    panel.tracker.observe([slot])
    c = [0] * 42
    c[career.XP - 1] = 600
    slot.counters = tuple(c)
    panel._settings["announce_from"] = 2
    panel.tracker.observe([slot])
    assert any("Ace" in s for s in said)
    n = len(said)
    panel._ranked_up("Ann", panel.ranks()[2])         # never twice in one run
    assert len(said) == n
    link.configure(use_stats=False)
    assert panel.ranks() == panel._ranks
    panel.shutdown()
    link.stop()


def test_web_admin_shows_the_hubs_rank_and_xp(tmp_path, hub, qapp):
    from wolfrat.career_panel import CareerPanel
    from wolfrat.web_bridge import PhoneBridge
    panel = CareerPanel(str(tmp_path))
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    panel.global_link = link
    bridge = PhoneBridge.__new__(PhoneBridge)
    bridge._get = lambda name: panel if name == "career_panel" else None
    out = bridge._career_fields(["Ann"])
    assert out["ann"] == {"rank": "Pro", "xp": 5000}       # the hub's ladder: Pro from 1000
    panel.shutdown()
    link.stop()


def test_linked_names_window_is_read_only_with_the_hubs_links(tmp_path, hub, qapp):
    from wolfrat.mmr_alts_dialog import LinkedNamesDialog
    from wolfrat.mmr_collector import MatchCollector
    col = MatchCollector(str(tmp_path))
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    col.global_link = link
    dialog = LinkedNamesDialog(col)
    assert dialog.tree.topLevelItemCount() == 1
    assert "managed centrally" in dialog.note_lbl.text()
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0).child(1))
    assert not dialog.separate_btn.isEnabled() and not dialog.link_btn.isEnabled()
    assert "annalt" in dialog.history_list.item(0).text()
    dialog.close()
    link.stop()


def test_panel_greys_the_boxes_on_a_server_that_is_not_tac(tmp_path, hub, qapp):
    from wolfrat.global_panel import GlobalStatsPanel
    link = link_for(tmp_path, hub.url, pid=77, mod="")
    panel = GlobalStatsPanel(str(tmp_path), link.matches_path, link=link)
    link.step()
    panel.refresh_status()
    assert not panel.mmr_box.isEnabled() and not panel.stats_box.isEnabled()
    assert "TAC" in panel.status_lbl.text()
    panel.shutdown()


def test_panel_saves_key_and_boxes(tmp_path, hub, qapp):
    from wolfrat.global_panel import GlobalStatsPanel
    link = link_for(tmp_path, hub.url, mmr=False, stats=False, key="")
    panel = GlobalStatsPanel(str(tmp_path), link.matches_path, link=link)
    panel.key_edit.setText("tac_good")
    panel._save_key()
    panel.mmr_box.setChecked(True)
    saved = gs.load_settings(str(tmp_path))
    assert saved["key"] == "tac_good" and saved["use_mmr"] is True and saved["use_stats"] is False
    panel.shutdown()
