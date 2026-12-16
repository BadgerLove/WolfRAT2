"""Balance by rating (Dale 2026-12-11): one score for the teams = the gap between the sides'
average rating + 50 for each player one side has more.  A head-count balance picks who moves by
rating; with the numbers level and the score at the trigger, one player is swapped each way.
Nobody is moved in a round's first 45 seconds (they would spawn at the wrong base)."""

import json
import os
import random
import sys

import pytest

from wolfrat import auto_balance as ab
from wolfrat.auto_balance import Balancer, Move, Say
from tests.test_auto_balance import AAS, Clock, moves, says


def lineup(one, two):
    """Players from {name: rating} for each side, and the rating lookup."""
    players = [{"id": "0", "name": "Host", "team": "0"}]
    players += [{"id": str(10 + i), "name": name, "team": "1"} for i, name in enumerate(one)]
    players += [{"id": str(50 + i), "name": name, "team": "2"} for i, name in enumerate(two)]
    table = dict(one)
    table.update(two)
    return players, table


class Rig:
    def __init__(self, one, two, age=300.0, left=20, round_id=7, **kw):
        self.clock = Clock()
        self.players, self.table = lineup(one, two)
        self.balancer = Balancer(clock=self.clock, rng=random.Random(3), **kw)
        self.round_id, self.started, self.left = round_id, self.clock.now - age, left
        self.balancer.rating_of = self.table.get
        self.balancer.round_now = lambda: (self.round_id, self.clock.now - self.started)
        self.balancer.minutes_left = lambda: self.left

    def tick(self, seconds=0):
        self.clock.now += seconds
        return self.balancer.tick(self.players, True)

    def to_warning(self):
        assert self.tick() == []                          # seen: settling
        return self.tick(ab.SETTLE_SECONDS)

    def to_deadline(self):
        self.to_warning()
        return self.tick(ab.COUNTDOWN_SECONDS)

    def move(self, name, team):
        next(p for p in self.players if p["name"] == name)["team"] = str(team)

    def land(self, actions, restore=True):
        """The moves land: the next poll's player list shows them, which is when "Moved to" and
        the private lines come out and a swap counts (review 2026-12-15 B5).  With ``restore``
        the teams then go back as they were, so the test keeps its line-up."""
        before = {p["name"]: p["team"] for p in self.players}
        for action in actions:
            if isinstance(action, Move):
                self.move(action.player["name"], action.to_team)
        confirmed = self.tick(5)
        if restore:
            for player in self.players:
                player["team"] = before[player["name"]]
        return confirmed

    def moved(self, actions):
        return {a.player["name"]: a.to_team for a in actions if isinstance(a, Move)}


STRONG = {"Ace": 1130, "Bob": 1090, "Cal": 1040, "Dee": 1000}       # average 1065
WEAK = {"Eve": 1010, "Fay": 980, "Gus": 950, "Hal": 900}            # average 960: score 105


# ---- the arithmetic ---------------------------------------------------------------------------

def test_the_lines_fit_the_chat_limit():
    for line in ab.skill_warning_lines() + ab.auto_warning_lines(1, 2) + ab.auto_warning_lines(2, 6):
        assert len(line) <= ab.CHAT_LIMIT, line
    assert ab.skill_warning_lines()[1] == "Swapping one player each way in 30s, picked by rating"
    assert ab.auto_warning_lines(1, 2) == ["Auto-balance: Joint Ops have 2 more players than Rebels",
                                           "Evening the teams in 30s - players are picked by rating"]
    assert "!1" not in " ".join(ab.skill_warning_lines() + ab.auto_warning_lines(1, 2))      # nobody is asked


def test_the_score_is_the_gap_in_averages_plus_50_a_head():
    assert ab.score_of([1100, 1000], [1000, 900]) == 100
    assert ab.score_of([1000, 1000, 1000], [1000, 1000]) == 50          # level on rating, one more player
    assert ab.score_of([1000, 1000], [1050, 1050, 1050]) == -100         # small teams: the full 50 a head
    assert ab.score_of([1075, 1075], [1000, 1000, 1000]) == 25          # a player short but stronger
    assert ab.score_of([], [1000]) is None


def test_no_ratings_means_no_score():
    players, table = lineup(STRONG, WEAK)
    sides = ab.teams(players)
    assert ab.side_ratings(sides, None) is None
    assert ab.side_ratings(sides, lambda name: None) is None
    assert ab.side_ratings(sides, table.get)[1] == [1130.0, 1090.0, 1040.0, 1000.0]


def test_the_best_swap_is_the_pair_that_lands_nearest_zero():
    ratings = {1: [1130.0, 1090.0, 1040.0, 1000.0], 2: [1010.0, 980.0, 950.0, 900.0]}

    after, i, j = ab.best_swap(ratings)

    # swapping a and b moves the score by (a - b) / 2 here: 105 needs a pair 210 apart.  Ace
    # (1130) for Hal (900) is 230 apart = -10; Bob for Hal 190 apart = +10.  Either is 10 off.
    assert abs(after) == pytest.approx(10)
    assert (ratings[1][i], ratings[2][j]) in ((1130.0, 900.0), (1090.0, 900.0))


def test_it_is_not_always_the_best_player_who_moves():
    ratings = {1: [1300.0, 1150.0, 950.0, 900.0], 2: [1000.0, 1000.0, 1000.0, 1000.0]}     # score 75

    after, i, j = ab.best_swap(ratings)

    # the 1300 player would swing it to -75: the 1150 player for a 1000 makes it level
    assert ratings[1][i] == 1150.0 and after == pytest.approx(0)


