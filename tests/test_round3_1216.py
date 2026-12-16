"""Review-1215 round 3: Dale's answers of 2026-12-16 morning.

1. A failed !vote OR a failed !skip pauses BOTH for 15 minutes (one shared pause).
2. The Manual mode question is asked once per WolfRAT run, not at every map change.
3. King of the Hill (0x00001) is balanced like any team mode.
4. A !vote / !skip typed on the phone works in Manual mode (the players' !yes counts).
5. Lag comp starts OFF on a new install (tests in test_lag_comp_panel.py).
6. Player actions never ask (tests in test_table_selection.py).
7. Ticking a global box again sends only rounds that start after the tick.
8. The daily tidy of the match records (match_trim.py).
9. Zone lines are tagged [ZONES] in the wire log, not [BANS].

Nothing here talks to a real server or the real hub (the fake hub is on 127.0.0.1).
"""
import json
import os
import sqlite3
import sys
import time

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from wolfrat import app as app_module  # noqa: E402
from wolfrat import auto_balance as ab  # noqa: E402
from wolfrat import global_stats as gs  # noqa: E402
from wolfrat import manual_mode, match_trim, mmr_core, mmr_rating, vote_pause, zone_rules  # noqa: E402
from tests.command_rig import rig, rigs  # noqa: E402,F401 - fixtures
from tests.test_global_stats import FakeHub, link_for, make_matches, run  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv[:1])

SERVER = "1.2.3.4:4010"


@pytest.fixture(autouse=True)
def clean_manual_mode():
    manual_mode.state.reset()
    yield
    manual_mode.state.reset()


def connect_full():
    manual_mode.state.begin_connect("1.2.3.4", 4010, can_ask=False)


def go_manual():
    manual_mode.state.begin_connect("1.2.3.4", 4010)
    manual_mode.state.resolve(False)
    manual_mode.state.choose(manual_mode.MANUAL)


def holding_submit(monkeypatch, rig):
    """The rig's admin bridge, holding an automatic action in Manual mode as the real one does."""
    def submit_admin(owner, operation, on_success=None, context="", on_failure=None,
                     policy=None, automatic=False, exempt=False):
        if automatic and manual_mode.held(context, exempt=exempt):
            if on_failure is not None:
                on_failure("held: Manual mode")
            return None
        result = operation()
        if on_success is not None:
            on_success(result)
    monkeypatch.setattr(app_module, "submit_admin", submit_admin)


# ---- 1. one shared pause ---------------------------------------------------------------------------

def test_vote_pause_failed_pauses_both_kinds_and_survives_a_restart(tmp_path):
    clock = [1000.0]
    path = tmp_path / "wolfrat_vote_pause.json"
    pause = vote_pause.VotePause(path, clock=lambda: clock[0])
    pause.failed(SERVER)
    assert pause.left(SERVER, "vote") == 900 and pause.left(SERVER, "skip") == 900
    again = vote_pause.VotePause(path, clock=lambda: clock[0] + 60)
    assert again.left(SERVER, "vote") == 840 and again.left(SERVER, "skip") == 840
    assert again.left("9.9.9.9:4010", "vote") == 0                 # per server


def test_vote_pause_failed_never_shortens_a_longer_pause(tmp_path):
    clock = [1000.0]
    pause = vote_pause.VotePause(tmp_path / "p.json", clock=lambda: clock[0])
    pause.set_until(SERVER, "skip", 1000.0 + 2000)
    pause.failed(SERVER)
    assert pause.left(SERVER, "skip") == 2000 and pause.left(SERVER, "vote") == 900


def test_a_failed_vote_pauses_skip_too(rig):
    connect_full()
    rig.game("Griefer", "!vote rapid strike")
    assert rig.tab._vote_active
    rig.tab._vote_timer.stop()
    rig.tab._vote_expired()
    assert any("Paused 15 min" in line for line in rig.server.chat)
    rig.game("Ham", "!skip")
    assert rig.server.chat and rig.server.chat[0].startswith("Skip votes paused - 1")
    assert not rig.tab._skip_active
    rig.game("Ham", "!vote rapid strike")
    assert rig.server.chat[0].startswith("Map votes paused - 1")


