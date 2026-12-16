"""Now Playing fixes from the 2026-12-15 review (report 02-now-playing)."""

import struct
import time

import pytest

from tests import test_now_playing as T
from tests.test_now_playing_tab import Match, Reader, as_snapshot, make_tab, qapp, settle, squad  # noqa: F401
from wolfrat import now_playing as n
from wolfrat import web_state
from wolfrat.admin_commands import MissionEntry
from wolfrat.map_timeline import MapClock
from wolfrat.now_playing import Player, Snapshot, TeamScore, Zone


def big_snapshot(count, shift=0):
    zones = tuple(Zone(i, 1 + i % 2, 1.0, 40.0, 0, 0, (100.0 * i, 0.0, 0.0)) for i in range(1, 7))
    players = tuple(Player(f"Player{i:02d}", 1 + i % 2, pos=(float(i), float(i), 0.0), kills=(i + shift) % 30,
                           deaths=i % 7, points=i, ping=40 + i, health=90, weapon="M4A1")
                    for i in range(1, count + 1))
    return Snapshot(game_type=n.GAME_AAS, mission="AS-X.npj", seconds_left=600.0 - shift, limit_min=30,
                    zones=zones, teams={1: TeamScore(kills=50), 2: TeamScore(kills=40)}, players=players)


# ---- 2: the player tables -------------------------------------------------------------
def test_a_full_server_refresh_is_cheap_and_an_unchanged_one_touches_nothing(qapp):
    tab = make_tab(qapp)
    tab.resize(1004, 557)
    tab.show()
    tab._timer.stop()
    settle(qapp)
    tab.show_snapshot(big_snapshot(64), {"connected": True})
    started = time.perf_counter()
    for k in range(1, 11):
        tab.show_snapshot(big_snapshot(64, k), {"connected": True})
    per_refresh = (time.perf_counter() - started) / 10
    # was ~535 ms at 64 players (review P11b); generous bound for a loaded box
    assert per_refresh < 0.15, per_refresh
    item = tab.tables[0].item(0, 0)
    tab.show_snapshot(big_snapshot(64, 10), {"connected": True})
    assert tab.tables[0].item(0, 0) is item          # same items, nothing rebuilt
    assert tab.tables[0].rowCount() == 32 and tab.tables[1].rowCount() == 32


def test_the_tables_still_show_the_right_text_and_colours_after_changes(qapp):
    tab = make_tab(qapp)
    tab.show_snapshot(as_snapshot(squad(3)), {"connected": True})
    players = list(squad(3))
    players[0] = Player("J0", 1, pos=(600.0, 450.0, 20.0), kills=42, health=80, weapon="M4", alive=False)
    tab.show_snapshot(as_snapshot(players), {"connected": True})
    texts = [tab.tables[0].item(r, 1).text() for r in range(tab.tables[0].rowCount())]
    assert "42" in texts
    dead_row = texts.index("42")
    assert tab.tables[0].item(dead_row, 0).foreground().color().name() == "#8a7a20"   # DIM
    tab.show_snapshot(as_snapshot(squad(2)), {"connected": True})
    assert tab.tables[0].rowCount() == 2


# ---- 3: odd memory ----------------------------------------------------------------------
def short_stride_memory():
    m = T.base_memory(n.GAME_CTF, mission="CTF-Test.bms")
    table = bytearray(16 * n.POOL_COUNT)
    struct.pack_into("<IIII", table, 16 * 1, 0x32000000, 16, 4, 64)
    m.put(n.POOL_LIST_VA, table)
    m.put(0x32000000, bytes(64))
    return m


def test_a_pool_with_a_tiny_entry_size_is_skipped_not_raised():
    assert n.MatchReader(clock=T.Clock()).read(short_stride_memory()) is not None


def test_a_failed_read_is_a_status_line_and_the_timer_keeps_going(qapp):
    class Broken:
        def read(self, _handle):
            raise struct.error("unpack_from requires a buffer of at least 68 bytes")

    tab = make_tab(qapp, reader=Reader(handle=object()), server_info=lambda: {"connected": True},
                   match_reader=Broken())
    tab.show()                                      # showEvent: refresh raises inside
    assert tab._timer.isActive()
    assert "Could not read the match" in tab.status_lbl.text()
    tab.refresh()                                   # never raises
    tab.hide()