# ---- a rating swap, start to finish ---------------------------------------------------------------

def test_level_numbers_and_a_big_score_warns_then_swaps_one_each_way():
    rig = Rig(STRONG, WEAK)

    warning = rig.to_warning()
    assert says(warning) == ab.skill_warning_lines() and moves(warning) == []
    assert rig.balancer.state == "countdown" and rig.balancer.why == "skill"
    assert rig.tick(ab.COUNTDOWN_SECONDS - 1) == []
    done = rig.tick(1)

    moved = rig.moved(done)
    assert len(moved) == 2 and sorted(moved.values()) == [1, 2]
    assert moved["Hal"] == 1 and (moved.get("Ace") == 2 or moved.get("Bob") == 2)
    assert says(done) == [] and rig.balancer._swaps == 0             # nothing said or counted yet (B5)
    said = says(rig.land(done, restore=False))
    assert [line for line in said if line.startswith("Moved to Rebels: ")]
    assert "Moved to Joint Ops: Hal" in said
    assert rig.balancer.state == "cooldown" and rig.balancer._swaps == 1


def test_under_the_trigger_nothing_happens_and_the_figure_can_be_changed():
    one = {"A": 1040, "B": 1020, "C": 1000}
    two = {"D": 1000, "E": 1000, "F": 1000}                              # score 20
    rig = Rig(one, two)
    for _ in range(20):
        assert rig.tick(10) == []
    assert rig.balancer.state == "idle" and rig.balancer.score == pytest.approx(20)

    rig.balancer.trigger = 20
    assert says(rig.to_warning()) == ab.skill_warning_lines()


def test_at_the_default_a_score_of_45_is_left_alone_and_50_is_not():
    quiet = Rig({"A": 1045, "B": 1045}, {"C": 1000, "D": 1000})
    for _ in range(10):
        assert quiet.tick(10) == []
    assert quiet.balancer.score == pytest.approx(45) and quiet.balancer.held == ""

    acts = Rig({"A": 1050, "B": 1050}, {"C": 1000, "D": 1000})
    assert says(acts.to_warning()) == ab.skill_warning_lines()


def test_a_difference_in_numbers_alone_never_starts_a_rating_swap():
    """The evening of 2026-12-11: 9 v 10, the two sides' ratings level, and their best player
    was swapped across.  A one-player difference with level ratings is left alone."""
    one = {"A": 1000, "B": 1000, "C": 1000}
    two = {"D": 1060, "E": 1000, "F": 1000, "G": 940}                    # level on rating, Rebels one more: -50
    rig = Rig(one, two)
    for _ in range(12):
        assert rig.tick(10) == []
    assert rig.balancer.score == pytest.approx(-50)
    assert rig.balancer.held == "the ratings are close, only the numbers differ"


def test_the_evening_it_went_wrong_is_left_alone_now():
    one = dict(zip("abcdefghi", (1129, 1099, 1074, 1024, 1011, 994, 950, 957, 912)))            # 9, average 1016.7
    two = dict(zip("jklmnopqrs", (1164, 1099, 1097, 1088, 1067, 1003, 950, 950, 950, 859)))     # 10, average 1022.7
    rig = Rig(one, two)
    for _ in range(12):
        assert rig.tick(10) == []
    # one player of ten counts about 24 now, not 50: the score is about -30, under the trigger
    assert -32 < rig.balancer.score < -28 and rig.balancer.held == ""


def test_a_side_one_player_short_and_weaker_gets_a_stronger_player():
    one = {"A": 1000, "B": 990, "C": 980}                                # average 990
    two = {"D": 1090, "E": 1020, "F": 1010, "G": 1000}                   # average 1030, and one more: -90
    rig = Rig(one, two)

    done = rig.to_deadline()

    moved = rig.moved(done)
    assert len(moved) == 2 and sorted(moved.values()) == [1, 2]
    stronger = next(name for name, team in moved.items() if team == 1)
    weaker = next(name for name, team in moved.items() if team == 2)
    assert rig.table[stronger] > rig.table[weaker]                       # the short side is made stronger


def test_an_extra_player_counts_less_on_big_teams():
    assert ab.player_points(4, 5) == 50 and ab.player_points(2, 3) == 50 and ab.player_points(4, 4) == 50
    assert ab.player_points(9, 10) == pytest.approx(50 * 4.5 / 9.5)      # 23.7
    assert ab.player_points(16, 16) == pytest.approx(50 * 4.5 / 16)
    assert ab.score_of([1000] * 10, [1000] * 9) == pytest.approx(23.68, abs=0.01)
    assert ab.average_gap({1: [1100, 1000], 2: [1000, 900]}) == 100 and ab.average_gap({1: [], 2: [1000]}) == 0


MILD_ONE = {"Ace": 1100, "Bob": 1070, "Cal": 1040, "Dee": 1000}          # average 1052.5
MILD_TWO = {"Eve": 1010, "Fay": 990, "Gus": 980, "Hal": 950}             # average 982.5: score 70


def test_only_one_rating_swap_a_round_and_again_in_the_next_round():
    rig = Rig(MILD_ONE, MILD_TWO)
    done = rig.to_deadline()
    assert moves(done)
    rig.land(done)                                                       # swapped (the test then puts the teams back)
    for _ in range(40):
        assert rig.tick(30) == []
    assert rig.balancer.held == "one rating swap already made this round"

    rig.round_id, rig.started = 8, rig.clock.now - 200
    assert rig.tick() == []                                              # seen in the new round: settling
    assert says(rig.tick(ab.SETTLE_SECONDS)) == ab.skill_warning_lines()