def test_a_failed_skip_pauses_vote_too(rig):
    connect_full()
    rig.server.players = rig.server.players + [
        {"name": f"P{i}", "id": 20 + i, "team": 1, "revision": 7, "ping": "40"} for i in range(4)]
    rig.game("Griefer", "!skip")
    assert rig.tab._skip_active
    rig.tab._skip_timer.stop()
    rig.tab._skip_expired()
    rig.game("Ham", "!vote rapid strike")
    assert rig.server.chat[0].startswith("Map votes paused - 1")
    assert not rig.tab._vote_active


def test_a_passed_skip_still_pauses_only_skip(rig):
    connect_full()
    rig.game("Griefer", "!skip")
    rig.tab._skip_timer.stop()
    for name in ("Ham", "Dale"):
        rig.game(name, "!yes")
    assert "cycle_mission" in [c[0] for c in rig.server.calls] or not rig.tab._skip_active
    server = rig.tab._pause_server()
    assert rig.tab._vote_pause.left(server, "skip") > 14 * 60
    assert rig.tab._vote_pause.left(server, "vote") == 0


# ---- 2. the Manual mode question once per run ----------------------------------------------------

class FakeServerTab:
    def __init__(self):
        self.lines = []

    def log(self, text):
        self.lines.append(text)


class FakeWindow:
    """Just what MainWindow's Manual mode methods read."""

    def __init__(self):
        self._manual_mode_dialog_open = False
        self._manual_mode_asked = set()
        self._server_shared_pid = None
        self.server_tab = FakeServerTab()
        self.switched = []

    def _manual_mode_switch(self, mode):
        self.switched.append(mode)

    def _manual_mode_ask(self, by_hand=False):
        return app_module.MainWindow._manual_mode_ask(self, by_hand=by_hand)


def test_the_manual_mode_question_is_asked_once_per_run(monkeypatch):
    shown = []

    class Dialog:
        def __init__(self, key, parent, by_hand=False, reason=None):
            shown.append((key, by_hand))
            self.choice = None                       # closed without an answer

        def exec(self):
            return 0

    monkeypatch.setattr(app_module, "ManualModeDialog", Dialog)
    scheduled = []
    monkeypatch.setattr(app_module, "schedule_once", lambda owner, ms, fn: scheduled.append(fn))
    win = FakeWindow()
    manual_mode.state.begin_connect("5.6.7.8", 4010)
    manual_mode.state.resolve(False)
    assert manual_mode.state.mode == manual_mode.UNDECIDED

    app_module.MainWindow._manual_mode_connected(win)          # first connection: asked (scheduled)
    assert len(scheduled) == 1
    scheduled[0]()
    assert shown == [("5.6.7.8:4010", False)]

    # the map changes: the admin socket closes and connects again, still unanswered
    manual_mode.state.begin_connect("5.6.7.8", 4010)
    manual_mode.state.resolve(False)
    app_module.MainWindow._manual_mode_connected(win)
    assert len(scheduled) == 1                                  # no second question
    assert "button on the Server tab" in win.server_tab.lines[-1]
    app_module.MainWindow._manual_mode_ask(win)                 # even if called: not again
    assert len(shown) == 1
    app_module.MainWindow._manual_mode_ask(win, by_hand=True)   # the Server tab's button still asks
    assert shown[-1] == ("5.6.7.8:4010", True)
    assert manual_mode.state.mode == manual_mode.UNDECIDED      # still paused until answered


def test_another_server_is_still_asked(monkeypatch):
    shown = []

    class Dialog:
        def __init__(self, key, parent, by_hand=False, reason=None):
            shown.append(key)
            self.choice = None

        def exec(self):
            return 0

    monkeypatch.setattr(app_module, "ManualModeDialog", Dialog)
    win = FakeWindow()
    for host in ("5.6.7.8", "9.9.9.9"):
        manual_mode.state.begin_connect(host, 4010)
        manual_mode.state.resolve(False)
        app_module.MainWindow._manual_mode_ask(win)
    assert shown == ["5.6.7.8:4010", "9.9.9.9:4010"]


# ---- 3. King of the Hill is balanced like any team mode -------------------------------------------

def test_king_of_the_hill_is_a_team_game_for_the_balance():
    assert ab.is_team_game(0x00001, None)
    assert ab.is_team_game(0x00001, "DM-Looks.bms")            # the server's own type wins
    assert ab.is_team_game(0x10001, None)                      # Team KOTH, as before
    assert not ab.is_team_game(0x00000, None)                  # deathmatch: no teams
    assert not ab.is_team_game(0x00008, None)                  # FM: no teams


