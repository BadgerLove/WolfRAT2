"""Back while the old connection hangs (Dale 2026-12-11).  A hung player's slot stays
up to 120 s (the server's receive timeout) and the rejoin gets a second slot with the same
name (server_PlayerAdd, kong.c 271507).  PLAYER PUNT cannot drop it (it only asks the
player's own game to leave), so WolfRAT moves the old slot's score onto the new one when
name AND IP match.  Real case: xresonance, 2026-12-10 00:48 (slot #3 K12 D17 hung, #2 new)."""

import json
import struct

import pytest

from tests.test_keep_stats import Clock, FakeServer, _spree_tab, _totals
from wolfrat.jo_players import IP_OFFSET
from wolfrat.keep_stats import (COUNTER_COUNT, COUNTERS_OFFSET, DEATHS, FRIENDLY_KILLS, HILL_OFFSET, JOINED_OFFSET,
                                KILLS, NOT_A_COUNT, POINTS, StatsKeeper, status_text)

HOME = bytes([81, 2, 3, 4])
AWAY = bytes([92, 5, 6, 7])


@pytest.fixture
def server():
    return FakeServer(capacity=8)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def told():
    return []


@pytest.fixture
def keeper(clock, told):
    return StatsKeeper(clock=clock, restored=lambda *args: told.append(args))


def join(server, index, name, ip=HOME, state=6, team=1):
    """A player joining from an address: their own network player with the IP at +196."""
    server.join(index, name, state=state, team=team)
    net = 0x60000 + index * 0x1000
    server._put(server.slot(index) + 28, struct.pack("<I", net))
    server._put(net + IP_OFFSET, ip)


def hill(server, index):
    return struct.unpack("<i", server.read(server.slot(index) + HILL_OFFSET, 4))[0]


def set_hill(server, index, value):
    server._put(server.slot(index) + HILL_OFFSET, struct.pack("<i", value))


def kd(server, index):
    return server.get(index, KILLS), server.get(index, DEATHS)


def _hung_then_back(server, keeper, old=3, new=2):
    join(server, old, "xresonance")
    server.play(old, kills=12, deaths=17, points=80)
    keeper.tick(server)
    join(server, new, "xresonance")                 # the old copy is still there, hung
    keeper.tick(server)


def test_the_xresonance_night_the_score_moves_at_once(server, keeper, told):
    _hung_then_back(server, keeper)
    assert kd(server, 2) == (12, 17) and server.get(2, POINTS) == 80
    assert kd(server, 3) == (0, 0) and server.get(3, POINTS) == 0
    assert told == [("xresonance", 12, 17)]
    server.writes.clear()
    keeper.tick(server)                             # once only
    assert server.writes == [] and kd(server, 2) == (12, 17)


def test_the_old_copy_keeps_the_games_own_dword_35(server, keeper):
    _hung_then_back(server, keeper)
    assert server.get(3, NOT_A_COUNT) == 1 and server.get(2, NOT_A_COUNT) == 1


def test_it_waits_until_the_new_copy_is_in_the_match(server, keeper):
    join(server, 3, "Slow")
    server.play(3, kills=9)
    keeper.tick(server)
    join(server, 2, "Slow", state=2)                # still loading
    server.writes.clear()
    keeper.tick(server)
    assert server.writes == []
    server.set_state(2, 6)
    keeper.tick(server)
    assert kd(server, 2) == (9, 0) and kd(server, 3) == (0, 0)


def test_the_older_slot_is_the_one_emptied_whatever_the_slot_numbers(server, keeper):
    join(server, 5, "Order")                        # the hung copy in the higher slot
    server.play(5, kills=4, deaths=1)
    keeper.tick(server)
    join(server, 1, "Order")                        # the rejoin got a lower slot
    keeper.tick(server)
    assert kd(server, 1) == (4, 1) and kd(server, 5) == (0, 0)


def test_the_newest_is_found_across_the_tick_count_wrapping(server, keeper):
    join(server, 3, "Wrap")
    server._put(server.slot(3) + JOINED_OFFSET, struct.pack("<I", 0xFFFFFF00))
    server.play(3, kills=6)
    keeper.tick(server)
    join(server, 2, "Wrap")
    server._put(server.slot(2) + JOINED_OFFSET, struct.pack("<I", 0x00000100))   # GetTickCount wrapped
    keeper.tick(server)
    assert kd(server, 2) == (6, 0) and kd(server, 3) == (0, 0)


