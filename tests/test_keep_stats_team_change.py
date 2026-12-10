"""Keep stats on team change (Dale 2026-12-10, for tournaments): the game wipes a
player's record when they change side (Server_ChangeEntityTeam @0x518D70, kong.c
268277: CPlayerStats_ResetAllArrays on slot+72, the hill score at slot+94380 left
alone), so WolfRAT puts back what they had a second before."""

import struct

import pytest

from tests.test_keep_stats import Clock, FakeServer
from wolfrat.keep_stats import (COUNTER_COUNT, COUNTERS_OFFSET, DEATHS, FRIENDLY_KILLS, HILL_OFFSET, KILLS,
                                NOT_A_COUNT, POINTS, StatsKeeper, status_text)


@pytest.fixture
def server():
    return FakeServer()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def told():
    return []


@pytest.fixture
def keeper(clock, told):
    return StatsKeeper(clock=clock, restored=lambda *args: told.append(args))


def _hill(server, index):
    return struct.unpack("<i", server.read(server.slot(index) + HILL_OFFSET, 4))[0]


def _set_hill(server, index, value):
    server._put(server.slot(index) + HILL_OFFSET, struct.pack("<i", value))


def test_switching_sides_keeps_kills_deaths_and_points(server, keeper, told):
    server.join(1, "Switcher", team=1)
    server.play(1, kills=12, deaths=4, points=90)
    keeper.tick(server)
    server.change_team(1, 2)
    keeper.tick(server)
    assert (server.get(1, KILLS), server.get(1, DEATHS), server.get(1, POINTS)) == (12, 4, 90)
    assert told == [("Switcher", 12, 4)]
    keeper.tick(server)                             # nothing more happens on the next look
    assert server.get(1, KILLS) == 12 and len(told) == 1


def test_only_the_counters_are_written_and_dword_35_stays_the_games(server, keeper):
    server.join(1, "Switcher", team=1)
    server.play(1, kills=3)
    keeper.tick(server)
    server.change_team(1, 2)                         # dword 35 goes to 0 with the rest
    server.writes.clear()
    keeper.tick(server)
    assert server.writes == [(server.slot(1) + COUNTERS_OFFSET, COUNTER_COUNT * 4)]
    assert server.get(1, NOT_A_COUNT) == 0


def test_the_hill_score_is_not_added_twice(server, keeper):
    server.join(1, "King", team=1)
    server.play(1, kills=2)
    _set_hill(server, 1, 50)
    keeper.tick(server)
    server.change_team(1, 2)                         # the game leaves the hill score alone
    keeper.tick(server)
    assert _hill(server, 1) == 50 and server.get(1, KILLS) == 2


def test_a_kill_on_the_new_side_inside_the_same_second_is_kept_on_top(server, keeper):
    server.join(1, "Quick", team=1)
    server.play(1, kills=10, deaths=3)
    keeper.tick(server)
    server.change_team(1, 2)
    server.play(1, kills=1)
    keeper.tick(server)
    assert (server.get(1, KILLS), server.get(1, DEATHS)) == (11, 3)


def test_switching_there_and_back_keeps_everything(server, keeper):
    server.join(1, "Back", team=1)
    server.play(1, kills=5, deaths=1)
    keeper.tick(server)
    server.change_team(1, 2)
    keeper.tick(server)
    server.set(1, KILLS, 7)                         # two more on the new side
    keeper.tick(server)
    server.change_team(1, 1)
    keeper.tick(server)
    assert (server.get(1, KILLS), server.get(1, DEATHS)) == (7, 1)


def test_auto_balance_moving_two_players_at_once(server, keeper, told):
    server.join(1, "A", team=1)
    server.play(1, kills=8)
    server.join(2, "B", team=1)
    server.play(2, kills=3, deaths=6)
    keeper.tick(server)
    server.change_team(1, 2)
    server.change_team(2, 2)
    keeper.tick(server)
    assert server.get(1, KILLS) == 8 and (server.get(2, KILLS), server.get(2, DEATHS)) == (3, 6)
    assert sorted(t[0] for t in told) == ["A", "B"]


def test_a_whole_server_swap_is_not_taken_for_a_new_round(server, keeper):
    """Everyone with a score switched: the 'every score went to zero' backstop
    must not drop the players waiting to rejoin."""
    server.join(1, "Waiting", team=1)
    server.play(1, kills=4)
    server.join(2, "Mover", team=1)
    server.play(2, kills=6)
    keeper.tick(server)
    server.leave(1)
    keeper.tick(server)
    server.change_team(2, 2)
    keeper.tick(server)
    assert "Waiting" in keeper.saved and server.get(2, KILLS) == 6


def test_a_whole_server_swap_keeps_the_rejoin_list_even_with_team_change_off(server, keeper):
    keeper.keep_on_team_change = False
    server.join(1, "Waiting", team=1)
    server.play(1, kills=4)
    server.join(2, "Mover", team=1)
    server.play(2, kills=6)
    keeper.tick(server)
    server.leave(1)
    keeper.tick(server)
    server.change_team(2, 2)
    keeper.tick(server)
    assert "Waiting" in keeper.saved and server.get(2, KILLS) == 0