def test_one_correction_is_allowed_when_the_score_goes_past_100_after_a_swap():
    rig = Rig(STRONG, WEAK)                                              # score 105 (and the test puts the teams back)
    done = rig.to_deadline()
    assert len(moves(done)) == 2
    rig.land(done)
    assert rig.tick(ab.COOLDOWN_SECONDS) == []                           # cooled down, seen again: settling
    assert says(rig.tick(ab.SETTLE_SECONDS)) == ab.skill_warning_lines()
    done = rig.tick(ab.COUNTDOWN_SECONDS)
    assert len(moves(done)) == 2                                         # the correction
    rig.land(done)

    for _ in range(40):
        assert rig.tick(30) == []
    assert rig.balancer.held == "two rating swaps already made this round"


def test_nobody_is_moved_in_the_rounds_first_45_seconds():
    rig = Rig(STRONG, WEAK, age=0.0)

    assert rig.tick() == []                                              # 0 s in: seen
    assert says(rig.tick(ab.SETTLE_SECONDS)) == ab.skill_warning_lines()     # 20 s in: the warning may go out
    rig.balancer.deadline = rig.clock.now + 10                           # (a short warning, to land inside the hold)
    assert rig.tick(10) == [] and rig.balancer.state == "countdown"      # 30 s in: due, but held
    assert rig.balancer.held == "waiting for the round's first seconds to pass"
    assert rig.tick(14) == []                                            # 44 s in
    assert len(moves(rig.tick(1))) == 2                                  # 45 s in


def test_a_head_count_balance_waits_for_the_45_seconds_too():
    one = {"A": 1000, "B": 1000, "C": 1000, "D": 1000, "E": 1000}
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two, age=0.0)
    rig.to_warning()
    rig.balancer.deadline = rig.clock.now + 5

    assert rig.tick(5) == []                                             # 25 s in: held
    assert rig.tick(19) == []                                            # 44 s in
    assert len(moves(rig.tick(1))) == 1


def test_with_no_round_known_a_head_count_balance_is_not_held_up():
    """WolfRAT on another PC knows no round start: it balances the numbers as it always did."""
    one = {"A": 1000, "B": 1000, "C": 1000, "D": 1000}
    two = {"E": 1000, "F": 1000}
    rig = Rig(one, two)
    rig.balancer.round_now = lambda: None

    assert len(moves(rig.to_deadline())) == 1


def test_no_rating_swap_is_started_near_the_end_of_the_round():
    rig = Rig(STRONG, WEAK, left=4)
    for _ in range(10):
        assert rig.tick(10) == []
    assert rig.balancer.state == "idle" and rig.balancer.held == "the round is nearly over"

    rig.left = None                                                      # a map with no timer: no such limit
    assert says(rig.to_warning()) == ab.skill_warning_lines()


def test_a_swap_already_warned_goes_ahead_when_the_clock_runs_down():
    rig = Rig(STRONG, WEAK, left=6)
    rig.to_warning()
    rig.left = 4

    assert len(moves(rig.tick(ab.COUNTDOWN_SECONDS))) == 2


def test_the_teams_coming_right_during_the_warning_cancels_out_loud():
    rig = Rig(STRONG, WEAK)
    rig.to_warning()
    rig.table.update({"Ace": 980, "Bob": 970, "Cal": 960})               # score 17.5 (as if they had changed sides)

    assert says(rig.tick(5)) == [ab.CANCEL_LINE]
    assert rig.balancer.state == "idle"


def test_a_small_dip_under_the_trigger_does_not_cancel():
    one = {"A": 1040, "B": 1040, "C": 1010}
    two = {"D": 1000, "E": 1000, "F": 1000}                              # score 30
    rig = Rig(one, two)
    rig.balancer.trigger = 30
    rig.to_warning()
    rig.table["A"] = 1025                                                # score 25: under 30, over 20

    assert rig.tick(5) == [] and rig.balancer.state == "countdown"


def test_the_numbers_going_uneven_during_the_warning_becomes_a_head_count_balance():
    rig = Rig(STRONG, WEAK)
    rig.to_warning()
    rig.players.append({"id": "30", "name": "Ian", "team": "1"})
    rig.players.append({"id": "31", "name": "Jon", "team": "1"})         # 6 v 4
    rig.table.update({"Ian": 1000, "Jon": 1000})

    done = rig.tick(ab.COUNTDOWN_SECONDS)

    moved = rig.moved(done)
    assert list(moved.values()) == [2] and rig.balancer.why == "count"   # one player, bigger side to smaller
    assert list(moved) == ["Cal"]        # who leaves it fairest, the top two of a side of six left where they are


def test_no_swap_is_announced_when_none_would_help():
    one = {"A": 1100, "B": 1000}
    two = {"C": 1000, "D": 1000}                 # score 50: A for anybody makes it -50, B for anybody leaves 50
    rig = Rig(one, two)

    for _ in range(10):
        assert rig.tick(10) == []
    assert rig.balancer.held == "no swap would make it fairer"


# ---- the side that is winning the round is never made stronger ----------------------------------------