def test_a_different_ip_is_a_different_player(server, keeper, told):
    join(server, 3, "Ghost", ip=HOME)
    server.play(3, kills=11)
    keeper.tick(server)
    join(server, 2, "Ghost", ip=AWAY)
    keeper.tick(server)
    assert kd(server, 2) == (0, 0) and kd(server, 3) == (11, 0) and told == []


def test_no_ip_read_means_no_match(server, keeper):
    server.join(3, "Blind")                         # both on the same network player with no IP
    server.play(3, kills=5)
    keeper.tick(server)
    server.join(2, "Blind")
    keeper.tick(server)
    assert kd(server, 2) == (0, 0) and kd(server, 3) == (5, 0)


def test_a_death_of_the_frozen_body_follows_on_the_next_second(server, keeper):
    _hung_then_back(server, keeper)
    server.set(3, DEATHS, 1)                        # the hung body killed by the enemy
    keeper.tick(server)
    assert kd(server, 2) == (12, 18) and kd(server, 3) == (0, 0)


def test_when_the_server_finally_drops_the_old_copy_nothing_is_added_twice(server, keeper):
    _hung_then_back(server, keeper)
    server.leave(3)
    keeper.tick(server)
    keeper.tick(server)
    assert kd(server, 2) == (12, 17) and keeper.saved == {}


def test_kills_on_the_new_copy_before_the_move_are_kept(server, keeper):
    join(server, 3, "Fast")
    server.play(3, kills=10, deaths=2)
    keeper.tick(server)
    join(server, 2, "Fast")
    server.play(2, kills=1)
    keeper.tick(server)
    assert kd(server, 2) == (11, 2)


def test_the_hill_score_moves_too(server, keeper):
    join(server, 3, "King")
    set_hill(server, 3, 40)
    server.play(3, kills=1)
    keeper.tick(server)
    join(server, 2, "King")
    keeper.tick(server)
    assert hill(server, 2) == 40 and hill(server, 3) == 0


def test_over_the_punt_limits_nothing_moves(server, keeper):
    join(server, 3, "Punted")
    server.play(3, kills=20)
    server.set(3, FRIENDLY_KILLS, 6)                # limit is 5
    keeper.tick(server)
    join(server, 2, "Punted")
    keeper.tick(server)
    assert kd(server, 2) == (0, 0) and kd(server, 3) == (20, 0)


def test_unticked_it_is_left_to_the_server(server, keeper, told):
    keeper.hand_over_hung = False
    _hung_then_back(server, keeper)
    assert kd(server, 2) == (0, 0) and kd(server, 3) == (12, 17) and told == []
    server.leave(3)                                 # the old restore still works after the drop
    keeper.tick(server)
    keeper.tick(server)
    assert kd(server, 2) == (12, 17)


def test_a_failed_write_never_leaves_the_score_on_both(server, keeper, told):
    join(server, 3, "Retry")
    server.play(3, kills=7, deaths=3)
    keeper.tick(server)
    join(server, 2, "Retry")
    real = server.write
    old = server.slot(3)

    def refuse_old(address, data):
        if old <= address < old + 0x188E8:
            raise OSError("denied")
        real(address, data)

    server.write = refuse_old
    keeper.tick(server)
    assert kd(server, 2) == (0, 0) and kd(server, 3) == (7, 3) and told == []
    server.write = real
    keeper.tick(server)
    assert kd(server, 2) == (7, 3) and kd(server, 3) == (0, 0) and told == [("Retry", 7, 3)]


def test_a_player_waiting_to_rejoin_is_not_dropped(server, keeper):
    """Emptying the old copy must not look like 'every score went to zero' (a new round)."""
    join(server, 1, "Waiting", ip=AWAY)
    server.play(1, kills=4)
    join(server, 3, "Hung")
    server.play(3, kills=6)
    keeper.tick(server)
    server.leave(1)
    keeper.tick(server)
    join(server, 2, "Hung")
    keeper.tick(server)
    keeper.tick(server)
    assert "Waiting" in keeper.saved and kd(server, 2) == (6, 0)