# ---- 5: up next --------------------------------------------------------------------------
def entry(index, name, *, current=False, nxt=False, x2=False, flipped=False):
    return MissionEntry(queue_index=index, filename=name, is_current=current, is_next=nxt,
                        double_time=x2, is_flipped=flipped)


def test_up_next_on_an_x2_map_first_half_is_the_same_map():
    rows = (entry(0, "AS-First.npj", current=True, x2=True), entry(1, "TD-Second.bms"))
    assert web_state.next_entry(rows) == (rows[0], True)
    flipped = (entry(0, "AS-First.npj", current=True, x2=True, flipped=True), entry(1, "TD-Second.bms"))
    assert web_state.next_entry(flipped) == (flipped[1], True)
    queued = (entry(0, "AS-First.npj", current=True, x2=True), entry(1, "TD-Second.bms", nxt=True))
    assert web_state.next_entry(queued) == (queued[1], False)


def test_two_rows_tagged_current_give_no_guess():
    rows = (entry(0, "TD-B.bms", current=True), entry(1, "TD-C.bms"), entry(2, "TD-B.bms", current=True))
    assert web_state.next_entry(rows) == (None, False)


# ---- 6: same map again -----------------------------------------------------------------
def test_the_same_map_loading_again_is_a_new_round_not_three_captures():
    feed = n.Feed()
    held = tuple(Zone(i, 1 if i < 3 else 2, 1.0, 40.0, 0, 0, (0.0, 0.0, 0.0)) for i in range(1, 5))
    swapped = tuple(Zone(i, 2 if i < 3 else 1, 1.0, 40.0, 0, 0, (0.0, 0.0, 0.0)) for i in range(1, 5))
    first = Snapshot(game_type=n.GAME_AAS, mission="AS-X.npj", seconds_left=4.0, zones=held)
    again = Snapshot(game_type=n.GAME_AAS, mission="AS-X.npj", seconds_left=1800.0, zones=swapped)
    feed.update(first)
    said = [text for text, _tone in feed.update(again)]
    assert said == ["Map started again: AS-X.npj"]
    assert n.new_round(first, again) and not n.new_round(again, again)


# ---- 7: the map name ------------------------------------------------------------------
def test_while_the_admin_list_still_names_the_old_map_memory_wins(qapp):
    tab = make_tab(qapp)
    tab.show_snapshot(as_snapshot(squad(1)), {"connected": True, "map_title": "Old Map",
                                              "map_file": "TD-Old.bms",
                                              "title_of": lambda f: "AS Test Title"})
    assert tab.map_lbl.text() == "AS Test Title"
    tab.show_snapshot(as_snapshot(squad(1)), {"connected": True, "map_title": "AS Listed",
                                              "map_file": "as-test.NPJ"})
    assert tab.map_lbl.text() == "AS Listed"


# ---- 8: remote co-op / non-kill modes ------------------------------------------------
def test_remote_co_op_zero_is_not_shown_as_zero_minutes_left(qapp):
    info = {"connected": True, "map_file": "COOP-Jungle.bms", "left_min": 0, "limit_min": 30}
    tab = make_tab(qapp, reader=Reader(), server_info=lambda: dict(info))
    tab.on_players([{"name": "Mako", "team": "1", "kills": "46"}])
    tab.refresh()
    assert tab.time_lbl.text() == "-" and tab.time_cap.text() == "NO TIME LIMIT SHOWN"


def test_remote_advance_and_secure_is_not_scored_by_kills(qapp):
    info = {"connected": True, "map_file": "AS-Remote.npj", "left_min": 12, "limit_min": 30}
    tab = make_tab(qapp, reader=Reader(), server_info=lambda: dict(info))
    tab.on_players([{"name": "A", "team": "1", "kills": "40"}, {"name": "B", "team": "2", "kills": "1"}])
    tab.refresh()
    assert tab.type_lbl.text() == "ADVANCE & SECURE"
    assert "ahead" not in tab.strip._solo.lower() and tab.strip._headline == ""
    assert tab.time_lbl.text() == "12 min"


