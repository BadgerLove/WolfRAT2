"""The player rating (mmr_rating.py): every duel fitted together, NEW under 100 duels."""
import sqlite3

import pytest

from wolfrat import mmr_core
from wolfrat import mmr_rating as mr
from wolfrat.mmr_rating import Ratings


def ratings_of(duels, **kw):
    strength, count = mr.fit(duels)
    return Ratings(strength, count, **kw)


def test_nobody_has_played_nothing_is_rated():
    ratings = ratings_of({})

    assert ratings.known() == 0 and ratings.table() == []
    assert ratings.text("Anyone") == "NEW" and ratings.value("Anyone") is None
    assert ratings.raw("Anyone") == 1000 and ratings.duels("Anyone") == 0


def test_even_players_sit_on_the_average():
    ratings = ratings_of({("a", "b"): 300, ("b", "a"): 300})

    assert ratings.value("a") == 1000 and ratings.value("b") == 1000


def test_the_one_who_wins_more_is_higher_and_the_gap_means_what_it_says():
    ratings = ratings_of({("strong", "weak"): 640, ("weak", "strong"): 360})

    gap = ratings.value("strong") - ratings.value("weak")
    assert gap > 0
    # won 64 of 100: about 100 points on the chess scale (the made-up average games pull it in a little)
    assert 85 <= gap <= 100
    assert mr.win_chance(ratings.value("strong"), ratings.value("weak")) == pytest.approx(0.64, abs=0.02)
    assert ratings.value("strong") + ratings.value("weak") == pytest.approx(2000, abs=2)


def test_who_you_beat_counts_not_only_how_often():
    """Two players with the same wins and losses: the one whose duels were against the strong
    player is rated higher than the one whose duels were against the weak player."""
    duels = {("top", "mid"): 300, ("mid", "top"): 100, ("mid", "low"): 300, ("low", "mid"): 100,
             ("x", "top"): 100, ("top", "x"): 100, ("y", "low"): 100, ("low", "y"): 100}
    ratings = ratings_of(duels)

    assert ratings.value("top") > ratings.value("mid") > ratings.value("low")
    assert ratings.value("x") > ratings.value("y") + 100
    # even against 'top' = about as good as 'top' (pulled in a little by the made-up average games)
    assert ratings.value("top") - 30 <= ratings.value("x") <= ratings.value("top")


def test_under_100_duels_is_new_and_at_100_the_number_shows():
    ratings = ratings_of({("vet", "other"): 500, ("other", "vet"): 500, ("fresh", "vet"): 60, ("vet", "fresh"): 39,
                          ("edge", "other"): 50, ("other", "edge"): 50})

    assert ratings.duels("fresh") == 99 and ratings.text("fresh") == "NEW" and ratings.value("fresh") is None
    assert ratings.duels("edge") == 100 and ratings.text("edge") == str(ratings.value("edge"))
    assert not ratings.rated("fresh") and ratings.rated("edge")
    assert ratings.known() == 3
    table = ratings.table()
    assert {row[1] for row in table} == {"vet", "other", "edge"}
    assert [row[0] for row in table] == sorted((row[0] for row in table), reverse=True)
    assert all(row[0] == ratings.value(row[1]) and row[2] == ratings.duels(row[1]) for row in table)
    assert ratings.raw("fresh") > 1000                      # kept for balancing, never shown


def test_a_few_lucky_duels_do_not_put_a_newcomer_on_top():
    """8 kills and no deaths against the best player: without the made-up average games that
    is 'infinitely strong'.  With them the newcomer stays well below a proven player."""
    duels = {("best", "rest"): 700, ("rest", "best"): 300, ("lucky", "best"): 8}
    strength, count = mr.fit(duels)
    ratings = Ratings(strength, count, min_duels=1)

    assert ratings.value("lucky") < ratings.value("best") + 60
    assert ratings.value("lucky") < 1150


def test_names_are_matched_without_regard_to_case():
    ratings = ratings_of({("fmj-badgerlove", "ez"): 80, ("ez", "fmj-badgerlove"): 40})

    assert ratings.text("FMJ-BadgerLove") == ratings.text("fmj-badgerlove") != "NEW"
    assert ratings.duels("EZ") == 120


def test_a_kill_on_yourself_and_empty_counts_are_ignored():
    strength, count = mr.fit({("a", "a"): 50, ("a", "b"): 0, ("a", "c"): 10})

    assert set(strength) == {"a", "c"} and count == {"a": 10, "c": 10}


def test_the_next_fit_starts_from_the_last_one_and_agrees_with_a_cold_one():
    first = {("a", "b"): 200, ("b", "a"): 100, ("b", "c"): 150, ("c", "b"): 150, ("c", "a"): 60, ("a", "c"): 140}
    later = dict(first)
    later[("c", "a")] += 25
    warm_start, _ = mr.fit(first)

    warm, _ = mr.fit(later, start=warm_start)
    cold, _ = mr.fit(later)

    for name in cold:
        assert mr.points(warm[name]) == pytest.approx(mr.points(cold[name]), abs=1)


def test_a_fit_out_of_time_stops_and_the_next_one_carries_on():
    duels = {("a", "b"): 900, ("b", "a"): 100, ("b", "c"): 900, ("c", "b"): 100, ("c", "d"): 900, ("d", "c"): 100}
    done, _ = mr.fit(duels)

    cut, _ = mr.fit(duels, budget=-1.0)                      # no time at all: one pass, then stop
    assert abs(mr.points(cut["a"]) - mr.points(done["a"])) > 5
    carried, _ = mr.fit(duels, start=cut)

    for name in done:
        assert mr.points(carried[name]) == pytest.approx(mr.points(done[name]), abs=1)


def test_one_pass_is_enough_to_stay_put_when_nothing_changed():
    duels = {("a", "b"): 200, ("b", "a"): 100, ("b", "c"): 150, ("c", "b"): 150}
    done, _ = mr.fit(duels)

    again, _ = mr.fit(duels, start=done, max_passes=1)

    for name in done:
        assert again[name] == pytest.approx(done[name], rel=1e-5)


def test_only_real_kills_in_the_records_are_duels():
    db = mmr_core.open_db(":memory:")
    db.execute("INSERT INTO rounds (id, started, mission, game_type) VALUES (1, 0.0, 'TDM-Test.bms', 65536)")
    rows = [("kill", "alpha", "bravo"), ("kill", "alpha", "bravo"), ("kill", "bravo", "alpha"),
            ("teamkill", "alpha", "charlie"), ("suicide", None, "alpha"), ("ai", None, "bravo"),
            ("died", None, "bravo"), ("kill", "", "bravo"), ("kill", "alpha", "alpha")]
    for how, killer, victim in rows:
        db.execute("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (1, 1.0, ?, ?, ?)",
                   (how, killer, victim))
    db.execute("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (NULL, 9.0, 'kill', 'bravo', 'alpha')")

    assert mr.load_duels(db) == {("alpha", "bravo"): 2, ("bravo", "alpha"): 1}
    ratings = Ratings.from_db(db)
    assert ratings.duels("Alpha") == 3 and ratings.raw("alpha") > ratings.raw("bravo")
    assert ratings.text("alpha") == "NEW"


def test_a_database_with_no_kills_table_rows_gives_empty_ratings():
    db = mmr_core.open_db(":memory:")

    ratings = Ratings.from_db(db)

    assert ratings.known() == 0 and ratings.text("x") == "NEW"
    assert isinstance(db, sqlite3.Connection)