def test_the_balance_panel_runs_on_king_of_the_hill(qtbot, tmp_path):
    from wolfrat.auto_balance_panel import AutoBalancePanel
    moved = []
    panel = AutoBalancePanel(str(tmp_path), say=lambda _t: None, move=lambda *a: moved.append(a),
                             set_jo_balance=lambda _on: None)
    qtbot.addWidget(panel)
    panel.game_type_source = lambda: 0x00001
    panel.current_map_source = lambda: "TK-StoneRogue.bms"
    assert panel._team_game()
    assert "King of the Hill" not in panel.status_text()
    allowed = []
    panel.balancer.tick = lambda players, ok: allowed.append(ok) or []
    panel.mode = ab.MODE_WOLFRAT
    panel.on_players([{"id": "3", "name": "A", "team": "1"}, {"id": "4", "name": "B", "team": "2"}])
    assert allowed == [True]                                   # the balance may act on KOTH


# ---- 4. a phone !vote / !skip in Manual mode -------------------------------------------------------

def test_a_phone_vote_works_in_manual_mode_and_counts_the_players_yes(rig, monkeypatch):
    holding_submit(monkeypatch, rig)
    go_manual()
    answer = rig.phone("!vote rapid strike")
    assert answer["ok"] and rig.tab._vote_active and rig.tab._vote_by_hand
    assert any(line.startswith("Map vote: Rapid Strike") for line in rig.server.chat)
    rig.forget()
    rig.tab.update_chat([{"id": 1, "text": "Ham: !yes"}])
    assert "ham" in rig.tab._vote_voters
    rig.tab.update_chat([{"id": 2, "text": "Dale: !yes"}])
    assert "switch_mission" in rig.server.names()               # passed: the map changes
    assert any("Vote passed" in line for line in rig.server.chat)


def test_a_phone_vote_that_fails_in_manual_mode_says_so_and_pauses(rig, monkeypatch):
    holding_submit(monkeypatch, rig)
    go_manual()
    rig.phone("!vote rapid strike")
    rig.tab._vote_timer.stop()
    rig.forget()
    rig.tab._vote_milestone(rig.tab._vote_id, 20)
    assert any("Map Vote (20s)" in line for line in rig.server.chat)
    rig.tab._vote_expired()
    assert any("not enough votes" in line for line in rig.server.chat)
    server = rig.tab._pause_server()
    assert rig.tab._vote_pause.left(server, "vote") > 14 * 60
    assert rig.tab._vote_pause.left(server, "skip") > 14 * 60


def test_a_phone_skip_works_in_manual_mode(rig, monkeypatch):
    holding_submit(monkeypatch, rig)
    rig.server.players = rig.server.players + [
        {"name": f"P{i}", "id": 20 + i, "team": 1, "revision": 7, "ping": "40"} for i in range(3)]
    go_manual()
    assert rig.phone("!skip")["ok"] and rig.tab._skip_active and rig.tab._skip_by_hand
    rig.tab._skip_timer.stop()
    for i, name in enumerate(("Ham", "Dale", "Griefer", "P0")):
        rig.tab.update_chat([{"id": 10 + i, "text": f"{name}: !yes"}])
    assert "cycle_mission" in rig.server.names()


def test_manual_mode_still_skips_other_chat_commands_during_a_phone_vote(rig, monkeypatch):
    holding_submit(monkeypatch, rig)
    go_manual()
    rig.phone("!vote rapid strike")
    rig.forget()
    rig.tab.update_chat([{"id": 1, "text": "Dale: !kick Griefer"}, {"id": 2, "text": "Ham: !kd"}])
    assert rig.server.calls == [] and rig.server.chat == []


def test_a_players_own_vote_still_stops_when_manual_mode_starts_but_a_phone_vote_runs_on(rig):
    connect_full()
    rig.game("Griefer", "!vote rapid strike")
    assert rig.tab._vote_active and not rig.tab._vote_by_hand
    go_manual()
    assert rig.tab.stop_votes_for_manual_mode() and not rig.tab._vote_active
    rig.phone("!vote rapid strike")
    assert rig.tab._vote_active
    assert not rig.tab.stop_votes_for_manual_mode() and rig.tab._vote_active


