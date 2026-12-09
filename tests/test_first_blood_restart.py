"""First blood remembers each map across WolfRAT restarts (Dale, 2026-12-09:
"first blood always repeats after wr restart, can we have it remember each map").

The rule (first_blood_state.decide): a saved record of THIS map instance (same
file, start estimates within 2 min, same server process when known) wins; with
no record, the server's memory decides (an enemy kill on the map already =
first blood happened); with neither, first blood is due as before.
"""

import json
import sys

import pytest

from wolfrat import first_blood_state as fbs

T0 = 1_800_000_000.0


# ---- the rule ---------------------------------------------------------------------------

def rec(**kw):
    base = dict(map="AS-Test.bms", start=T0, announced=True, player="Dale", pid=100)
    base.update(kw)
    return fbs.MapRecord(**base)


def test_same_instance_already_said_stays_quiet():
    d = fbs.decide(rec(), "AS-Test.bms", T0 + 50, 100, {"Dale": 3})
    assert not d.due and "already said" in d.reason and "Dale" in d.reason


def test_same_instance_wins_even_when_memory_shows_nothing():
    # the killer left: memory shows no kills, the record still says it was said
    assert not fbs.decide(rec(), "AS-Test.bms", T0 - 90, 100, {}).due


def test_rotation_repeat_is_a_new_instance():
    # the same map came round again 40 minutes later
    d = fbs.decide(rec(), "AS-Test.bms", T0 + 40 * 60, 100, {"Ham": 0})
    assert d.due


def test_server_restart_is_a_new_instance():
    assert fbs.decide(rec(), "AS-Test.bms", T0 + 30, 999, {}).due


def test_other_map_is_a_new_instance():
    assert fbs.decide(rec(), "TD-Other.bms", T0 + 30, 100, {}).due


def test_no_record_and_memory_kills_means_not_due():
    d = fbs.decide(None, "AS-Test.bms", T0, 100, {"Dale": 0, "Ham": 2})
    assert not d.due and "Ham" in d.reason


def test_no_record_and_no_kills_means_due():
    assert fbs.decide(None, "AS-Test.bms", T0, 100, {"Dale": 0, "Ham": 0}).due


def test_no_record_and_no_memory_means_due_as_before():
    d = fbs.decide(None, "AS-Test.bms", None, None, None)
    assert d.due and "as before" in d.reason


def test_keep_stats_restore_is_not_a_kill():
    # Bob rejoined and Keep Stats wrote his 5 kills back; nobody else has a kill
    r = rec(announced=False, player="", restored=["Bob"])
    assert fbs.decide(r, "AS-Test.bms", T0 + 20, 100, {"Bob": 5, "Ham": 0}).due
    # same with no matching instance (start unknown): the record's names still count
    assert fbs.decide(r, "AS-Test.bms", None, 100, {"Bob": 5}).due


def test_same_instance_not_said_but_a_kill_while_off():
    r = rec(announced=False, player="")
    d = fbs.decide(r, "AS-Test.bms", T0 + 20, 100, {"Ham": 1})
    assert not d.due and "while WolfRAT was off" in d.reason


def test_same_instance_not_said_no_kills_due():
    assert fbs.decide(rec(announced=False), "AS-Test.bms", T0 + 20, 100, {"Ham": 0}).due


def test_tolerance_edges():
    assert fbs.is_same_instance(rec(), "as-test.BMS", T0 + fbs.SAME_MAP_TOLERANCE, None)
    assert not fbs.is_same_instance(rec(), "AS-Test.bms", T0 + fbs.SAME_MAP_TOLERANCE + 1, None)
    assert not fbs.is_same_instance(rec(start=None), "AS-Test.bms", T0, None)


def test_start_estimate_from_gametime():
    assert fbs.start_estimate(20, 30, T0) == T0 - 600
    assert fbs.start_estimate(None, None, T0) is None
    assert fbs.start_estimate(5, 0, T0) is None


# ---- the record on disk ---------------------------------------------------------------------