def test_who_is_winning_the_round():
    assert ab.round_leader(None) == 0 and ab.round_leader(((0, 0), (0, 0))) == 0
    assert ab.round_leader(((151, 134), (3, 2))) == 1                    # more zones and more kills (11 Dec, 21:23)
    assert ab.round_leader(((40, 42), (4, 1))) == 1                      # more zones, kills about level
    assert ab.round_leader(((40, 60), (4, 1))) == 0                      # more zones but well behind on kills: not clear
    assert ab.round_leader(((80, 40), (2, 2))) == 0                      # zones level: nobody is winning yet
    assert ab.round_leader(((30, 50), (0, 0))) == 2                      # no zones on the map: kills decide
    assert ab.round_leader(((9, 2), (0, 0))) == 0                        # too few kills to say
    assert ab.round_leader(((50, 46), (0, 0))) == 0                      # under a tenth apart
    assert ab.round_leader("junk") == 0


def test_the_lower_rated_side_is_left_alone_while_it_is_winning():
    rig = Rig(STRONG, WEAK)                                              # Joint Ops ahead on rating by 105
    rig.balancer.round_state = lambda: ((60, 80), (1, 3))                # ... and Rebels are winning the round
    for _ in range(10):
        assert rig.tick(10) == []
    assert rig.balancer.held == "the lower-rated side is winning the round"

    rig.balancer.round_state = lambda: ((80, 60), (3, 1))                # the stronger side is winning: act
    assert says(rig.to_warning()) == ab.skill_warning_lines()


def test_the_swap_is_called_off_when_the_lower_rated_side_takes_the_lead_during_the_warning():
    rig = Rig(STRONG, WEAK)
    rig.to_warning()
    rig.balancer.round_state = lambda: ((60, 80), (1, 3))

    assert says(rig.tick(5)) == [ab.CANCEL_LINE] and rig.balancer.state == "idle"


def test_a_round_state_that_fails_is_read_as_not_known():
    rig = Rig(STRONG, WEAK)

    def broken():
        raise RuntimeError("no zones")

    rig.balancer.round_state = broken
    assert says(rig.to_warning()) == ab.skill_warning_lines()


def test_the_collector_says_how_the_round_stands(tmp_path):
    import struct
    from tests.test_mmr_collector import FakePlayers, FakeServer, K
    from wolfrat import mmr_collector as mc
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    server.join(2, "Bravo", team=2)
    chain = 0x5000000
    server.u32(mc.ZONE_CHAIN_VA + 44, chain)
    server.u32(mc.ZONE_CHAIN_VA + 48, chain + 12)
    for i, team in enumerate((1, 2, 2)):
        entry, entity = 0x5100000 + i * 16, 0x5200000 + i * 0x1000
        server.u32(chain + 4 * i, entry)
        server.u32(entry, entity)
        server.put(entity + mc.ZONE_TEAM, bytes([team]))
    clock = Clock()
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(server), clock=clock)
    assert collector.round_state() is None
    assert collector._open()
    state = {'next_full': 0.0, 'game': 0}
    collector.step(clock.now, state)
    server.counter(1, K, 3)
    server.counter(2, K, 1)
    collector.step(clock.now + 1.0, state)

    assert collector.round_state() == ((3, 1), (1, 2))
    assert ab.round_leader(collector.round_state()) == 2                 # Bravo's side holds more zones (3 kills are too few to say)
    server.over(winner=1)
    collector.step(clock.now + 2.0, state)
    assert collector.round_state() is None                               # between rounds
    collector._close()


def test_too_few_players_for_a_swap():
    rig = Rig({"A": 1200}, {"B": 900})
    for _ in range(10):
        assert rig.tick(10) == []
    assert rig.balancer.held == "too few players for a swap"


def test_turned_off_or_with_no_ratings_there_is_no_rating_swap():
    rig = Rig(STRONG, WEAK)
    rig.balancer.skill_on = False
    for _ in range(10):
        assert rig.tick(10) == []

    rig = Rig(STRONG, WEAK)
    rig.balancer.rating_of = None
    for _ in range(10):
        assert rig.tick(10) == []
    assert rig.balancer.score is None


def test_a_source_that_fails_never_breaks_the_balance():
    rig = Rig(STRONG, WEAK)

    def broken():
        raise RuntimeError("database is locked")

    rig.balancer.round_now = broken
    for _ in range(5):
        assert rig.tick(10) == []
    assert rig.balancer.held == "the round is not known yet"


# ---- volunteers -------------------------------------------------------------------------------

def test_with_ratings_nobody_is_asked_and_typing_1_does_nothing():
    rig = Rig(STRONG, WEAK)
    warning = rig.to_warning()
    assert rig.balancer.auto is True and "!1" not in " ".join(says(warning))

    assert rig.balancer.volunteer("gus") == [] and rig.balancer.volunteer("Ace") == []
    assert rig.balancer.volunteers == {}
    moved = rig.moved(rig.tick(ab.COUNTDOWN_SECONDS))

    assert moved == {"Bob": 2, "Hal": 1}                                 # the pick, whoever typed !1


# ---- who WolfRAT never picks ----------------------------------------------------------------------

def test_the_top_players_of_a_side_are_protected():
    assert ab.protected([1000]) == set() and ab.protected([]) == set()
    assert ab.protected([900, 1100]) == {1}
    assert ab.protected([1000, 1100, 1050, 900, 950]) == {1}             # five a side: the top one
    assert ab.protected([1000, 1100, 1050, 900, 950, 980]) == {1, 2}     # six a side: the top two
    assert ab.protected([1000, 1000, 1000]) == {0}                       # level: the first of them


