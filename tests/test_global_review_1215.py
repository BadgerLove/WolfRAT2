"""Review 2026-12-15, 04-players (global TAC stats): one test per fault fixed in global_stats.py,
global_panel.py and the career box's global rank-ups.  Fault numbers are the report's
(tmp/wolfrat-review-2026-12-15/reports/04-players.md); G-numbers the global helper's.

Every request goes to a fake hub on 127.0.0.1 (tests.test_global_stats.FakeHub) or to a local socket
that never answers; nothing here reaches the real hub.
"""

import json
import os
import socket
import sqlite3
import threading
import time

import pytest

from wolfrat import career, global_stats as gs
from tests.test_global_stats import FakeHub, dead_url, link_for, make_matches, run


@pytest.fixture
def hub():
    h = FakeHub()
    h.requests = []
    handler = h.httpd.RequestHandlerClass
    get, post = handler.do_GET, handler.do_POST

    def do_get(self):
        h.requests.append(("GET", self.path))
        if getattr(h, "answer", None) is not None and self.path in h.answer:
            code, raw = h.answer[self.path]
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        return get(self)

    def do_post(self):
        h.requests.append(("POST", self.path))
        if self.path == "/api/v1/ip" and getattr(h, "ip_down", 0) > 0:
            h.ip_down -= 1
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return post(self)
    handler.do_GET, handler.do_POST = do_get, do_post
    yield h
    h.stop()


def _rounds(hub):
    return sorted(u["local_id"] for u in hub.uploads if u["kind"] == "round")


def _add_round(path, rid, xp=40, ended=True, spans=True, started=None):
    db = sqlite3.connect(path)
    now = time.time()
    db.execute("INSERT INTO rounds (id, started, ended, mission, game_type, mode, seconds) VALUES (?,?,?,?,?,?,?)",
               (rid, started if started is not None else now - 100, now - 10 if ended else None, "AS-New.npj",
                0x10010, "AAS", 90.0))
    if spans:
        db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, xp, counters_json) VALUES"
                   " (?, 'ann', 'Ann', 1, 90, ?, ?)", (rid, xp, json.dumps([0] * 42)))
    db.commit()
    db.close()


# ---- 2 (G1): a wrong-shaped answer, a damaged file ---------------------------------------------

BAD_TABLES = {
    "null": None,
    "a list": [1, 2, 3],
    "ratings as a list": {"version": 9, "ratings": [1, 2]},
    "career as a list": {"version": 9, "career": [1]},
    "5000 ranks": {"version": 9, "rules": {"ladder": [["R%d" % i, i] for i in range(5000)]}},
}


@pytest.mark.parametrize("what", sorted(BAD_TABLES))
def test_a_wrong_shaped_table_is_refused_whole_and_never_saved(tmp_path, hub, what):
    logs = []
    link = link_for(tmp_path, hub.url, log=logs.append)
    run(link, 2)
    good = link.view_mmr()
    assert good is not None and good.version == 1
    hub.answer = {"/api/v1/table": (200, json.dumps(BAD_TABLES[what]).encode())}
    link._next_pull = 0.0
    link._remote_version = 2
    run(link, 1)
    assert link.view_mmr() is good                       # the last good numbers stay in use
    assert "could not be used" in link.describe_now()
    assert sum("cannot use" in l for l in logs) == 1
    link.stop()
    link.outbox.close()
    again = link_for(tmp_path, dead_url())               # the next start is fine and has the good table
    again.step()
    assert again.view_mmr() is not None and again.view_mmr().version == 1
    again.stop()


def test_one_bad_player_entry_is_left_out_and_the_rest_used(tmp_path, hub):
    hub.table["ratings"]["duels"]["bob"] = None          # 'duels null for one player'
    hub.table["ratings"]["strength"]["cat"] = "strong"   # a strength sent as text
    hub.table["career"]["dan"] = 5                       # a career entry that is a number
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    view = link.view_mmr()
    assert view is not None
    assert view.ratings.text("ann") and view.ratings.text("bob") and view.ratings.text("cat")
    assert view.career("dan") is None and view.career("ann").xp == 5000
    link.stop()


def test_a_damaged_queue_file_never_stops_wolfrat_starting(tmp_path, hub):
    with open(str(tmp_path / gs.DATABASE_FILE), "wb") as f:
        f.write(b"this is not a database at all" * 100)
    link = link_for(tmp_path, hub.url)                   # used to raise DatabaseError here
    run(link, 3)
    assert "was damaged" in link.describe_now()
    assert any(n.startswith(gs.DATABASE_FILE + ".damaged-") for n in os.listdir(str(tmp_path)))
    assert link.view_mmr() is not None
    link.stop()