def test_an_admins_zero_score_with_no_team_change_stays_zero(server, keeper, told):
    server.join(1, "Zeroed", team=1)
    server.play(1, kills=9)
    keeper.tick(server)
    server.zero_score(1)
    keeper.tick(server)
    keeper.tick(server)
    assert server.get(1, KILLS) == 0 and told == []


def test_a_team_change_that_wiped_nothing_writes_nothing(server, keeper):
    server.join(1, "Odd", team=1)
    server.play(1, kills=2)
    keeper.tick(server)
    server.bytes[server.slot(1) + 416] = 2          # team byte only
    server.writes.clear()
    keeper.tick(server)
    assert server.writes == []


def test_a_player_with_only_points_keeps_them(server, keeper):
    server.join(1, "Medic", team=1)
    server.play(1, points=40)
    keeper.tick(server)
    server.change_team(1, 2)
    keeper.tick(server)
    assert server.get(1, POINTS) == 40


def test_a_player_with_nothing_yet_is_left_alone(server, keeper, told):
    server.join(1, "New", team=1)
    keeper.tick(server)
    server.change_team(1, 2)
    server.writes.clear()
    keeper.tick(server)
    assert server.writes == [] and told == []


def test_unticked_the_game_wipe_stands(server, keeper, told):
    keeper.keep_on_team_change = False
    server.join(1, "Plain", team=1)
    server.play(1, kills=6)
    keeper.tick(server)
    server.change_team(1, 2)
    keeper.tick(server)
    assert server.get(1, KILLS) == 0 and told == []


def test_it_works_with_restore_disconnected_stats_unticked(server, keeper):
    keeper.enabled = False
    server.join(1, "Only", team=1)
    server.play(1, kills=6)
    keeper.tick(server)
    server.change_team(1, 2)
    keeper.tick(server)
    assert server.get(1, KILLS) == 6
    server.leave(1)                                 # and a rejoin is not restored
    keeper.tick(server)
    assert keeper.saved == {}
    server.join(2, "Only")
    keeper.tick(server)
    assert server.get(2, KILLS) == 0


def test_a_write_that_fails_is_tried_again_next_second(server, keeper, told):
    server.join(1, "Retry", team=1)
    server.play(1, kills=4, deaths=2)
    keeper.tick(server)
    server.change_team(1, 2)
    real_write = server.write
    server.write = lambda *_args: (_ for _ in ()).throw(OSError("denied"))
    keeper.tick(server)
    assert server.get(1, KILLS) == 0 and told == []
    server.write = real_write
    keeper.tick(server)
    assert (server.get(1, KILLS), server.get(1, DEATHS)) == (4, 2) and told == [("Retry", 4, 2)]


def test_rejoin_then_pick_a_team_keeps_kills_made_since_the_rejoin(server, keeper):
    """The old guard put back only the rejoin copy; now the second before the switch is used."""
    server.join(1, "Picker", team=1)
    server.play(1, kills=7, deaths=2)
    keeper.tick(server)
    server.leave(1)
    keeper.tick(server)
    server.join(2, "Picker", team=1)
    keeper.tick(server)
    server.set(2, KILLS, 9)                          # two more after coming back
    keeper.tick(server)
    server.change_team(2, 2)
    keeper.tick(server)
    keeper.tick(server)
    assert (server.get(2, KILLS), server.get(2, DEATHS)) == (9, 2)


def test_rejoin_guard_does_not_add_the_hill_score_twice(server, keeper):
    keeper.keep_on_team_change = False               # the guard on its own
    server.join(1, "King", team=1)
    _set_hill(server, 1, 30)
    server.play(1, kills=1)
    keeper.tick(server)
    server.leave(1)
    keeper.tick(server)
    server.join(2, "King", team=1)
    keeper.tick(server)
    assert _hill(server, 2) == 30
    server.change_team(2, 2)
    keeper.tick(server)
    assert _hill(server, 2) == 30 and server.get(2, KILLS) == 1


def test_friendly_kills_come_back_too(server, keeper):
    """No reset of the team-kill count by switching sides."""
    server.join(1, "Careless", team=1)
    server.play(1, kills=3)
    server.set(1, FRIENDLY_KILLS, 2)
    keeper.tick(server)
    server.change_team(1, 2)
    keeper.tick(server)
    assert server.get(1, FRIENDLY_KILLS) == 2


def test_the_career_watcher_is_told_the_score_was_put_back(server, keeper):
    seen = []
    keeper.watch = lambda slots, rebased: seen.append((slots, rebased))
    server.join(1, "Watched", team=1)
    server.play(1, kills=5)
    keeper.tick(server)
    server.change_team(1, 2)
    keeper.tick(server)
    slots, rebased = seen[-1]
    assert slots[0].kills == 5 and slots[0].key in rebased


def test_status_text_names_both(server, keeper):
    server.join(1, "X")
    keeper.tick(server)
    text = status_text(keeper)
    assert "rejoin" in text and "changes team" in text
    keeper.enabled = False
    text = status_text(keeper)
    assert "rejoin" not in text and "changes team" in text and text.startswith("On")