def test_a_rating_swap_never_moves_a_sides_top_player():
    """The first night: Nikolay, then jiaho twice - each time their side's best player."""
    rig = Rig(STRONG, WEAK)                              # Ace for Hal would leave -10, Bob for Hal +10
    moved = rig.moved(rig.to_deadline())

    assert "Ace" not in moved and "Eve" not in moved and moved == {"Bob": 2, "Hal": 1}


def test_when_only_a_top_player_could_fix_it_nothing_is_done():
    one = {"Star": 1300, "B": 1000, "C": 1000}
    two = {"D": 1000, "E": 1000, "F": 1000}              # score 100, and only moving Star would help
    rig = Rig(one, two)
    for _ in range(10):
        assert rig.tick(10) == []
    assert rig.balancer.held == "no swap would make it fairer"


def test_nobody_is_moved_twice_in_a_round_and_the_next_round_starts_afresh():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 1000, "E": 1000}        # 5 v 3 (the test leaves the teams as they were)
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)
    done = rig.to_deadline()
    first = list(rig.moved(done))
    rig.land(done)
    assert rig.tick(ab.COOLDOWN_SECONDS) == []
    rig.tick(ab.SETTLE_SECONDS)
    done = rig.tick(ab.COUNTDOWN_SECONDS)
    second = list(rig.moved(done))
    rig.land(done)
    assert rig.tick(ab.COOLDOWN_SECONDS) == []
    rig.tick(ab.SETTLE_SECONDS)
    done = rig.tick(ab.COUNTDOWN_SECONDS)
    third = list(rig.moved(done))
    rig.land(done)

    assert len({first[0], second[0], third[0]}) == 3 and "A" not in (first + second + third)

    rig.round_id, rig.started = 8, rig.clock.now - 200
    assert rig.tick(ab.COOLDOWN_SECONDS) == []
    rig.tick(ab.SETTLE_SECONDS)
    assert list(rig.moved(rig.tick(ab.COUNTDOWN_SECONDS))) == first      # a new round: the best pick again


def test_when_everybody_else_has_been_moved_the_numbers_are_still_evened():
    rig = Rig({"A": 1100, "B": 1000, "C": 1010}, {"D": 1000})
    rig.tick()                                                           # (the round is seen: the list is this round's)
    rig.balancer._moved = {"b", "c"}
    moved = rig.moved(rig.to_deadline())

    assert list(moved) == ["B"]                                          # somebody already moved before the top player


def test_of_two_equal_picks_the_latest_arrival_goes():
    one = {"A": 1150, "B": 1000, "C": 1000, "D": 1000, "E": 1000}
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)
    rig.balancer.arrived_at = {"B": 100.0, "C": 300.0, "D": 900.0, "E": 500.0}.get
    assert list(rig.moved(rig.to_deadline())) == ["D"]

    swap = Rig({"Top": 1200, "X": 1100, "Y": 1100, "Z": 1000}, {"T": 1000, "P": 900, "Q": 900, "R": 900})
    swap.balancer.arrived_at = {"Y": 800.0, "Q": 700.0, "X": 10.0}.get
    assert swap.moved(swap.to_deadline()) == {"Y": 2, "Q": 1}


def test_a_later_arrival_does_not_beat_a_clearly_better_pick():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 900, "E": 900}          # moving C or B leaves 12.5; D or E 37.5
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)
    rig.balancer.arrived_at = {"E": 900.0}.get

    assert list(rig.moved(rig.to_deadline())) in (["C"], ["B"])


def test_when_the_bigger_side_is_losing_its_lowest_rated_player_goes():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 950, "E": 900}
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)
    rig.balancer.round_state = lambda: ((20, 45), (1, 3))                # Rebels, the smaller side, are winning
    assert list(rig.moved(rig.to_deadline())) == ["E"]


# ---- what the players are told ------------------------------------------------------------------------

def tells(actions):
    return {a.name: a.text for a in actions if isinstance(a, ab.Tell)}


def test_each_moved_player_is_told_why_in_a_private_coloured_line():
    rig = Rig(STRONG, WEAK)
    rig.balancer.score_kept = lambda: True
    done = rig.to_deadline()
    assert tells(done) == {}                                             # told once the move shows (B5)
    told = tells(rig.land(done))

    assert told == {
        "Bob": "<cffff00>Auto-balance: <c00ff00>you were moved to Rebels <cc0c0c0>to even the teams on skill."
               " Your score is kept.",
        "Hal": "<cffff00>Auto-balance: <c00ff00>you were moved to Joint Ops <cc0c0c0>to even the teams on skill."
               " Your score is kept."}
    assert all(len(text) <= 118 for text in told.values())

    count = Rig({"A": 1150, "B": 1050, "C": 1000, "D": 950, "E": 900}, {"F": 1000, "G": 1000, "H": 1000})
    told = tells(count.land(count.to_deadline()))
    assert len(told) == 1
    assert list(told.values())[0].endswith("<cc0c0c0>to even the numbers.")           # score not kept: not promised


def test_the_lines_for_everybody_are_in_colour_when_wolfrat_picks():
    rig = Rig(STRONG, WEAK)
    warning = rig.to_warning()
    done = rig.land(rig.tick(ab.COUNTDOWN_SECONDS))

    assert [a.colour for a in warning] == [ab.NOTICE_COLOUR, ab.NOTICE_COLOUR]
    assert [(a.text, a.colour) for a in done if isinstance(a, Say)] == [
        ("Moved to Rebels: Bob", ab.MOVED_COLOUR), ("Moved to Joint Ops: Hal", ab.MOVED_COLOUR)]
    rig = Rig(STRONG, WEAK)
    rig.to_warning()
    rig.table.update({"Ace": 980, "Bob": 970, "Cal": 960})
    assert rig.tick(5) == [Say(ab.CANCEL_LINE, ab.NOTICE_COLOUR)]