def test_a_damaged_saved_table_means_no_saved_numbers(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    link.outbox.put_cache("table", b'{"version": 3, "ratings": [1]}')
    link.stop()
    link.outbox.close()
    again = link_for(tmp_path, dead_url())
    assert again._view is None                            # started, no saved numbers
    assert again.outbox.cached("table") is None
    again.stop()


def test_a_huge_answer_is_refused(tmp_path, hub, monkeypatch):
    monkeypatch.setattr(gs, "MAX_ANSWER_BYTES", 200)
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    assert link._view is None and "too big" in link.last_error
    link.stop()


# ---- 4 (G2): a replaced match records file --------------------------------------------------------

def test_replaced_records_are_noticed_said_and_sending_starts_again(tmp_path, hub):
    logs = []
    make_matches(str(tmp_path / "wolfrat_matches.db"), rounds=5)
    link = link_for(tmp_path, hub.url, log=logs.append)
    run(link, 2)
    assert link.mark() == 5
    link._matches.close()
    link._matches = None
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(link.matches_path + suffix):
            os.remove(link.matches_path + suffix)
    make_matches(link.matches_path, rounds=2)            # a new file: rounds 1 and 2
    run(link, 2)
    assert any("replaced or restored" in l for l in logs)
    assert "replaced or restored" in link.describe_now()
    _add_round(link.matches_path, 3)
    run(link, 3)
    assert _rounds(hub) == [3]                           # used to wait until round 6
    link.stop()


# ---- 38 (G4): lookups with the boxes off; 39 (G5): the retick text ----------------------------------

def test_no_lookup_with_both_boxes_off_and_the_box_says_what_a_retick_sends(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    link.configure(use_mmr=False, use_stats=False)
    hub.requests.clear()
    link.lookup("StrangerOne")
    time.sleep(0.5)
    assert hub.requests == []
    run(link, 1)
    text = link.describe_now()
    # Dale 2026-12-16 (round 3): a retick sends only rounds that start after it.
    assert "nothing is sent to the hub" in text and "only rounds that start after that are sent" in text
    assert "stay on this PC" in text
    link.stop()


# ---- 40 (G6): closing never waits for a silent hub ------------------------------------------------

def test_stop_returns_quickly_while_a_request_hangs(tmp_path):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    held = []

    def accept():
        try:
            for _ in range(5):
                held.append(server.accept())
        except OSError:
            pass
    threading.Thread(target=accept, daemon=True).start()
    url = "http://127.0.0.1:%d" % server.getsockname()[1]
    link = link_for(tmp_path, url)
    link.start()
    deadline = time.time() + 5
    while not held and time.time() < deadline:
        time.sleep(0.05)
    assert held, "the link never connected"
    time.sleep(0.3)
    started = time.time()
    link.stop()
    assert time.time() - started < 6.0                   # was ~28.5 s
    server.close()


# ---- 41 (G7): Manual mode ----------------------------------------------------------------------------

def test_manual_mode_sends_nothing_and_asks_nothing_and_loses_nothing(tmp_path, hub):
    quiet = [False]
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url, quiet=lambda: quiet[0])
    link._say_hello(link._client_now(), time.time())
    quiet[0] = True
    hub.requests.clear()
    run(link, 4)
    link.lookup("Someone")
    link.on_address("Ann", bytes([203, 0, 113, 9]), "h")
    run(link, 2)
    time.sleep(0.3)
    assert hub.requests == [] and hub.uploads == []
    assert link.outbox.length() >= 3 and "Manual mode" in link.describe_now()
    quiet[0] = False
    run(link, 4)
    assert _rounds(hub) == [1, 2, 3] and hub.ips             # all of it went afterwards
    link.stop()


# ---- 42 (G8): TAC only, exactly --------------------------------------------------------------------

def test_mod_names_are_matched_exactly():
    assert gs.is_tac("revx02") and gs.is_tac("revx03")
    assert not gs.is_tac("revxmas_mod") and not gs.is_tac("revx") and not gs.is_tac("revx02b")


def test_unreadable_mod_holds_the_uploads(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url, pid=4321, mod=None)
    run(link, 4)
    assert link.tac is None and hub.uploads == [] and link.outbox.length() == 0
    assert gs.MOD_UNKNOWN in link.describe_now()
    link._mod_of_pid = lambda _pid: "revx02"
    link._tac_at = -1e9
    run(link, 4)
    assert _rounds(hub) == [1, 2, 3]
    assert hub.requests and link._client.extra_headers.get("X-TAC-Mod") == "revx02"
    link.stop()


# ---- 43 (G9): addresses --------------------------------------------------------------------------

def test_an_address_waits_through_hub_trouble_until_it_is_taken(tmp_path, hub):
    t = [1000.0]
    link = link_for(tmp_path, hub.url, wait_clock=lambda: t[0])
    run(link, 2)
    hub.ip_down = 8                                       # more than the old 5 tries
    link.on_address("Ann", bytes([203, 0, 113, 77]), "h1")
    for _ in range(40):
        t[0] += 30.0
        run(link, 1)
    assert hub.ips == [{"name": "Ann", "ip": "203.0.113.77", "local_hash": "h1"}]
    link.stop()


def test_ticking_the_box_sends_the_address_of_a_player_already_on(tmp_path, hub):
    path = str(tmp_path / "wolfrat_matches.db")
    make_matches(path)
    db = sqlite3.connect(path)
    db.execute("INSERT INTO sessions (name_lower, name, slot, join_tick, joined, ip_hash) VALUES"
               " ('carl', 'Carl', 2, 5, ?, 'h2')", (time.time() - 60,))
    db.commit()
    db.close()
    link = link_for(tmp_path, hub.url, mmr=False, stats=True)
    run(link, 2)
    link.on_address("Carl", bytes([198, 51, 100, 7]), "h2")     # joined while the MMR box was off
    run(link, 2)
    assert hub.ips == []
    link.configure(use_mmr=True)
    run(link, 2)
    assert hub.ips == [{"name": "Carl", "ip": "198.51.100.7", "local_hash": "h2"}]
    link.stop()


# ---- 44 (G10): the key's shape; nothing raw in the log ---------------------------------------------

def test_a_key_with_a_line_break_is_refused_and_never_reaches_the_log(tmp_path, hub, qapp):
    from wolfrat.global_panel import GlobalStatsPanel
    logs = []
    link = link_for(tmp_path, hub.url, key="", log=logs.append)
    panel = GlobalStatsPanel(str(tmp_path), link.matches_path, link=link)
    panel.key_edit.setText("tac_SECRET PART")             # a pasted message, not just the key
    panel._save_key()
    assert link.settings["key"] == "" and "does not look like a server key" in panel.status_lbl.text()
    assert gs.load_settings(str(tmp_path))["key"] == ""
    link.settings["key"] = "tac_SECRET\nPART"                # a hand-edited file
    run(link, 2)
    assert link.describe_now() == gs.BAD_KEY_SHAPE
    assert not any("SECRET" in l for l in logs)
    panel.shutdown()


def test_network_errors_are_said_in_plain_words():
    assert gs.plain_error(ConnectionRefusedError(10061, "No connection could be made")) == \
        "nothing answers at the hub's address"
    assert gs.plain_error(socket.timeout()) == "no answer in time"
    assert "SECRET" not in gs.plain_error(ValueError("Invalid header value b'tac_SECRET\\nX'"))


# ---- 45 (G11): the hello's growing wait; uploads failing while pulls work ---------------------------

def test_a_failing_hello_waits_longer_each_time(tmp_path, hub):
    t = [1000.0]
    hub.answer = {"/api/v1/hello": (500, b'{"error": "boom"}')}
    link = link_for(tmp_path, hub.url, wait_clock=lambda: t[0])
    for _ in range(60):
        run(link, 1)
        t[0] += 1.0
    hellos = sum(1 for r in hub.requests if r == ("GET", "/api/v1/hello"))
    assert 2 <= hellos <= 6                              # was 60 in 60 s
    link.stop()


def test_uploads_failing_while_pulls_work_do_not_flip_the_log(tmp_path, hub):
    logs = []
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url, log=logs.append)
    link._say_hello(link._client_now(), time.time())
    hub.mode = "500"
    for _ in range(6):
        link._next_send = link._next_pull = 0.0
        link.outbox.retry_now()
        link.step()
    assert sum("did not take the uploads" in l for l in logs) == 1
    assert not any("answering again" in l for l in logs)
    assert "did not take the last upload" in link.describe_now()
    hub.mode = "ok"
    run(link, 3)
    assert link.outbox.length() == 0 and any("takes uploads again" in l for l in logs)
    link.stop()