def test_store_round_trip_and_bad_file(tmp_path):
    path = tmp_path / fbs.FILE_NAME
    store = fbs.FirstBloodStore(path, clock=lambda: T0)
    store.new_map("AS-Test.bms", T0, 100)
    store.restored("AS-Test.bms", "Bob")
    store.announced("AS-Test.bms", "Dale")
    again = fbs.FirstBloodStore(path)
    assert again.record == fbs.MapRecord("AS-Test.bms", T0, True, "Dale", ["Bob"], 100, T0)
    path.write_text("{not json", encoding="utf-8")
    assert fbs.FirstBloodStore(path).record is None
    assert fbs.FirstBloodStore(tmp_path / "missing.json").record is None


def test_gametime_change_moves_the_start(tmp_path):
    store = fbs.FirstBloodStore(tmp_path / fbs.FILE_NAME)
    store.new_map("AS-Test.bms", T0, None)
    store.note_start("AS-Test.bms", T0 + 30)          # rounding: kept
    assert store.record.start == T0
    store.note_start("AS-Test.bms", T0 + 600)         # !gametime started the clock again
    assert store.record.start == T0 + 600
    assert json.loads((tmp_path / fbs.FILE_NAME).read_text())["start"] == T0 + 600


# ---- two WolfRAT runs on one settings folder (the SpreeTab) ----------------------------------

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

import wolfrat.app as app_module  # noqa: E402
from wolfrat.runtime import DesktopRuntime  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv[:1])


class Server:
    players = []
    is_connected = True

    def _log(self, msg):
        pass

    def send_chat(self, msg):
        pass

    def refresh_players(self, quiet=False):
        pass


class Messages:
    _kd_enabled = False


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def run(qtbot, tmp_path, monkeypatch):
    """make() -> a fresh SpreeTab on the same data folder (a WolfRAT start)."""
    said = []
    clock = Clock(T0)
    logs = []

    def submit(owner, op, on_success=None, context="", *a, **k):
        said.append(op.__defaults__[0])
        if on_success is not None:
            on_success(None)

    monkeypatch.setattr(app_module, "submit_admin", submit)
    monkeypatch.setattr(app_module.time, "time", clock)
    monkeypatch.setattr(app_module, "wire_log", logs.append)

    def make(memory_kills=None, pid=None):
        tab = app_module.SpreeTab(Server(), Messages(), DesktopRuntime.isolated(tmp_path))
        qtbot.addWidget(tab)
        tab._first_blood_enabled = True
        monkeypatch.setattr(tab._fb_memory, "current_kills", lambda: memory_kills)
        monkeypatch.setattr(type(tab._fb_memory), "pid", property(lambda self: pid))
        return tab

    make.said, make.clock, make.logs = said, clock, logs
    return make


def p(pid, name, kills, deaths=0):
    return {"id": str(pid), "name": name, "kills": str(kills), "deaths": str(deaths)}


def missions(name):
    return [f"0: {name} - (1x) () () <> <CURRENT MISSION>"]


def fb(said):
    return [line for line in said if "first blood" in line.lower()]


def first_run_says_first_blood(run, gametime="30/30"):
    tab = run()
    tab.on_missions_updated(missions("AS-Test.bms"))
    tab.on_settings_updated({"gametime": gametime})
    tab.check_sprees([p(3, "Dale", 0), p(4, "Ham", 0)])
    tab.check_sprees([p(3, "Dale", 1), p(4, "Ham", 0, 1)])
    assert len(fb(run.said)) == 1 and "Dale" in fb(run.said)[0]
    return tab


def test_restart_mid_map_after_first_blood_stays_quiet(run):
    first_run_says_first_blood(run)
    run.said.clear()
    run.clock.now += 10 * 60                          # WolfRAT restarted 10 minutes in
    tab = run()
    tab.on_missions_updated(missions("AS-Test.bms"))
    assert tab._fb_restart_pending                    # a record of this map: waits for GameTime
    tab.check_sprees([p(3, "Dale", 4), p(4, "Ham", 2)])
    tab.on_settings_updated({"gametime": "20/30"})
    assert not tab._fb_restart_pending and not tab._first_blood_ready
    tab.check_sprees([p(3, "Dale", 5), p(4, "Ham", 3)])
    assert fb(run.said) == []
    assert any("not due" in line and "already said" in line for line in run.logs)