def test_the_watcher_is_told_both_scores_were_moved_by_wolfrat(server, keeper):
    seen = []
    keeper.watch = lambda slots, rebased: seen.append((slots, rebased))
    _hung_then_back(server, keeper)
    slots, rebased = seen[-1]
    keys = {s.key for s in slots}
    assert len(rebased) == 2 and rebased <= keys


def test_status_text_says_it(server, keeper):
    join(server, 1, "X")
    keeper.tick(server)
    assert "hangs" in status_text(keeper)
    keeper.enabled = keeper.keep_on_team_change = False
    assert status_text(keeper).startswith("On")
    keeper.hand_over_hung = False
    assert status_text(keeper).startswith("Off")


# ---- the old lifetime K/D (!kd): one update per name ---------------------------------------

@pytest.fixture
def store(tmp_path):
    from types import SimpleNamespace
    from wolfrat import app
    instance = app.StatsStore(SimpleNamespace(path=lambda name: tmp_path / name))
    instance._clock = __import__("itertools").count(0, 60).__next__   # a minute between list reads
    yield instance
    instance.close()


def _rows(*rows):
    return [{"name": n, "id": pid, "kills": str(k), "deaths": str(d)} for n, pid, k, d in rows]


def test_kd_two_rows_of_one_name_are_not_a_map_reset_every_list(store, monkeypatch):
    from wolfrat import app
    monkeypatch.setattr(app, "submit_admin", lambda *a, **k: None)
    tab = _spree_tab(store)
    app.SpreeTab.check_sprees(tab, _rows(("xresonance", "3", 12, 17)))
    for _ in range(15):                             # 75 s of 5 s lists, hung copy + new copy
        app.SpreeTab.check_sprees(tab, _rows(("xresonance", "2", 0, 0), ("xresonance", "3", 12, 17)))
    assert _totals(store, "xresonance") == (12, 17)
    app.SpreeTab.note_stats_restored(tab, "xresonance", 12, 17)      # moved to the new copy
    app.SpreeTab.check_sprees(tab, _rows(("xresonance", "2", 12, 17), ("xresonance", "3", 0, 0)))
    app.SpreeTab.check_sprees(tab, _rows(("xresonance", "2", 12, 17)))   # old copy dropped
    assert _totals(store, "xresonance") == (12, 17)
    later = app.time.time() + app.STATS_RESTORE_SETTLE_SECONDS + 1
    monkeypatch.setattr(app.time, "time", lambda: later)
    app.SpreeTab.check_sprees(tab, _rows(("xresonance", "2", 13, 17)))   # a real kill counts
    assert _totals(store, "xresonance") == (13, 17)


def test_kd_two_different_names_still_count_on_their_own(store, monkeypatch):
    from wolfrat import app
    monkeypatch.setattr(app, "submit_admin", lambda *a, **k: None)
    tab = _spree_tab(store)
    app.SpreeTab.check_sprees(tab, _rows(("A", "1", 3, 1), ("B", "2", 5, 2)))
    app.SpreeTab.check_sprees(tab, _rows(("A", "1", 4, 1), ("B", "2", 5, 3)))
    assert _totals(store, "A") == (4, 1) and _totals(store, "B") == (5, 3)


# ---- the tick box --------------------------------------------------------------------------

@pytest.fixture
def panel_class():
    import os
    import sys
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    _keep.append(QApplication.instance() or QApplication(sys.argv[:1]))
    from wolfrat.keep_stats_panel import KeepStatsPanel
    return KeepStatsPanel


_keep = []


def test_the_box_starts_ticked_and_an_old_settings_file_gets_it_on(panel_class, tmp_path):
    panel = panel_class(str(tmp_path))
    assert panel.hung_box.isChecked() and panel.hung_box.text() == "Rejoin while the old connection hangs"
    (tmp_path / "wolfrat_keep_stats.json").write_text('{"enabled": true, "team_change": true}')
    again = panel_class(str(tmp_path))
    assert again.hung_box.isChecked() and again.keeper.hand_over_hung
    again.hung_box.setChecked(False)
    assert json.loads((tmp_path / "wolfrat_keep_stats.json").read_text())["hung_copy"] is False