def test_without_a_phone_vote_a_yes_in_manual_mode_is_not_counted(rig):
    go_manual()
    rig.tab._vote_active = True                  # a player's vote (not the phone's)
    rig.tab._vote_by_hand = False
    rig.tab._vote_voters = set()
    rig.tab.update_chat([{"id": 1, "text": "Ham: !yes"}])
    assert rig.tab._vote_voters == set()


# ---- 7. a global box ticked again ----------------------------------------------------------------

@pytest.fixture
def hub():
    h = FakeHub()
    yield h
    h.stop()


def _rounds(hub):
    return sorted(u["local_id"] for u in hub.uploads if u["kind"] == "round")


def _add_round(path, rid, started, ended=True, spans=True):
    db = sqlite3.connect(path)
    db.execute("INSERT INTO rounds (id, started, ended, mission, game_type, mode, seconds) VALUES (?,?,?,?,?,?,?)",
               (rid, started, started + 90 if ended else None, "AS-New.npj", 0x10010, "AAS", 90.0))
    if spans:
        db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, xp, counters_json) VALUES"
                   " (?, 'ann', 'Ann', 1, 90, 10, ?)", (rid, json.dumps([0] * 42)))
    db.commit()
    db.close()


def test_a_retick_sends_only_rounds_that_start_after_it(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    run(link, 4)
    assert _rounds(hub) == [1, 2, 3]
    logs = []
    link.log = logs.append
    link.configure(use_mmr=False, use_stats=False)
    run(link, 2)
    assert "only rounds that start after that are sent" in link.describe_now()
    now = time.time()
    _add_round(link.matches_path, 4, now - 300)                      # played while both were off
    _add_round(link.matches_path, 5, now - 60, ended=False)          # under way when the box is ticked
    link.configure(use_mmr=True, use_stats=True)
    _add_round(link.matches_path, 6, time.time() + 5)                # starts after the tick
    run(link, 4)
    db = sqlite3.connect(link.matches_path)
    db.execute("UPDATE rounds SET ended = ? WHERE id = 5", (time.time(),))
    db.commit()
    db.close()
    run(link, 4)
    assert _rounds(hub) == [1, 2, 3, 6]
    assert any("ticked again" in line for line in logs)
    link.stop()


def test_a_retick_after_a_restart_with_the_boxes_off_sends_only_new_rounds(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    run(link, 4)
    link.configure(use_mmr=False, use_stats=False)
    run(link, 1)
    link.stop()
    link.outbox.close()
    _add_round(os.path.join(str(tmp_path), "wolfrat_matches.db"), 4, time.time() - 300)
    again = link_for(tmp_path, hub.url)                               # a new run: the box ticked
    _add_round(again.matches_path, 5, time.time() + 5)
    run(again, 5)
    assert _rounds(hub) == [1, 2, 3, 5]
    again.stop()


def test_the_first_tick_still_uses_the_first_time_rule(tmp_path, hub):
    hub.hello["seeded_through"] = 1
    hub.hello["seeded_sessions"] = 0
    link = link_for(tmp_path, hub.url)                                # off -> on on a new install
    run(link, 5)
    assert _rounds(hub) == [2, 3]                                     # as before (seeded)
    link.stop()


# ---- 8. the daily tidy ----------------------------------------------------------------------------

DAY = 86400.0


def _records(path, now, ages_days, open_round=False, kills_per_round=1, pad=0):
    """Rounds 1..n that ended ``ages_days`` ago (one each), a kill each, one session each."""
    db = mmr_core.open_db(path)
    for i, age in enumerate(ages_days, 1):
        started = now - age * DAY - 200
        db.execute("INSERT INTO rounds (id, started, ended, mission, game_type, mode, seconds, note) VALUES"
                   " (?,?,?,?,?,?,?,?)", (i, started, started + 100, "AS-Test.npj", 0x10010, "AAS", 100.0,
                                          "x" * pad))
        for name, team in (("ann", 1), ("bob", 2)):
            db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, counters_json)"
                       " VALUES (?,?,?,?,?,?)", (i, name, name.title(), team, 100.0, "y" * pad))
        for k in range(kills_per_round):
            db.execute("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower, weapon) VALUES"
                       " (?,?,?,?,?,?)", (i, started + 10 + k, "kill", "ann", "bob", "w" * min(pad, 200)))
        db.execute("INSERT INTO round_ticks (round_id, round_s, team1_json) VALUES (?,?,?)", (i, 1.0, "t" * pad))
        db.execute("INSERT INTO snapshots (round_id, round_s, name_lower) VALUES (?,?,?)", (i, 1.0, "ann"))
        db.execute("INSERT INTO sessions (id, name_lower, name, joined, \"left\") VALUES (?,?,?,?,?)",
                   (i, "ann", "Ann", started, started + 100))
    if open_round:
        rid = len(ages_days) + 1
        db.execute("INSERT INTO rounds (id, started, mission, game_type, mode) VALUES (?,?,?,?,?)",
                   (rid, now - 30, "AS-Open.npj", 0x10010, "AAS"))
    db.commit()
    return db