def test_restart_on_the_same_map_come_round_again_is_due(run):
    first_run_says_first_blood(run)
    run.said.clear()
    run.clock.now += 45 * 60                          # three maps later it is back in the rotation
    tab = run()
    tab.on_missions_updated(missions("AS-Test.bms"))
    tab.on_settings_updated({"gametime": "29/30"})
    assert tab._first_blood_ready
    tab.check_sprees([p(3, "Dale", 0), p(4, "Ham", 0)])
    tab.check_sprees([p(3, "Dale", 0, 1), p(4, "Ham", 1)])
    assert len(fb(run.said)) == 1 and "Ham" in fb(run.said)[0]


def test_gametime_change_before_the_restart_still_matches(run):
    tab = first_run_says_first_blood(run)
    run.clock.now += 20 * 60
    tab.on_settings_updated({"gametime": "30/30"})   # !gametime 30 at 20 minutes in
    run.said.clear()
    run.clock.now += 5 * 60
    tab2 = run()
    tab2.on_missions_updated(missions("AS-Test.bms"))
    tab2.on_settings_updated({"gametime": "25/30"})
    assert not tab2._first_blood_ready


def test_map_change_still_rearms_and_starts_a_new_record(run):
    tab = first_run_says_first_blood(run)
    run.said.clear()
    tab.on_missions_updated(missions("TD-Next.bms"))
    assert tab._first_blood_ready
    tab.check_sprees([p(3, "Dale", 0, 0), p(4, "Ham", 0)])
    tab.check_sprees([p(3, "Dale", 0, 1), p(4, "Ham", 1)])
    assert len(fb(run.said)) == 1
    record = fbs.FirstBloodStore(tab._fb_store.path).record
    assert record.map == "TD-Next.bms" and record.announced and record.player == "Ham"


def test_no_file_and_memory_kills_means_quiet(run):
    tab = run(memory_kills={"Dale": 0, "Ham": 3}, pid=77)
    tab.on_missions_updated(missions("AS-Test.bms"))
    assert not tab._fb_restart_pending and not tab._first_blood_ready
    tab.check_sprees([p(3, "Dale", 0), p(4, "Ham", 3)])
    tab.check_sprees([p(3, "Dale", 1), p(4, "Ham", 3)])
    assert fb(run.said) == []
    # and the next start on this map stays quiet from the record
    record = fbs.FirstBloodStore(tab._fb_store.path).record
    assert record.announced and record.pid == 77


def test_no_file_no_memory_is_due_as_before(run):
    tab = run()
    tab.on_missions_updated(missions("AS-Test.bms"))
    assert not tab._fb_restart_pending and tab._first_blood_ready


def test_keep_stats_restore_before_the_restart(run):
    tab = run(pid=5)
    tab.on_missions_updated(missions("AS-Test.bms"))
    tab.on_settings_updated({"gametime": "30/30"})
    run.clock.now += 120
    tab.note_stats_restored("Bob", 7, 2)              # Bob's old score came back; no kill yet
    run.clock.now += 120
    tab2 = run(memory_kills={"Bob": 7, "Ham": 0}, pid=5)
    tab2.on_missions_updated(missions("AS-Test.bms"))
    tab2.on_settings_updated({"gametime": "26/30"})
    assert tab2._first_blood_ready                    # Bob's 7 are not a kill on this map


def test_no_gametime_decides_after_the_wait(run):
    first_run_says_first_blood(run)
    tab = run()
    tab.on_missions_updated(missions("AS-Test.bms"))
    assert tab._fb_restart_pending
    tab._fb_restart_since -= tab.FIRST_BLOOD_RESTART_WAIT + 1
    tab._restart_wait_over()
    assert not tab._fb_restart_pending
    assert tab._first_blood_ready                     # nothing to compare: due, as before