def test_a_name_with_colour_codes_is_shown_plain_and_told_by_its_real_name():
    assert ab.shown("<cFF69B4>Rr</>") == "Rr" and ab.shown("a<b>c") == "a(b)c" and ab.shown("Plain") == "Plain"
    one = {"Ace": 1130, "<cFF69B4>Rr</>": 1090, "Cal": 1040, "Dee": 1000}
    rig = Rig(one, WEAK)
    done = rig.land(rig.to_deadline())

    assert "Moved to Rebels: Rr" in says(done)
    assert "<cFF69B4>Rr</>" in tells(done)                               # the helper finds the slot by the real name


# ---- with balancing by rating off, or no ratings: the old way exactly --------------------------------------

def test_with_rating_balance_off_it_asks_for_volunteers_and_picks_at_random_as_before():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 950, "E": 900}
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)
    rig.balancer.skill_on = False

    warning = rig.to_warning()
    assert rig.balancer.auto is False and rig.balancer.score is None
    assert warning == [Say(line) for line in ab.warning_lines(1, 2)]     # the !1 ask, no colour
    assert says(rig.balancer.volunteer("A")) == ["A volunteered to join Rebels"]
    done = rig.tick(ab.COUNTDOWN_SECONDS)

    assert rig.moved(done) == {"A": 2}                                   # the volunteer goes, top player or not
    assert done[1:] == []                                                # said once the move shows (B5)
    confirmed = rig.land(done)
    assert confirmed == [Say("Moved to Rebels: A")] and tells(confirmed) == {}


def test_with_no_ratings_it_is_the_old_way_too():
    rig = Rig({"A": 1, "B": 1, "C": 1, "D": 1}, {"E": 1, "F": 1})
    rig.balancer.rating_of = None
    assert rig.to_warning() == [Say(line) for line in ab.warning_lines(1, 2)]
    assert says(rig.balancer.volunteer("c")) == ["C volunteered to join Rebels"]
    assert rig.moved(rig.tick(ab.COUNTDOWN_SECONDS)) == {"C": 2}


# ---- the head-count balance picks by rating --------------------------------------------------------

def test_a_head_count_balance_moves_whoever_leaves_it_fairest():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 950, "E": 900}          # 5 v 3
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)

    warning = rig.to_warning()
    assert says(warning) == ab.auto_warning_lines(1, 2)
    done = rig.tick(ab.COUNTDOWN_SECONDS)

    # after one move it is 4 v 4: moving C (1000) leaves 1012.5 v 1000 = 12.5; moving B leaves 1000 v 1012.5
    assert list(rig.moved(done)) in (["C"], ["B"])
    assert "Moved to Rebels: " in says(rig.land(done))[0]


def test_a_very_full_server_still_picks(monkeypatch):
    monkeypatch.setattr(ab, "MAX_SETS", 10)
    ratings = {1: [1000.0 + 10 * i for i in range(12)], 2: [1000.0] * 6}

    picked = ab.best_movers(ratings, 1, 3)

    assert len(set(picked)) == 3 and all(0 <= i < 12 for i in picked)


# ---- the ratings and the round, from the match records -------------------------------------------------

def test_an_unproven_player_counts_a_little_lower_for_the_balance():
    from wolfrat.mmr_rating import NEW_MARGIN, Ratings, fit
    ratings = Ratings(*fit({("vet", "other"): 300, ("other", "vet"): 300, ("half", "vet"): 25, ("vet", "half"): 25}))

    assert ratings.balance("Never Seen") == 1000 - NEW_MARGIN
    assert ratings.balance("vet") == ratings.raw("vet")                  # proven: the number itself
    assert ratings.balance("half") == pytest.approx(ratings.raw("half") - NEW_MARGIN / 2)
    assert ratings.text("half") == "NEW"


def test_the_collector_gives_the_round_and_the_balance_rating(tmp_path):
    from tests.test_mmr_collector import FakePlayers, FakeServer
    from wolfrat import mmr_collector as mc
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    clock = Clock()
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(server), clock=clock)
    assert collector.round_now() is None and collector.balance_rating("Alpha") is None

    assert collector._open()
    assert collector.round_now() is None                                 # no round kept yet
    assert collector.balance_rating("Alpha") is None                   # no duel recorded = no ratings (04-players 19)
    collector.step(clock.now, {'next_full': 0.0, 'game': 0})
    clock.now += 12

    assert collector.round_now() == (1, pytest.approx(12))
    collector._close()
    assert collector.round_now() is None


# ---- the panel -------------------------------------------------------------------------------------

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication

from wolfrat.auto_balance_panel import SETTINGS_FILE, AutoBalancePanel

_app = QApplication.instance() or QApplication(sys.argv[:1])