def _ids(db, table):
    return sorted(r[0] for r in db.execute("SELECT id FROM %s" % table))


def _round_ids(db, table):
    return sorted({r[0] for r in db.execute("SELECT round_id FROM %s" % table)})


def test_both_boxes_off_keeps_the_last_90_days(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [200, 120, 91, 89, 10, 0.5])
    result = match_trim.trim(db, match_trim.Plan(), now, path=str(tmp_path / "m.db"))
    assert sorted(result.round_ids) == [1, 2, 3]
    assert _ids(db, "rounds") == [4, 5, 6]
    for table in ("kills", "round_spans", "round_ticks", "snapshots"):
        assert _round_ids(db, table) == [4, 5, 6]
    assert _ids(db, "sessions") == [4, 5, 6]


def test_the_newest_ended_round_session_and_kill_are_never_removed(tmp_path):
    """SQLite gives a new row the highest id + 1; the hub keys uploads by the local number."""
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [300, 200, 100])
    match_trim.trim(db, match_trim.Plan(), now)
    assert _ids(db, "rounds") == [3] and _ids(db, "sessions") == [3] and _round_ids(db, "kills") == [3]
    cur = db.execute("INSERT INTO rounds (started, mission) VALUES (?, 'x')", (now,))
    assert cur.lastrowid == 4                                       # never an old number again


def test_the_open_round_is_never_removed(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [200, 150], open_round=True)
    db.execute("UPDATE rounds SET started = ? WHERE id = 3", (now - 200 * DAY,))
    db.commit()
    match_trim.trim(db, match_trim.Plan(), now, open_round_id=3)
    assert 3 in _ids(db, "rounds") and 2 in _ids(db, "rounds")


def test_a_global_server_removes_only_confirmed_rounds_from_before_today(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [5, 4, 3, 2, 1.5, 0])
    plan = match_trim.global_plan(sent_rounds={1, 2, 4, 6}, sent_sessions={1, 2}, use_mmr=True)
    match_trim.trim(db, plan, now)
    left = _ids(db, "rounds")
    assert 3 in left and 5 in left                                   # never sent: kept
    assert 1 not in left and 2 not in left and 4 not in left         # sent, before today
    assert 6 in left                                                 # today (and the newest)
    assert _ids(db, "sessions") == [3, 4, 5, 6]


def test_a_global_server_with_only_the_stats_box_keeps_90_days_for_its_own_rating(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [120, 30, 5, 0])
    plan = match_trim.global_plan(sent_rounds={1, 2, 3, 4}, sent_sessions={1, 2, 3, 4}, use_mmr=False)
    match_trim.trim(db, plan, now)
    assert _ids(db, "rounds") == [2, 3, 4]


def test_a_global_server_with_nothing_confirmed_removes_nothing(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [300, 200, 100, 5])
    result = match_trim.trim(db, match_trim.global_plan(set(), set(), use_mmr=True), now)
    assert not result.removed and _ids(db, "rounds") == [1, 2, 3, 4]


def test_the_file_really_gets_smaller(tmp_path):
    now = time.time()
    path = str(tmp_path / "m.db")
    db = _records(path, now, [200 - i for i in range(100)] + [1], kills_per_round=40, pad=2000)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    result = match_trim.trim(db, match_trim.Plan(), now, path=path)
    assert result.compacted and result.rounds == 100
    assert result.size_after < result.size_before / 3, (result.size_before, result.size_after)
    assert os.path.getsize(path) < result.size_before / 3
    assert "MB ->" in match_trim.describe(result, match_trim.Plan())