# ---- 48 (G14): https only; the default address is not written ---------------------------------------

def test_plain_http_to_another_pc_is_refused(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    link.settings["hub"] = "http://stats.example.com"
    link.step()
    assert "not a secure https address" in link.describe_now() and link._client is None
    for bad in ("htps://stats.fmj-squad.com", "stats.fmj-squad.com", "http://192.168.1.5:8801"):
        assert gs.address_problem(bad)
    for fine in (gs.HUB_URL, "http://127.0.0.1:8801", "http://localhost:9"):
        assert gs.address_problem(fine) is None
    link.stop()


def test_the_default_hub_address_is_not_written_into_the_owners_file(tmp_path):
    link = gs.GlobalLink(str(tmp_path), str(tmp_path / "m.db"))
    link.configure(use_mmr=True)
    with open(str(tmp_path / gs.SETTINGS_FILE), encoding="utf-8-sig") as f:
        saved = json.load(f)
    assert not saved.get("hub")
    assert gs.load_settings(str(tmp_path))["hub"] == gs.HUB_URL
    link.stop()


# ---- 49 (G15): '#' in the folder --------------------------------------------------------------------

def test_a_folder_with_a_hash_in_its_name_works(tmp_path, hub):
    folder = tmp_path / "Server #2"
    folder.mkdir()
    hub.hello["seeded_through"] = 0
    link = link_for(folder, hub.url)
    run(link, 3)
    assert _rounds(hub) == [1, 2, 3]
    assert not (tmp_path / "Server ").exists()
    link.stop()


# ---- 50 (G16): waits on a clock that never goes back --------------------------------------------------

def test_waits_use_a_clock_that_never_goes_back(tmp_path):
    link = gs.GlobalLink(str(tmp_path), str(tmp_path / "m.db"))
    assert link.wait_clock is time.monotonic and link.clock is time.time
    link.stop()


# ---- 51 (G17) + 17-core 29: the view, lookups and hello across threads ---------------------------------

def test_lookups_and_new_tables_at_the_same_time_never_raise(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    errors = []

    def add():
        try:
            for i in range(300):
                link._add_lookup("p%d" % i, {"key": "p%d" % i, "strength": 1.0, "duels": 5})
        except Exception as exc:                          # pragma: no cover - the failure being tested
            errors.append(exc)
    th = threading.Thread(target=add)
    th.start()
    for v in range(2, 12):
        hub.table["version"] = v
        link._pull(link._client_now(), 0.0)
    th.join()
    assert errors == []
    link.stop()


# ---- 65 (G18): lookups for unknown players are not kept -----------------------------------------------

def test_a_lookup_with_no_numbers_is_not_kept(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    assert not gs._holds_numbers({"key": "nobody", "strength": None, "duels": 0})
    link._add_lookup("x", {"key": "x", "strength": 1.0, "duels": 3})
    assert "x" in link._lookups
    link.stop()


# ---- 66 (G19): the first round after ticking on an empty server ------------------------------------------

def test_the_first_round_after_ticking_on_an_empty_server_is_sent(tmp_path, hub):
    path = str(tmp_path / "wolfrat_matches.db")
    make_matches(path, rounds=3)
    _add_round(path, 4, ended=False, spans=False)         # the empty open round at the tick
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    assert link.mark() == 3
    db = sqlite3.connect(path)
    db.execute("DELETE FROM rounds WHERE id = 4")         # the collector deletes it ...
    db.commit()
    db.close()
    _add_round(path, 4)                                   # ... and the next round gets number 4
    run(link, 3)
    assert _rounds(hub) == [4]
    link.stop()


# ---- 67 (G20) + 68 (G21): plain status texts; a refused key ----------------------------------------------

def test_a_web_page_at_the_hub_address_is_not_taken_for_the_hub(tmp_path, hub):
    hub.answer = {"/api/v1/hello": (200, b'{"title": "Parked domain"}')}
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    assert not link.usable() and link.mark() is None
    assert "not the FMJ hub" in link.describe_now()
    link.stop()


def test_a_refused_key_is_said_once_and_not_trusted_after_a_restart(tmp_path, hub):
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    assert link.usable()
    hub.mode = "401"
    link._hello_at = -1e9
    run(link, 1)
    text = link.describe_now()
    assert text.count("refused this key") == 1 and "FMJ Discord" in text
    link.stop()
    link.outbox.close()
    again = link_for(tmp_path, dead_url())
    assert again.hello is None and not again.usable()
    again.stop()


def test_trouble_in_the_thread_is_said_in_plain_words(tmp_path, hub):
    logs = []
    link = link_for(tmp_path, hub.url, log=logs.append)
    link.step = lambda: (_ for _ in ()).throw(AttributeError("'list' object has no attribute 'get'"))
    link._stop.set()
    link._stop.clear()
    th = threading.Thread(target=link._run, daemon=True)
    th.start()
    time.sleep(0.3)
    link._stop.set()
    link._wake.set()
    th.join(12)
    assert "went wrong" in link.status and "'list'" not in link.status
    assert len(logs) == 1


# ---- 46 (G12) + Dale's decision: the box text ---------------------------------------------------------

def test_the_box_says_the_hubs_real_rules_and_what_is_sent(tmp_path, hub, qapp):
    from wolfrat.global_panel import GlobalStatsPanel, INTRO, RULES
    link = link_for(tmp_path, hub.url)
    panel = GlobalStatsPanel(str(tmp_path), link.matches_path, link=link)
    assert "IP address" in INTRO and "round records" in INTRO and "FMJ hub" in INTRO
    for words in ("Deathmatch, co-op, Redneck Christmas", "left out of the global MMR", "King of the Hill",
                  "Search & Destroy", "Team Deathmatch", "Deathmatch and Redneck Christmas do count for global XP",
                  "co-op is left out of all the global numbers", "at least 4 players"):
        assert words in RULES, words
    everything = " ".join([INTRO, RULES, panel.mmr_box.toolTip(), panel.stats_box.toolTip()]).lower()
    assert "deathmatch switch" not in everything and "switch" not in RULES.lower()
    assert "new" in panel.mmr_box.toolTip().lower()
    panel.shutdown()


def test_match_records_tooltip_no_longer_says_the_records_only_stay_here():
    import inspect
    from wolfrat import mmr_panel
    source = inspect.getsource(mmr_panel)
    assert "The records stay on this PC" not in source and "also sent to the FMJ hub" in source


# ---- 37 (G3): rank-ups with the stats box ticked ------------------------------------------------------------

class _Slot:
    def __init__(self, name, xp):
        self.key, self.name, self.state = "1:5", name, 6
        c = [0] * 42
        c[career.XP - 1] = xp
        self.counters = tuple(c)


def _career_panel(tmp_path, link, said):
    from wolfrat.career_panel import CareerPanel
    panel = CareerPanel(str(tmp_path), announce=said.append, chat_limit=lambda: 118)
    panel.global_link = link
    panel._settings["announce_from"] = 2
    return panel


def test_a_new_hub_table_during_the_round_no_longer_hides_the_rank_up(tmp_path, hub, qapp):
    hub.table["career"]["ann"]["xp"] = 900                  # Pro at 1000
    link = link_for(tmp_path, hub.url)
    run(link, 2)
    said = []
    panel = _career_panel(tmp_path, link, said)
    panel.tracker.observe([_Slot("Ann", 0)])
    for xp in (80, 160, 240, 320):                          # a new table (nothing new for Ann) after each gain
        hub.table["version"] += 1
        link._pull(link._client_now(), 0.0)
        panel.tracker.observe([_Slot("Ann", xp)])
    assert any("Pro" in s for s in said)                    # was: announced []
    panel.shutdown()
    link.stop()


def test_a_rank_reached_in_a_round_the_hub_will_not_count_waits(tmp_path, hub, qapp):
    hub.table["career"]["ann"]["xp"] = 900
    rnd = {"id": 7, "game": 0x10010, "spans": {"ann|1": {}, "bob|2": {}}}     # 2 players: the hub won't count it
    link = link_for(tmp_path, hub.url, open_round=lambda: rnd)
    run(link, 2)
    said = []
    panel = _career_panel(tmp_path, link, said)
    panel.tracker.observe([_Slot("Ann", 0)])
    panel.tracker.observe([_Slot("Ann", 150)])
    assert said == []                                       # not announced yet
    rnd["spans"].update({"cat|1": {}, "dan|2": {}})         # two more join: now it counts
    panel.tracker.observe([_Slot("Ann", 160)])
    assert len([s for s in said if "Pro" in s]) == 1
    panel.shutdown()
    link.stop()


def test_a_co_op_round_never_announces_a_global_rank(tmp_path, hub, qapp):
    hub.table["career"]["ann"]["xp"] = 900
    rnd = {"id": 8, "game": 0x10020, "spans": {"a|1": {}, "b|1": {}, "c|1": {}, "d|1": {}, "ann|1": {}}}
    link = link_for(tmp_path, hub.url, open_round=lambda: rnd)
    run(link, 2)
    said = []
    panel = _career_panel(tmp_path, link, said)
    panel.tracker.observe([_Slot("Ann", 0)])
    panel.tracker.observe([_Slot("Ann", 300)])
    assert said == []
    panel.shutdown()
    link.stop()
