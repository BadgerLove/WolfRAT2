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

    def moved(self, actions):
        return {a.player["name"]: a.to_team for a in actions if isinstance(a, Move)}


STRONG = {"Ace": 1130, "Bob": 1090, "Cal": 1040, "Dee": 1000}       # average 1065
WEAK = {"Eve": 1010, "Fay": 980, "Gus": 950, "Hal": 900}            # average 960: score 105


# ---- the arithmetic ---------------------------------------------------------------------------

def test_the_lines_fit_the_chat_limit():
    for line in ab.skill_warning_lines():
        assert len(line) <= ab.CHAT_LIMIT, line
    assert ab.skill_warning_lines()[1] == "Swapping one player each way in 30s - !1 to volunteer"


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
    assert [line for line in says(done) if line.startswith("Moved to Rebels: ")]
    assert "Moved to Joint Ops: Hal" in says(done)
    assert rig.balancer.state == "cooldown"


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
    assert moves(rig.to_deadline())                                      # swapped (the test leaves the teams as they were)
    for _ in range(40):
        assert rig.tick(30) == []
    assert rig.balancer.held == "one rating swap already made this round"

    rig.round_id, rig.started = 8, rig.clock.now - 200
    assert rig.tick() == []                                              # seen in the new round: settling
    assert says(rig.tick(ab.SETTLE_SECONDS)) == ab.skill_warning_lines()


def test_one_correction_is_allowed_when_the_score_goes_past_100_after_a_swap():
    rig = Rig(STRONG, WEAK)                                              # score 105 (and the test leaves the teams as they were)
    assert len(moves(rig.to_deadline())) == 2
    assert rig.tick(ab.COOLDOWN_SECONDS) == []                           # cooled down, seen again: settling
    assert says(rig.tick(ab.SETTLE_SECONDS)) == ab.skill_warning_lines()
    assert len(moves(rig.tick(ab.COUNTDOWN_SECONDS))) == 2               # the correction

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
    assert list(moved) == ["Ace"]                                        # and the one who leaves it fairest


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

def test_a_volunteer_from_either_side_goes_when_that_makes_it_fair():
    rig = Rig(STRONG, WEAK)
    rig.to_warning()

    assert says(rig.balancer.volunteer("gus")) == ["Gus volunteered to join Joint Ops"]
    assert says(rig.balancer.volunteer("Ace")) == ["Ace volunteered to join Rebels"]
    assert rig.balancer.volunteer("Ace") == [] and rig.balancer.volunteer("Nobody") == []
    done = rig.tick(ab.COUNTDOWN_SECONDS)

    # 180 apart: the score lands on 15, fair enough, so the two volunteers go (Ace for Hal would be 10)
    assert rig.moved(done) == {"Ace": 2, "Gus": 1}


def test_a_volunteer_who_would_not_fix_it_is_not_used():
    rig = Rig(STRONG, WEAK)
    rig.to_warning()
    rig.balancer.volunteer("Dee")                                        # 1000: swapping Dee for anyone leaves it far off

    moved = rig.moved(rig.tick(ab.COUNTDOWN_SECONDS))

    assert "Dee" not in moved and moved["Hal"] == 1


# ---- the head-count balance picks by rating --------------------------------------------------------

def test_a_head_count_balance_moves_whoever_leaves_it_fairest():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 950, "E": 900}          # 5 v 3
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)

    warning = rig.to_warning()
    assert says(warning) == ab.warning_lines(1, 2)
    done = rig.tick(ab.COUNTDOWN_SECONDS)

    # after one move it is 4 v 4: moving C (1000) leaves 1012.5 v 1000 = 12.5; moving B leaves 1000 v 1012.5
    assert list(rig.moved(done)) in (["C"], ["B"]) and "Moved to Rebels: " in says(done)[0]


def test_volunteers_still_go_first_in_a_head_count_balance():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 950, "E": 900}
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)
    rig.to_warning()
    rig.balancer.volunteer("E")

    done = rig.tick(ab.COUNTDOWN_SECONDS)

    assert list(rig.moved(done)) == ["E"]          # the only volunteer goes, though C would leave it fairer


def test_with_more_volunteers_than_needed_the_one_who_leaves_it_fairest_goes():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 950, "E": 900}
    two = {"F": 1000, "G": 1000, "H": 1000}
    rig = Rig(one, two)
    rig.to_warning()
    rig.balancer.volunteer("E")
    rig.balancer.volunteer("B")

    done = rig.tick(ab.COUNTDOWN_SECONDS)

    assert list(rig.moved(done)) == ["B"]          # B leaves it 12.5 apart, E 62.5


def test_one_volunteer_and_two_needed_the_second_is_picked_by_rating():
    one = {"A": 1150, "B": 1050, "C": 1000, "D": 950, "E": 900, "X": 1000}   # 6 v 2
    two = {"F": 1000, "G": 1000}
    rig = Rig(one, two)
    rig.to_warning()
    rig.balancer.volunteer("E")

    moved = rig.moved(rig.tick(ab.COUNTDOWN_SECONDS))

    assert len(moved) == 2 and moved["E"] == 2
    # E (900) goes; with A the sides are 1000 v 1012.5, the nearest to level there is
    assert set(moved) == {"E", "A"}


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
    assert collector.balance_rating("Alpha") == 950.0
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
        panel = AutoBalancePanel(self.folder, say=self.said.append,
                                 move=lambda p, team: self.moved.append((p["name"], team)),
                                 set_jo_balance=lambda on: None, clock=self.clock, rng=random.Random(5))
        panel.game_type_source = lambda: AAS
        panel.current_map_source = lambda: "AAS-Doslin.bms"
        panel.rating_source = self.table.get
        panel.round_source = lambda: self.round
        panel.minutes_left_source = lambda: 20
        return panel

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

    assert rig.saved() == {"mode": "wolfrat", "gap": 2, "skill": True, "trigger": 45, "last_on": "wolfrat"}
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
    assert panel.status_text().startswith("Swapping one player each way in 30s - 0 volunteers")
    rig.poll(ab.COUNTDOWN_SECONDS)

    assert sorted(team for _name, team in rig.moved) == [1, 2] and ("Hal", 1) in rig.moved
    assert panel.status_text().startswith("Just balanced (Joint Ops 4 v Rebels 4)")


def test_panel_status_without_ratings_and_when_level(tmp_path):
    rig = PanelRig(tmp_path)
    panel = rig.panel
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))
    panel.rating_source = lambda _name: None
    rig.poll()
    assert panel.status_text() == ("Watching: Joint Ops 4 v Rebels 4. Rating: no ratings here "
                                   "(needs the match records, WolfRAT on the server's PC).")

    level = PanelRig(tmp_path, one={"A": 1000, "B": 1010}, two={"C": 1010, "D": 1000})
    level.panel.mode_combo.setCurrentIndex(level.panel.mode_combo.findData(ab.MODE_WOLFRAT))
    level.poll()
    assert level.panel.status_text() == "Watching: Joint Ops 2 v Rebels 2. Rating: level (acts at 50)."

    level.panel.skill_box.setChecked(False)
    level.poll()
    assert level.panel.status_text() == "Watching: Joint Ops 2 v Rebels 2."