def test_the_local_rating_still_works_on_a_tidied_file(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [200, 150, 10, 5, 1], kills_per_round=3)
    match_trim.trim(db, match_trim.Plan(), now)
    duels = mmr_rating.load_duels(db, frozenset())
    assert duels                                                     # kills of the rounds kept
    db.execute("SELECT COUNT(*) FROM round_players").fetchone()      # the view still reads


def test_the_tidy_runs_once_a_day(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [200, 1])
    assert match_trim.due(db, now)
    match_trim.trim(db, match_trim.Plan(), now)
    assert not match_trim.due(db, now)
    assert match_trim.due(db, now + DAY)


# the queue writes down what the hub confirmed

def test_the_outbox_writes_down_only_what_the_hub_took(tmp_path):
    box = gs.Outbox(str(tmp_path / "o.db"))
    box.enqueue("round:1", {"kind": "round", "local_id": 1, "final": True}, final=True)
    box.enqueue("round:2", {"kind": "round", "local_id": 2, "final": False}, final=False)
    box.enqueue("round:3", {"kind": "round", "local_id": 3, "final": True}, final=True)
    box.enqueue("sessions:9:2:1", {"kind": "sessions", "rows": [[8, "ann", "Ann", 1.0, 2.0],
                                                                 [9, "bob", "Bob", 1.0, None]]}, final=True)
    rows = {r[1]: r for r in box.due(time.time())}
    box.done([(rows["round:1"][0], rows["round:1"][2]), (rows["round:2"][0], rows["round:2"][2]),
              (rows["sessions:9:2:1"][0], rows["sessions:9:2:1"][2])])
    box.drop([rows["round:3"][0]])                                   # refused by the hub
    assert box.sent_ids("round") == {1}                              # not the partial, not the refused
    assert box.sent_ids("session") == {8}                            # the open session goes again later
    box.clear_sent()
    assert box.sent_ids("round") == set()
    box.close()


def test_a_replaced_item_is_not_written_down_as_sent(tmp_path):
    box = gs.Outbox(str(tmp_path / "o.db"))
    box.enqueue("round:1", {"kind": "round", "local_id": 1, "final": False}, final=False)
    (item_id, _key, payload, _t), = box.due(time.time())
    box.enqueue("round:1", {"kind": "round", "local_id": 1, "final": True}, final=True)
    box.done([(item_id, payload)])
    assert box.sent_ids("round") == set() and box.length() == 1
    box.close()