class PanelRig:
    def __init__(self, folder, one=STRONG, two=WEAK):
        self.said, self.moved = [], []
        self.clock = Clock()
        self.folder = str(folder)
        self.players, self.table = lineup(one, two)
        self.round = (3, 300.0)
        self.panel = self.build()

    def build(self):
        panel = AutoBalancePanel(self.folder, say=self.said.append, move=self.server_move,
                                 set_jo_balance=lambda on: None, clock=self.clock, rng=random.Random(5))
        panel.game_type_source = lambda: AAS
        panel.current_map_source = lambda: "AAS-Doslin.bms"
        panel.rating_source = self.table.get
        panel.round_source = lambda: self.round
        panel.minutes_left_source = lambda: 20
        return panel

    def server_move(self, player, team):
        """The server makes the move: the next poll's player list shows it (review 2026-12-15 B5)."""
        self.moved.append((player["name"], team))
        next(p for p in self.players if p["name"] == player["name"])["team"] = str(team)

    def poll(self, seconds=5):
        self.clock.now += seconds
        self.panel.on_players(self.players)

    def saved(self):
        with open(os.path.join(self.folder, SETTINGS_FILE)) as f:
            return json.load(f)


def test_panel_rating_balance_is_on_by_default_at_50_and_only_live_with_wolfrats_own_balance(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel

    assert ab.DEFAULT_TRIGGER == 50
    assert panel.skill_box.isChecked() and panel.trigger_spin.value() == 50
    assert panel.balancer.skill_on and panel.balancer.trigger == 50
    assert not panel.skill_box.isEnabled() and not panel.trigger_spin.isEnabled()      # Automatic: Off

    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))
    assert panel.skill_box.isEnabled() and panel.trigger_spin.isEnabled()
    panel.skill_box.setChecked(False)
    assert not panel.trigger_spin.isEnabled() and panel.balancer.skill_on is False
    panel.skill_box.setChecked(True)
    panel.trigger_spin.setValue(45)

    assert rig.saved() == {"mode": "wolfrat", "gap": 2, "skill": True, "trigger": 45, "place": True,
                           "last_on": "wolfrat"}
    again = rig.build()
    assert again.balancer.trigger == 45 and again.skill_box.isChecked() and again.mode == ab.MODE_WOLFRAT


# ---- the moderators' switches: !autobalance and !mmrbalance ---------------------------------------

def test_autobalance_off_and_on_changes_what_the_players_tab_shows_and_stays(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))

    assert panel.chat_switch("!autobalance", "", "Ham") == (False, "Auto-balance is ON. !autobalance on / off")
    assert panel.chat_switch("!autobalance", "OFF", "Ham") == (True, "Auto-balance OFF by Ham")
    assert panel.mode == ab.MODE_OFF and panel.mode_combo.currentData() == ab.MODE_OFF
    assert rig.saved()["mode"] == "off" and rig.saved()["last_on"] == "wolfrat"
    assert panel.chat_switch("!autobalance", "off", "Ham") == (False, "Auto-balance is already OFF.")
    assert rig.build().mode == ab.MODE_OFF                               # still off after a restart

    assert panel.chat_switch("!autobalance", "on", "Ham") == (True, "Auto-balance ON by Ham")
    assert panel.mode == ab.MODE_WOLFRAT
    assert panel.chat_switch("!autobalance", "maybe", "Ham")[0] is False


def test_autobalance_on_goes_back_to_the_kind_the_owner_had(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_JOINTOPS))

    panel.chat_switch("!autobalance", "off", "Ham")
    assert panel.mode == ab.MODE_OFF
    panel.chat_switch("!autobalance", "on", "Ham")

    assert panel.mode == ab.MODE_JOINTOPS


def test_mmrbalance_switches_only_the_rating_swaps(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    assert panel.chat_switch("!mmrbalance", "", "Ham") == (False, "MMR balance is OFF: auto-balance is off.")
    assert panel.chat_switch("!mmrbalance", "on", "Ham") == (False, "Turn auto-balance on first: !autobalance on")

    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))
    assert panel.chat_switch("!mmrbalance", "", "Ham") == (False, "MMR balance is ON. !mmrbalance on / off")
    assert panel.chat_switch("!mmrbalance", "on", "Ham") == (False, "MMR balance is already ON.")
    assert panel.chat_switch("!mmrbalance", "off", "A Very Long Moderator Name 12345") == (
        True, "MMR balance OFF by A Very Long Moderator Name 12345")
    assert not panel.skill_box.isChecked() and panel.balancer.skill_on is False and panel.mode == ab.MODE_WOLFRAT
    assert rig.saved()["skill"] is False
    assert rig.build().balancer.skill_on is False                        # still off after a restart
    assert panel.chat_switch("!mmrbalance", "on", "Ham") == (True, "MMR balance ON by Ham")
    assert panel.skill_box.isChecked()


def test_mmrbalance_off_during_the_warning_calls_the_swap_off(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))
    rig.poll()
    rig.poll(ab.SETTLE_SECONDS)
    assert panel.balancer.state == "countdown"

    assert panel.chat_switch("!mmrbalance", "off", "Ham")[0] is True
    rig.poll(ab.COUNTDOWN_SECONDS)
    rig.poll(60)

    assert rig.moved == [] and panel.balancer.state == "idle"


def test_every_switch_line_fits_the_chat():
    assert all(len(line) <= ab.CHAT_LIMIT for line in (
        "MMR balance is OFF: auto-balance is off.", "MMR balance is OFF. !mmrbalance on / off",
        "Turn auto-balance on first: !autobalance on", "Auto-balance OFF by " + "N" * 32))