# Round 2 (02-8): the verifier's maps, CO-NightRaid.npj and the stock CP08.BMS, said
# "Joint Ops ahead by 46 kills".
@pytest.mark.parametrize("map_file, title, shown", [
    ("CO-NightRaid.npj", "", "Co-op"),
    ("CP08.BMS", "Operation: Something", "Co-op"),
    ("Jungle_Coop.bms", "", "Co-op"),
    ("Harbour.bms", "Harbour Co-op", "Co-op"),
    ("03TR.BMS", "Training: Weapons", "Training"),
])
def test_remote_co_op_is_not_scored_by_kills(qapp, map_file, title, shown):
    info = {"connected": True, "map_file": map_file, "map_title": title,
            "left_min": 0, "limit_min": 30}
    tab = make_tab(qapp, reader=Reader(), server_info=lambda: dict(info))
    tab.on_players([{"name": "Mako", "team": "1", "kills": "46"},
                    {"name": "Ham", "team": "1", "kills": "3"}])
    tab.refresh()
    assert "ahead" not in tab.strip._solo.lower() and tab.strip._headline == ""
    assert tab.strip._solo.startswith(shown) and "2 players" in tab.strip._solo
    assert not tab.graph.isVisible()


def test_a_remote_team_map_still_gets_its_kills_headline(qapp):
    info = {"connected": True, "map_file": "TDM-Spanaird.bms", "left_min": 12, "limit_min": 30}
    tab = make_tab(qapp, reader=Reader(), server_info=lambda: dict(info))
    tab.on_players([{"name": "A", "team": "1", "kills": "40"}, {"name": "B", "team": "2", "kills": "1"}])
    tab.refresh()
    assert "Co-op" not in tab.strip._solo


# ---- 9: map clock put back ----------------------------------------------------------
def test_map_clock_survives_the_pc_clock_going_back():
    clock = MapClock()
    t0 = 1_000_000.0
    assert clock.minutes_left(map_name="AS-X.npj", remaining=20, read_at=t0 + 20, now=t0 + 20) == 20
    back = t0 + 30 - 3600
    clock.minutes_left(map_name="AS-X.npj", remaining=20, read_at=back, now=back)
    assert clock.minutes_left(map_name="AS-X.npj", remaining=19, read_at=back + 5, now=back + 5) == 19


# ---- 10: teamless players ---------------------------------------------------------
def test_a_player_with_no_team_is_marked_and_counted_apart(qapp):
    tab = make_tab(qapp)
    players = [Player("REB1", 2, kills=1), Player("JO1", 1, kills=1), Player("JO2", 1, kills=1),
               Player("Joining", 0)]
    lists = tab.player_lists(as_snapshot(players))
    rebels = lists[1]
    assert rebels[0] == "REBELS (1) + 1 WITH NO TEAM YET"
    tab.show_snapshot(as_snapshot(players), {"connected": True})
    names = [tab.tables[1].item(r, 0).text() for r in range(tab.tables[1].rowCount())]
    assert "Joining (no team yet)" in names


# ---- 11 / 14: away and reconnecting -----------------------------------------------
def test_changes_found_on_opening_the_tab_say_so(qapp):
    before = as_snapshot(squad(1))
    zones = tuple(Zone(z.number, 1, z.secure, z.radius, 0, 0, z.pos) for z in before.zones)
    after = Snapshot(game_type=before.game_type, mission=before.mission, seconds_left=700.0, limit_min=30,
                     zones=zones, teams=before.teams, players=before.players)
    match = Match(before)
    tab = make_tab(qapp, reader=Reader(handle=object()), server_info=lambda: {"connected": True},
                   match_reader=match)
    tab.show()
    tab.hide()
    match.snapshot = after
    tab.show()
    lines = [tab.feed_list.item(i).text() for i in range(tab.feed_list.count())]
    assert lines and all("While this tab was closed" in line for line in lines)
    tab.hide()


def test_a_map_change_drop_says_reconnecting_and_keeps_the_graph(qapp):
    tab = make_tab(qapp)
    tab.show_snapshot(as_snapshot(squad(2)), {"connected": True})
    points = len(tab._graph)
    tab.show_snapshot(None, {"connected": False, "reconnecting": True})
    assert "reconnecting" in tab.status_lbl.text().lower()
    assert len(tab._graph) == points and points > 0


def test_the_status_does_not_claim_a_read_that_failed(qapp):
    class Nothing:
        def read(self, _handle):
            return None

    tab = make_tab(qapp, reader=Reader(handle=object(), status="Reading IPs from the connected server (process 77)."),
                   server_info=lambda: {"connected": True}, match_reader=Nothing())
    tab.refresh()
    assert "process 77" not in tab.status_lbl.text()
    assert "did not look like a running match" in tab.status_lbl.text()