def test_the_link_gives_the_tidy_its_rule(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    run(link, 5)
    plan = link.trim_plan()
    assert plan.sent_rounds == {1, 2, 3} and plan.keep_days is None
    assert 1 in plan.sent_sessions
    assert plan.never_sent_round == 3                                   # the 'sent' mark
    link.configure(use_mmr=False)
    assert link.trim_plan().keep_days == match_trim.KEEP_DAYS          # stats only: 90 days too
    link.configure(use_stats=False)
    off = link.trim_plan()
    assert off.sent_rounds is None and off.keep_days == match_trim.KEEP_DAYS   # both off: 90 days
    link.stop()


# ---- 8b (round 3b): rounds that will never be sent go after 90 days on a global server -----------

def test_3b_never_sent_rounds_older_than_90_days_go_but_not_above_the_mark(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [300, 200, 120, 95, 100, 30, 1])
    plan = match_trim.global_plan(sent_rounds=set(), sent_sessions=set(), use_mmr=True,
                                  never_sent_round=4, never_sent_session=4, never_sent_kill=0)
    match_trim.trim(db, plan, now)
    # 1-4: at or below the mark and older than 90 days: gone.  5 is 100 days old but ABOVE the
    # mark (it will be sent): kept.  6, 7: young.
    assert _ids(db, "rounds") == [5, 6, 7]
    assert _ids(db, "sessions") == [5, 6, 7]


def test_3b_the_queue_is_never_touched(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [300, 200, 150, 1])
    plan = match_trim.global_plan(sent_rounds=set(), sent_sessions=set(), use_mmr=True,
                                  never_sent_round=3, never_sent_session=3, never_sent_kill=0,
                                  queued_rounds={2}, queued_sessions={1}, open_sessions={3})
    match_trim.trim(db, plan, now)
    assert _ids(db, "rounds") == [2, 4]
    assert _ids(db, "sessions") == [1, 3, 4]
    match_trim.trim(db, match_trim.local_plan(queued_rounds={2}), now)
    assert _ids(db, "rounds") == [2, 4]                      # still queued: kept off the hub too


def test_3b_both_boxes_off_never_touch_the_queue(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [300, 200, 1])
    match_trim.trim(db, match_trim.local_plan(queued_rounds={1}, queued_sessions={2}), now)
    assert _ids(db, "rounds") == [1, 3] and _ids(db, "sessions") == [2, 3]


def test_3b_no_hello_yet_only_confirmed_rounds_go(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [300, 200, 1])
    plan = match_trim.global_plan(sent_rounds={2}, sent_sessions=set(), use_mmr=True)
    match_trim.trim(db, plan, now)
    assert _ids(db, "rounds") == [1, 3]


def test_3b_loose_kills_go_only_at_or_below_the_kill_mark(tmp_path):
    now = time.time()
    db = _records(str(tmp_path / "m.db"), now, [1])
    for t in (now - 200 * DAY, now - 200 * DAY, now - 200 * DAY):
        db.execute("INSERT INTO kills (round_id, t, how) VALUES (NULL, ?, 'kill')", (t,))
    db.commit()
    loose = [r[0] for r in db.execute("SELECT id FROM kills WHERE round_id IS NULL ORDER BY id")]
    plan = match_trim.global_plan(set(), set(), use_mmr=True, never_sent_round=0, never_sent_session=0,
                                  never_sent_kill=loose[1], queued_kills={loose[0]})
    match_trim.trim(db, plan, now)
    left = [r[0] for r in db.execute("SELECT id FROM kills WHERE round_id IS NULL ORDER BY id")]
    assert left == [loose[0], loose[2]]          # queued kept; above the mark kept (and the newest)


def test_3b_the_link_plan_covers_seeded_history_and_rounds_before_the_tick(tmp_path, hub):
    """A seeded server: rounds up to seeded_through went in by import and are never sent by
    WolfRAT; once older than 90 days they go.  Rounds after it are sent first."""
    path = os.path.join(str(tmp_path), "wolfrat_matches.db")
    db = _records(path, time.time(), [300, 250, 200, 150, 1])
    db.close()
    hub.hello["seeded_through"] = 2
    hub.hello["seeded_sessions"] = 2
    link = link_for(tmp_path, hub.url)
    link._say_hello(link._client_now(), time.time())
    link._ensure_mark()
    plan = link.trim_plan()
    assert plan.never_sent_round == 2                         # nothing scanned yet: 3, 4 will be sent
    db = sqlite3.connect(path)
    match_trim.trim(db, plan, time.time())
    assert _ids(db, "rounds") == [3, 4, 5]
    db.close()
    run(link, 5)
    assert _rounds(hub) == [3, 4, 5]
    db = sqlite3.connect(path)
    match_trim.trim(db, link.trim_plan(), time.time())
    assert _ids(db, "rounds") == [5]                          # 3, 4: sent and confirmed; 5 newest
    db.close()
    link.stop()


def test_3b_rounds_played_while_both_boxes_were_off_go_after_90_days(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    path = os.path.join(str(tmp_path), "wolfrat_matches.db")
    db = _records(path, time.time(), [1])
    db.close()
    link = link_for(tmp_path, hub.url)
    run(link, 4)
    assert _rounds(hub) == [1]
    link.configure(use_mmr=False, use_stats=False)
    run(link, 1)
    now = time.time()
    for rid, age in ((2, 200), (3, 150)):                     # played while off (dates moved back)
        _add_round(path, rid, now - age * DAY)
    link.configure(use_mmr=True, use_stats=True)
    _add_round(path, 4, time.time() + 5)
    run(link, 4)
    assert _rounds(hub) == [1, 4]
    plan = link.trim_plan()
    assert plan.never_sent_round >= 4 - 1                     # the tick moved the mark past 2, 3
    db = sqlite3.connect(path)
    gone, _s, _k = match_trim.choose(db, plan, time.time())
    assert 2 in gone and 3 in gone and 4 not in gone
    db.close()
    link.stop()


def test_a_replaced_records_file_forgets_the_confirmations(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    link = link_for(tmp_path, hub.url)
    run(link, 5)
    assert link.outbox.sent_ids("round") == {1, 2, 3}
    link._matches.close()
    link._matches = None
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(link.matches_path + suffix):
            os.remove(link.matches_path + suffix)
    make_matches(link.matches_path, rounds=2)
    run(link, 2)
    assert link.outbox.sent_ids("round") == set()
    link.stop()


def test_after_a_tidy_the_hub_link_carries_on_and_new_rounds_get_new_numbers(tmp_path, hub):
    hub.hello["seeded_through"] = 0
    logs = []
    path = os.path.join(str(tmp_path), "wolfrat_matches.db")
    db = _records(path, time.time(), [5, 4, 3, 2])
    db.close()
    link = link_for(tmp_path, hub.url, log=logs.append)
    run(link, 5)
    assert _rounds(hub) == [1, 2, 3, 4]
    db = sqlite3.connect(path)
    match_trim.trim(db, link.trim_plan(), time.time())
    assert _ids(db, "rounds") == [4]
    cur = db.execute("INSERT INTO rounds (started, ended, mission, game_type, mode, seconds) VALUES (?,?,?,?,?,?)",
                     (time.time() + 1, time.time() + 2, "AS-New.npj", 0x10010, "AAS", 1.0))
    new_id = cur.lastrowid
    db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, counters_json) VALUES"
               " (?, 'ann', 'Ann', 1, 1, '[]')", (new_id,))
    db.commit()
    db.close()
    run(link, 4)
    assert new_id == 5 and _rounds(hub) == [1, 2, 3, 4, 5]
    assert not any("replaced or restored" in line for line in logs)
    link.stop()


# the collector runs it

class FakeLink:
    def __init__(self, plan=None):
        self.plan = plan
        self.asked = 0

    def trim_plan(self):
        self.asked += 1
        return self.plan


def _collector(tmp_path, now, logs):
    from wolfrat.mmr_collector import MatchCollector
    c = MatchCollector(str(tmp_path), log=logs.append, clock=lambda: now[0])
    assert c._open()
    return c


def test_the_collector_tidies_once_a_day_between_rounds(tmp_path):
    now = [time.time()]
    logs = []
    c = _collector(tmp_path, now, logs)
    db = _records(c.database_path, now[0], [200, 150, 1])
    db.close()
    c.global_link = None
    c._daily_trim(now[0])
    assert _ids(c._db, "rounds") == [1, 2, 3]                      # no link yet: nothing removed
    link = FakeLink(None)
    c.global_link = link
    c._trim_next = 0.0
    c._tracker.round = {"id": 9, "spans": {"ann|1": {}}}            # a round being played: wait
    c._daily_trim(now[0])
    assert link.asked == 0 and _ids(c._db, "rounds") == [1, 2, 3]
    c._tracker.round = None
    c._trim_next = 0.0
    c._daily_trim(now[0])
    assert _ids(c._db, "rounds") == [3]
    assert any("daily tidy removed 2 rounds" in line for line in logs)
    c._trim_next = 0.0
    c._daily_trim(now[0] + 60)
    assert link.asked == 1                                          # once a day
    c._close()


def test_a_broken_link_never_stops_the_collector(tmp_path):
    now = [time.time()]
    logs = []
    c = _collector(tmp_path, now, logs)

    class Broken:
        def trim_plan(self):
            raise RuntimeError("boom")

    c.global_link = Broken()
    c._daily_trim(now[0])
    assert any("did not run" in line for line in logs)
    c._close()


# ---- 9. zone lines tagged as zones ------------------------------------------------------------------

def test_zone_lines_go_to_the_zone_log_not_the_bans_log(tmp_path):
    from tests.test_bans_tab import Rig
    r = Rig(tmp_path)
    zone = []
    r.tab.zone_log = zone.append
    r.logged.clear()
    r.tab._zone_watch.update = lambda *a: [zone_rules.CaptureEvent(1, 1, "Alpha", "Ann", True),
                                           zone_rules.LeadEvent(1, 3, 5)]
    r.tab._zone_tick()
    assert any("took Alpha (Ann) - first zone of the map" in line for line in zone)
    assert any("now lead 3-2" in line for line in zone)
    assert not any("took Alpha" in line for line in r.logged)
    assert "took Alpha" in r.tab.log_text.toPlainText()              # still on the tab's own log


def test_the_window_tags_zone_lines_zones():
    import inspect
    src = inspect.getsource(app_module.MainWindow)
    assert 'zone_log = lambda text: wire_log(f"[ZONES] {text}")' in src