def test_panel_reads_an_old_settings_file_and_a_silly_figure(tmp_path):
    with open(os.path.join(str(tmp_path), SETTINGS_FILE), "w") as f:
        json.dump({"mode": "wolfrat", "gap": 3}, f)
    old = PanelRig(tmp_path).panel
    assert old.balancer.skill_on and old.balancer.trigger == 50 and old.balancer.gap == 3

    with open(os.path.join(str(tmp_path), SETTINGS_FILE), "w") as f:
        json.dump({"mode": "wolfrat", "gap": 2, "skill": False, "trigger": 5000}, f)
    odd = PanelRig(tmp_path).panel
    assert odd.balancer.skill_on is False and odd.balancer.trigger == 100


def test_panel_runs_a_rating_swap_from_polls_and_says_where_the_score_stands(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))

    rig.poll()
    assert panel.status_text() == ("Teams uneven on rating (Joint Ops 4 v Rebels 4) - warning the players shortly."
                                   " Rating: Joint Ops ahead by 105 (acts at 50).")
    rig.poll(ab.SETTLE_SECONDS)
    assert rig.said == ab.skill_warning_lines()
    assert panel.status_text().startswith("Swapping one player each way in 30s - players picked by rating (")
    rig.poll(ab.COUNTDOWN_SECONDS)

    assert sorted(team for _name, team in rig.moved) == [1, 2] and ("Hal", 1) in rig.moved
    assert panel.status_text().startswith("Moving players - waiting for the server to show the move")
    rig.poll()                                                           # the list shows the swap
    assert panel.status_text().startswith("Just balanced: 2 moved (Joint Ops 4 v Rebels 4)")


def test_panel_sends_the_private_line_and_the_coloured_lines_through_the_helper(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    private, public = [], []
    panel.private_source = lambda name, text: private.append((name, text)) or True
    panel.broadcast_source = lambda anchor, text: public.append((anchor, text)) or True
    panel.score_kept_source = lambda: True
    panel.arrived_source = lambda name: None
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))
    rig.poll()
    rig.poll(ab.SETTLE_SECONDS)
    rig.poll(ab.COUNTDOWN_SECONDS)
    rig.poll()                                                           # said once the list shows the swap

    assert rig.said == []                                                # nothing the plain way
    assert [text for _anchor, text in public] == [
        "<cff8000>Auto-balance: teams are uneven on skill",
        "<cff8000>Swapping one player each way in 30s, picked by rating",
        "<c00ff00>Moved to Rebels: Bob", "<c00ff00>Moved to Joint Ops: Hal"]
    assert {anchor for anchor, _text in public} == {"Ace"}               # any player on the server carries it
    assert [name for name, _text in private] == ["Bob", "Hal"]
    assert all(text.endswith("Your score is kept.") for _name, text in private)
    assert sorted(rig.moved) == [("Bob", 2), ("Hal", 1)]


def test_panel_falls_back_to_the_plain_lines_when_the_helper_is_not_there(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    tried = []
    panel.broadcast_source = lambda anchor, text: tried.append(anchor) and False
    panel.private_source = lambda name, text: 1 / 0                      # a helper that breaks
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))
    rig.poll()
    rig.poll(ab.SETTLE_SECONDS)
    rig.poll(ab.COUNTDOWN_SECONDS)
    rig.poll()                                                           # said once the list shows the swap

    assert tried[:3] == ["Ace", "Bob", "Cal"]                            # three names tried, then the plain way
    assert rig.said == ab.skill_warning_lines() + ["Moved to Rebels: Bob", "Moved to Joint Ops: Hal"]
    assert sorted(rig.moved) == [("Bob", 2), ("Hal", 1)]


def test_the_collector_knows_who_arrived_when(tmp_path):
    from tests.test_mmr_collector import FakePlayers, FakeServer
    from wolfrat import mmr_collector as mc
    server = FakeServer()
    server.join(1, "Early", team=1)
    clock = Clock()
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(server), clock=clock)
    assert collector.arrived("Early") is None
    assert collector._open()
    state = {'next_full': 0.0, 'game': 0}
    t0 = clock.now
    collector.step(t0, state)
    server.join(2, "Late", team=2)
    collector.step(t0 + 60.0, state)

    assert collector.arrived("early") == t0 and collector.arrived("LATE") == t0 + 60.0
    server.put(server.slot(1) + mc.ACTIVE, b"\x00")                      # Early leaves ...
    collector.step(t0 + 120.0, state)
    assert collector.arrived("Early") is None
    server.join(1, "Early", team=1)                                      # ... and a rejoin is a new arrival
    collector.step(t0 + 180.0, state)
    assert collector.arrived("Early") == t0 + 180.0 > collector.arrived("Late")
    collector._close()


def test_panel_status_without_ratings_and_when_level(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))
    panel.rating_source = lambda _name: None
    rig.poll()
    assert panel.status_text() == ("Watching: Joint Ops 4 v Rebels 4. Rating: no ratings here yet "
                                   "(needs the match records on the server's PC and players with duels "
                                   "in them) - players can volunteer with !1, the rest are picked at random.")

    level = PanelRig(tmp_path, one={"A": 1000, "B": 1010}, two={"C": 1010, "D": 1000})
    level.panel.mode_combo.setCurrentIndex(level.panel.mode_combo.findData(ab.MODE_WOLFRAT))
    level.poll()
    assert level.panel.status_text() == "Watching: Joint Ops 2 v Rebels 2. Rating: level (acts at 50)."

    level.panel.skill_box.setChecked(False)
    level.poll()
    assert level.panel.status_text() == "Watching: Joint Ops 2 v Rebels 2."
