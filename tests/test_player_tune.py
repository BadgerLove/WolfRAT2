"""Auto-tune per player (2026-11-23, tmp/autotune2/SPEC.md): the tuner that
learns each player's own Extra from the helper's per-slot tune rows.

The helper side is faked here as the SPEC describes it: counters that only
grow (or start again from 0), and the centre the helper tests a player on."""

import json
import math
import random
import statistics
import time

import pytest

from wolfrat import lag_comp as lc
from wolfrat import player_tune as pt

G = 70                       # the server Extra
T0 = 1_700_000_000.0         # wall-clock seconds


def _damaged_names(folder):
    return {p.name for p in folder.glob(pt.FILE_NAME + ".damaged-*")}


def _damaged(folder, before=frozenset()):
    """The copy of a broken tune file that the last load kept (safe_store:
    .damaged-<date>, never written over): the one that was not there ``before``.
    (Not 'the newest by mtime': two copies made in one file-time tick tie, and a
    ...-S-2 copy then outranked the ...-S+1 one made after it.)"""
    kept = sorted(_damaged_names(folder) - set(before))
    assert len(kept) == 1, f"expected one new damaged copy, found {kept}"
    return folder / kept[0]


def _row(name="ez", slot=3, ping=60, center=G, **counts):
    return lc.PlayerTuneRow(slot, name, ping, 0x100 + slot, center_ms=center, **counts)


class Seat:
    """One player in one slot as the helper shows them.  ``look`` adds shots
    to the counters and lets the tuner read the row; ``follow`` = the helper
    takes the value WolfRAT wants on (Watch: at once).

    The look right after the helper's centre has moved is never learned from
    (the centre must be the same at both ends of a look), so a player who
    arrives with a learned value gets one quiet look first."""

    def __init__(self, tuner, name="ez", slot=3, ping=60, mode=pt.WATCH, g=G, now=T0):
        self.tuner, self.mode, self.g, self.now = tuner, mode, g, now
        self.row = _row(name, slot, ping, center=g)
        self.arrival = tuner.observe([self.row], g, mode, self.now)
        self.follow()
        if self.row.center_ms != g:
            self.look()

    def look(self, dw=0, dl=0, uw=0, ul=0, follow=True, seconds=1.0):
        r = self.row
        r.down_wins += dw
        r.down_losses += dl
        r.up_wins += uw
        r.up_losses += ul
        r.steps += 10 + dw + dl + uw + ul
        self.now += seconds
        moves = self.tuner.observe([r], self.g, self.mode, self.now)
        if follow:
            self.follow()
        return moves

    def follow(self):
        h, extra = self.tuner.wants([self.row], self.g, self.mode).get(self.row.slot, (0, self.g))
        self.row.want_hash, self.row.want_extra_ms = h, extra
        self.row.center_ms = lc.personal_extra(extra if h else self.g, self.g, self.row.ping)

    @property
    def entry(self):
        return self.tuner.entry(self.row.name)


@pytest.fixture
def tuner(tmp_path):
    return pt.PlayerTuner(tmp_path / pt.FILE_NAME)


# ------------------------------------------------------------ the scores
def test_the_constants_are_the_specs():
    assert (pt.PT_SPREAD_MS, pt.PT_STEP_MS, pt.PT_UP_LIMIT_MS, pt.PT_UP_TOTAL_MS) == (40, 20, 40, 250)
    assert (pt.PT_ADOPT_WAIT_S, pt.PT_MIN_BETWEEN, pt.PT_FADE_DAYS, pt.PT_FADE_PING_MS) == (
        120, 150, 14, 50)
    assert (pt.CUSUM_WIN, pt.CUSUM_LOSS, pt.CUSUM_DOWN_H, pt.CUSUM_UP_H) == (0.262, -0.357, 4.7, 6.0)
    assert pt.CUSUM_WIN == pytest.approx(math.log(0.65 / 0.5), abs=5e-4)
    assert pt.CUSUM_LOSS == pytest.approx(math.log(0.35 / 0.5), abs=5e-4)
    # The safety rule (2026-12-07): the last 400 disagreeing shots of a direction,
    # 200 or more of them, 60 % or more won by the other side.
    assert (pt.PT_WINDOW, pt.PT_MIN_SHOTS, pt.PT_MIN_WIN_PCT) == (400, 200, 60)


def test_each_disagreeing_shot_moves_its_score_and_a_score_never_goes_below_0(tuner):
    s = Seat(tuner)
    s.look(dw=1)
    assert s.entry.down == pytest.approx(0.262)
    s.look(dl=1)
    assert s.entry.down == 0.0                          # max(0, 0.262 - 0.357)
    s.look(dl=3)
    assert s.entry.down == 0.0                          # floored, not -1.071
    s.look(dw=3)
    assert s.entry.down == pytest.approx(0.786)
    s.look(dl=1)
    assert s.entry.down == pytest.approx(0.429)
    # In one look the order is not known: spread evenly (win, loss, win).
    s.look(dw=2, dl=1)
    assert s.entry.down == pytest.approx(0.429 + 0.262 - 0.357 + 0.262)
    # The up score is its own; a tie in one look counts the win first.
    s.look(uw=1, ul=1)
    assert s.entry.up == 0.0 and s.entry.down == pytest.approx(0.596)
    assert (s.entry.down_wins, s.entry.down_losses, s.entry.up_wins, s.entry.up_losses) == (
        6, 6, 1, 1)
    assert s.entry.since_move == 14 and s.entry.offset == 0
    # The recent shots of each direction are counted beside them (the safety rule).
    e = s.entry
    assert (e.window_down_wins, e.window_down_losses, e.window_up_wins, e.window_up_losses) == (
        6.0, 6.0, 1.0, 1.0)
    # Shots where the two answers agree change nothing.
    s.look()
    assert s.entry.since_move == 14


def test_a_move_down_needs_a_score_of_4_7_and_200_recent_shots(tuner):
    s = Seat(tuner)
    s.look(dw=150)                                      # far over the line, but 150 recent
    assert s.entry.offset == 0 and s.entry.down == pt.CUSUM_DOWN_H    # shots are not 200: held
    s.look(dl=50)                                       # 200 recent shots now, 150 of them wins,
    assert s.entry.down == 0.0                          # and the score is back at 0
    s.look(dw=17)                                       # 17 x 0.262 = 4.454
    assert s.entry.offset == 0 and s.entry.since_move == 217
    moves = s.look(dw=1)                                # 4.716
    assert s.entry.offset == -20 and s.row.want_extra_ms == 50
    assert [m["message"] for m in moves] == [
        "Auto-tune (watch): ez Extra +70 -> +50 - of the last 218 shots where -40 and the "
        "current answer disagreed, -40 hit 168"]
    m = moves[0]
    assert (m["why"], m["from"], m["to"], m["offset_from"], m["offset_to"]) == ("down", 70, 50, 0, -20)
    assert (m["shots"], m["wins"], m["ping"], m["server_extra"], m["mode"]) == (218, 168, 60, 70, "watch")
    assert m["score"] == pytest.approx(4.716)
    # Both scores, the counts and the recent shots start again after a move.
    e = s.entry
    assert (e.down, e.up, e.since_move, e.down_wins, e.up_losses) == (0.0, 0.0, 0, 0, 0)
    assert (e.window_down_wins, e.window_down_losses, e.window_up_wins, e.window_up_losses) == (
        0.0, 0.0, 0.0, 0.0)
    assert e.ping == 60 and len(e.moves) == 1


def test_a_score_over_its_line_waits_for_150_shots(tuner):
    # 200 recent shots of one direction are 150 shots since the last move as well,
    # so by itself the spacing only shows on an entry whose recent shots are there
    # already (written by hand here).
    tuner.players["Kit"] = pt.PlayerEntry("Kit", window_down_wins=150.0, window_down_losses=50.0)
    s = Seat(tuner, name="Kit")
    s.look(dw=18)                                       # 4.716, but only 18 shots
    s.look(ul=131)
    assert s.entry.offset == 0 and s.entry.since_move == 149
    s.look(ul=1)                                        # the 150th: the score still stands
    assert s.entry.offset == -20


def test_the_message_gives_the_recent_shots_and_how_many_the_other_value_hit(tuner):
    s = Seat(tuner)
    s.look(dl=120)
    s.look(dw=179)                                      # 179 of 299: not 60 % yet
    assert s.entry.offset == 0
    moves = s.look(dw=1)                                # 180 of 300
    assert [m["message"] for m in moves] == [
        "Auto-tune (watch): ez Extra +70 -> +50 - of the last 300 shots where -40 and the "
        "current answer disagreed, -40 hit 180"]


def test_a_move_up_needs_the_stricter_score_of_6(tuner):
    s = Seat(tuner)
    s.look(uw=150)                                      # held at 6.0: 150 recent shots are not 200
    assert s.entry.offset == 0 and s.entry.up == pt.CUSUM_UP_H
    s.look(ul=50)                                       # 200 recent shots, 150 wins; score 0
    s.look(uw=22)                                       # 5.764
    assert s.entry.offset == 0 and s.entry.since_move == 222
    moves = s.look(uw=1)                                # 6.026
    assert s.entry.offset == 20 and s.row.center_ms == 90
    assert moves[0]["message"] == ("Auto-tune (watch): ez Extra +70 -> +90 - of the last 223 "
                                   "shots where +40 and the current answer disagreed, +40 hit 173")


def test_down_comes_first_when_both_scores_are_over_their_line(tuner):
    # Both ready at the same shot: scores over their lines, 200 recent wins each,
    # and one shot short of 150 since the last move (written by hand).
    tuner.players["Kit"] = pt.PlayerEntry("Kit", down=5.0, up=7.0, since_move=149,
                                          window_down_wins=200.0, window_up_wins=200.0)
    s = Seat(tuner, name="Kit")
    moves = s.look(uw=1)                                # the 150th shot, an up win at that
    assert s.entry.offset == -20 and moves[0]["why"] == "down"


def test_moves_are_20_ms_and_200_recent_shots_apart(tuner):
    s = Seat(tuner)
    s.look(dw=200)
    assert s.entry.offset == -20
    s.look()                                            # the helper's centre moves: not fed
    s.look(dw=199)                                      # a full score again at once...
    assert s.entry.offset == -20 and s.entry.since_move == 199
    assert s.entry.down == pt.CUSUM_DOWN_H              # ...held: the recent shots began again
    s.look(dw=1)                                        # the 200th since the move
    assert s.entry.offset == -40 and s.row.center_ms == 30
    assert [(m["from"], m["to"]) for m in s.entry.moves] == [(70, 50), (50, 30)]


# ------------------------------------------------------------ the safety rule
# 2026-12-07.  Besides its score a move needs the player's RECENT shots of that
# direction to agree: the last 400 (older ones fade out), 200 or more of them,
# 60 % or more won by the other side.  Until 2.10.39 it was 55 % of ALL the shots
# since the player's last move, with no minimum.

def _fights(p, n, rng, repeat=0.5, fight=6):
    """n disagreeing shots of one direction (True = the other value hit) as they
    come in play: in fights.  Inside a fight a shot repeats the answer before it
    with probability ``repeat`` (the shots of one fight are not independent),
    else it is a fresh draw, a win with probability ``p``.  A fight is 1 + an
    exponential (mean ``fight``) shots long."""
    out = []
    while len(out) < n:
        last = None
        for _ in range(1 + int(rng.expovariate(1.0 / fight))):
            if last is None or rng.random() >= repeat:
                last = rng.random() < p
            out.append(last)
    return out[:n]


def _first_move(tuner, shots, name="Even", slot=0):
    """Down shots one at a time (their order kept) through the tuner; how many
    it took to the first move, or None."""
    row = _row(name, slot=slot, center=G)
    now = T0
    tuner.observe([row], G, pt.WATCH, now)
    for i, won in enumerate(shots, 1):
        if won:
            row.down_wins += 1
        else:
            row.down_losses += 1
        now += 1.0
        if tuner.observe([row], G, pt.WATCH, now):
            return i
    return None


def _old_rule_first_move(shots):
    """The rule until 2.10.39 on the same down shots: the score at 4.7, 150 shots
    since the last move, and 55 % of ALL of them.  (Checked against that build's
    own tuner on 60 streams when this was written.)"""
    score, wins = 0.0, 0
    for i, won in enumerate(shots, 1):
        wins += won
        score = max(0.0, score + (pt.CUSUM_WIN if won else pt.CUSUM_LOSS))
        if i >= pt.PT_MIN_BETWEEN and score >= pt.CUSUM_DOWN_H:
            if wins * 100 >= 55 * i:
                return i
            score = pt.CUSUM_DOWN_H
    return None


def test_a_burst_right_after_a_move_cannot_move_a_player(tuner):
    """The review's example (2026-12-07): 75 up shots at 50:50, 57 down shots
    with 27 wins, then one burst of 18 down wins.  The score is over its line at
    the 150th shot and 45 of the 75 down shots are wins (60 %): the old rule,
    55 % of all with no minimum, moved him."""
    s = Seat(tuner)
    s.look(uw=37, ul=38)
    s.look(dw=27, dl=30)
    moves = s.look(dw=18)                               # the burst
    e = s.entry
    assert e.since_move == 150 and (e.down_wins, e.down_losses) == (45, 30)
    assert e.down_wins * 100 >= 55 * (e.down_wins + e.down_losses)     # the old rule: move
    assert moves == [] and e.offset == 0                # now: 75 recent shots are not 200
    assert e.down == pt.CUSUM_DOWN_H                    # held at the line, not run up


def test_a_move_needs_200_recent_shots(tuner):
    s = Seat(tuner)
    s.look(dl=59)
    s.look(dw=139)                                      # 198 recent shots, 70 % of them wins
    assert s.entry.down == pt.CUSUM_DOWN_H and s.entry.since_move == 198
    assert s.look(dw=1) == []                           # 199, the score over its line: no
    assert s.entry.offset == 0 and s.entry.down == pt.CUSUM_DOWN_H
    moves = s.look(dw=1)                                # 200: yes
    assert s.entry.offset == -20 and (moves[0]["shots"], moves[0]["wins"]) == (200, 141)


@pytest.mark.parametrize("losses, wins, moved", [(103, 147, False),      # 58.8 %
                                                 (101, 149, False),      # 59.6 %
                                                 (100, 150, True)])      # 60 %
def test_a_move_needs_60_percent_of_the_recent_shots(tuner, losses, wins, moved):
    s = Seat(tuner)
    s.look(dl=losses)
    s.look(dw=wins - 1)
    assert s.entry.offset == 0 and s.entry.down == pt.CUSUM_DOWN_H    # over its line all along
    moves = s.look(dw=1)                                # the 250th recent shot
    assert (s.entry.offset == -20) is moved and bool(moves) is moved
    if moved:
        assert moves[0]["evidence"] == ("of the last 250 shots where -40 and the current "
                                        "answer disagreed, -40 hit 150")
    else:
        assert s.entry.since_move == 250 and s.entry.down == pt.CUSUM_DOWN_H
        # The page rounds the share down: 58 % and 59 %, never a "60 %" that is not one.
        assert f"-40 hit {wins} (5" in tuner.tooltip(s.row, G, pt.WATCH)


def test_old_shots_fade_so_a_regular_can_still_be_moved(tuner):
    """3,000 even shots, then a real 65:35 edge.  The recent shots follow the
    change; all the shots since the last move hardly do."""
    rng = random.Random(12)                             # a seed with no move in the even shots
    even, edge = _fights(0.50, 3000, rng), _fights(0.65, 900, rng)
    assert _first_move(tuner, even) is None
    e = tuner.entry("Even")
    assert e.since_move == 3000 and e.window_down_wins + e.window_down_losses == pytest.approx(400)
    assert _old_rule_first_move(even) is None           # the old rule left him alone too
    moved_at = _first_move(tuner, even + edge, name="Regular", slot=1)
    assert moved_at is not None and 3000 < moved_at <= 3900
    after = moved_at - 3000
    assert after == 398                                 # 398 shots after the change
    assert tuner.entry("Regular").offset == -20
    # The old rule on the same shots: no move in all 3,900.  At the shot that
    # moves him now -40 had won 50.6 % of everything: 55 % of ALL was far away
    # (about 1,500 more shots at 65:35).
    assert _old_rule_first_move(even + edge) is None
    wins, shots = sum(even) + sum(edge[:after]), 3000 + after
    assert 50 * shots < wins * 100 < 51 * shots


def test_a_fade_a_lock_and_an_unlock_start_the_recent_shots_again_like_a_move(tuner):
    full = dict(down=3.0, up=2.0, since_move=500, down_wins=150, down_losses=100, up_wins=120,
                up_losses=130, window_down_wins=150.0, window_down_losses=100.0,
                window_up_wins=120.0, window_up_losses=130.0)

    def left(e):
        return [getattr(e, k) for k in full]

    kit = tuner.players["Kit"] = pt.PlayerEntry("Kit", offset=-20, **full)
    tuner.lock("Kit", now=T0)
    assert left(kit) == [0] * len(full) and kit.offset == -20
    for k, v in full.items():
        setattr(kit, k, v)
    tuner.unlock("Kit")
    assert left(kit) == [0] * len(full) and kit.offset == -20
    # Half way back after two weeks away is a move too.
    away = tuner.players["Away"] = pt.PlayerEntry("Away", offset=-60, ping=45,
                                                  last_seen=T0 - 15 * 86400, **full)
    moves = tuner.observe([_row("Away", slot=1, ping=45, center=10)], G, pt.WATCH, T0)
    assert [m["why"] for m in moves] == ["fade_days"] and away.offset == -20
    assert left(away) == [0] * len(full)


def test_the_recent_shots_never_hold_more_than_400_and_keep_their_share():
    assert pt._faded(380, 20) == (380.0, 20.0)                      # 400: as it is
    wins, losses = pt._faded(1412, 1535)                           # 2,947 shots
    assert wins + losses == pytest.approx(400) and wins / losses == pytest.approx(1412 / 1535)
    assert (round(wins, 2), round(losses, 2)) == (191.65, 208.35)
    # One more shot on a full window takes 1/401 off everything in it.
    wins, losses = pt._faded(240.0 + 1, 160.0)
    assert wins == pytest.approx(241 * 400 / 401) and losses == pytest.approx(160 * 400 / 401)
    assert pt.window_allows(120.0, 80.0) and not pt.window_allows(119.0, 80.0)      # 60 %; 199
    assert not pt.window_allows(119.0, 81.0) and not pt.window_allows(0.0, 0.0)     # 59.5 %


def test_players_with_no_edge_are_left_alone(tuner):
    """40 made-up players, 5,000 down shots each, no edge at all: -40 wins half of
    them, in bursts.  Measured when written: 4 of the 40 are moved (seeds 13, 16,
    33 and 34); the old rule moved 15.  The bound is loose on purpose."""
    moved = old_moved = 0
    for seed in range(40):
        shots = _fights(0.50, 5000, random.Random(seed))
        moved += _first_move(tuner, shots, name="Even%d" % seed) is not None
        old_moved += _old_rule_first_move(shots) is not None
    assert moved <= 6
    assert old_moved >= 2 * moved and old_moved >= 12


# ------------------------------------------------------------ the limits
def test_down_goes_as_far_as_no_rewind_at_all():
    # ping 30: an Extra of -30 is no rewind at all.
    assert pt.can_go_down(-80, G, 30) and not pt.can_go_down(-100, G, 30)
    # ping 35: -100 leaves 5 ms of rewind, so one more step (the helper stops it at -35).
    assert pt.can_go_down(-100, G, 35) and not pt.can_go_down(-120, G, 35)
    assert lc.personal_extra(G - 120, G, 35) == -35


def test_up_is_at_most_40_over_the_server_extra_and_250_ms_in_all():
    assert pt.can_go_up(0, G, 60) and pt.can_go_up(20, G, 60)
    assert not pt.can_go_up(40, G, 60)                  # +60 would be past +40
    assert pt.can_go_up(0, G, 150)                      # 150 + 90 = 240
    assert not pt.can_go_up(20, G, 150)                 # 150 + 110 = 260
    assert not pt.can_go_up(0, G, 200)                  # 200 + 90 = 290: no increase at all
    assert pt.can_go_up(-40, G, 200) and pt.can_go_up(-20, G, 200)    # back up to the server value
    assert pt.at_top_limit(40, G, 60) and pt.at_top_limit(20, G, 150)
    assert not pt.at_top_limit(0, G, 200) and not pt.at_top_limit(20, G, 60)


def test_a_score_held_at_a_limit_does_not_run_up(tuner):
    tuner.players["ez"] = pt.PlayerEntry("ez", offset=-100, ping=30)
    s = Seat(tuner, ping=30)
    assert s.row.center_ms == -30                       # no rewind at all
    s.look(dw=200)
    assert s.entry.offset == -100 and s.entry.down == pt.CUSUM_DOWN_H
    tuner.players["A-99"] = pt.PlayerEntry("A-99", offset=40, ping=60)
    a = Seat(tuner, name="A-99", slot=9)
    a.look(uw=200)
    assert a.entry.offset == 40 and a.entry.up == pt.CUSUM_UP_H
    assert a.row.center_ms == 110


def test_halfway_back_to_a_20_ms_step():
    assert [pt.halve(v) for v in (100, 80, 60, 40, 20, 0, -20, -40, -60, -100, -140)] == [
        40, 40, 20, 20, 0, 0, 0, -20, -20, -40, -60]


# ---------------------------------------------- watch, on, off and the centre
def test_watch_and_on_write_the_same_values_off_writes_none(tuner):
    s = Seat(tuner)
    s.look(dw=200)
    rows = [s.row, _row("Newbie", slot=5, ping=90)]
    want = {3: (lc.name_hash("ez"), 50), 5: (lc.name_hash("Newbie"), 70)}
    assert tuner.wants(rows, G, pt.WATCH) == want
    assert tuner.wants(rows, G, pt.ON) == want
    assert tuner.wants(rows, G, pt.OFF) == {}
    assert tuner.wants(rows, 80, pt.WATCH)[3] == (lc.name_hash("ez"), 60)   # follows the setting
    # Who is not on now gets nothing (the slot is cleared by sync_player_tune).
    gone = _row("Gone", slot=7)
    gone.entity = 0
    assert 7 not in tuner.wants([gone], G, pt.WATCH)


def test_on_says_so_and_a_value_waiting_to_be_taken_on_is_not_learned_from(tuner):
    s = Seat(tuner, mode=pt.ON)
    moves = s.look(dw=200, follow=False)                # the helper keeps the old one for now
    assert moves[0]["message"].startswith("Auto-tune (on): ez Extra +70 -> +50 - ")
    s.look(dw=30, follow=False)                         # tested at +70, WolfRAT expects +50
    assert s.entry.since_move == 0 and s.entry.down == 0.0
    s.follow()                                          # taken on (the player died)
    s.look(dw=5)                                        # the centre moved since the last look
    assert s.entry.since_move == 0
    s.look(dw=2)
    assert s.entry.since_move == 2 and s.entry.down == pytest.approx(0.524)


def test_the_centre_check_takes_the_counts_but_learns_nothing_from_them(tuner):
    s = Seat(tuner)
    s.row.center_ms = 50                                # the helper tests another value
    s.look(dw=10, follow=False)
    assert s.entry.since_move == 0
    s.row.center_ms = 70                                # right again, from this look on
    s.look(dw=3, follow=False)
    assert s.entry.since_move == 0                      # the centre changed between the looks
    s.look(dw=2, follow=False)
    assert s.entry.since_move == 2                      # only the shots after it
    # The centre WolfRAT expects is the helper's PersonalExtra at the player's ping.
    tuner.players["Far"] = pt.PlayerEntry("Far", offset=40)
    far = Seat(tuner, name="Far", slot=8, ping=160)
    assert far.row.center_ms == 90                      # +110 is cut to 250 - 160
    far.look(uw=3)
    assert far.entry.since_move == 3
    # There the value follows the ping: a few ms between two looks is the same place.
    far.row.ping = 163
    far.follow()
    assert far.row.center_ms == 87
    far.look(uw=2)
    assert far.entry.since_move == 5


def test_off_learns_nothing_and_its_shots_are_not_learned_later(tuner):
    s = Seat(tuner, mode=pt.OFF)
    assert tuner.entry("ez") is None
    s.look(dw=200)
    assert tuner.entry("ez") is None and tuner.wants([s.row], G, pt.OFF) == {}
    s.mode = pt.WATCH                                   # switched to Watch while they play
    s.look(dw=1)
    assert s.entry.since_move == 1 and s.entry.offset == 0


def test_a_count_that_drops_or_a_new_player_in_the_slot_starts_again(tuner):
    s = Seat(tuner)
    s.look(dw=5, dl=1)
    assert s.entry.since_move == 6
    r = s.row                                           # Reset: the helper counts from 0
    r.steps = r.center_hits = r.down_wins = r.down_losses = 0
    r.down_wins = 2
    s.look()
    assert s.entry.since_move == 6                      # the 2 are not fed
    s.look(dw=1)
    assert s.entry.since_move == 7
    # Another player takes slot 3 between two looks: their counts are a start only.
    r.name, r.down_wins, r.up_wins = "Bob", 40, 40
    s.look()
    assert tuner.entry("Bob").since_move == 0
    s.look(dw=1)
    assert tuner.entry("Bob").since_move == 1 and tuner.entry("ez").since_move == 7
    # ez is back, in another slot: a new visit, the counts there are a start.
    ez = _row("ez", slot=11, center=70, down_wins=500)
    tuner.observe([r, ez], G, pt.WATCH, s.now + 1)
    ez.down_wins += 1
    tuner.observe([r, ez], G, pt.WATCH, s.now + 2)
    assert tuner.entry("ez").since_move == 8
    # Missing from one read (a respawn) and back in the same slot: the same visit.
    tuner.observe([r], G, pt.WATCH, s.now + 7)
    ez.down_wins += 2
    tuner.observe([r, ez], G, pt.WATCH, s.now + 12)
    assert tuner.entry("ez").since_move == 10
    # Gone for over a minute: a new visit, the counts are a start again.
    tuner.observe([r], G, pt.WATCH, s.now + 80)
    ez.down_wins += 4
    tuner.observe([r, ez], G, pt.WATCH, s.now + 90)
    assert tuner.entry("ez").since_move == 10


# ------------------------------------------------------------ fades
def test_back_after_14_days_away_keeps_half(tuner):
    tuner.players["ez"] = pt.PlayerEntry("ez", offset=-60, ping=45, last_seen=T0 - 15 * 86400)
    tuner.players["ok"] = pt.PlayerEntry("ok", offset=-60, ping=45, last_seen=T0 - 13 * 86400)
    rows = [_row("ez", slot=1, ping=45, center=10), _row("ok", slot=2, ping=45, center=10)]
    moves = tuner.observe(rows, G, pt.WATCH, T0)
    assert [m["message"] for m in moves] == [
        "Auto-tune (watch): ez Extra +10 -> +50 - back after 15 days away: half way back to "
        "the server value"]
    assert tuner.entry("ez").offset == -20 and tuner.entry("ok").offset == -60
    assert tuner.entry("ez").last_seen == T0 and moves[0]["why"] == "fade_days"
    # Only on arrival: playing on does not fade again.
    tuner.observe(rows, G, pt.WATCH, T0 + 5)
    assert tuner.entry("ez").offset == -20


def test_a_ping_50_ms_from_the_learned_one_keeps_half(tuner):
    tuner.players["ez"] = pt.PlayerEntry("ez", offset=40, ping=60, last_seen=T0 - 3600)
    tuner.players["ok"] = pt.PlayerEntry("ok", offset=40, ping=60, last_seen=T0 - 3600)
    ez = _row("ez", slot=1, ping=120, center=110)
    ok = _row("ok", slot=2, ping=110, center=110)
    tuner.observe([ez, ok], G, pt.WATCH, T0)
    assert tuner.observe([ez, ok], G, pt.WATCH, T0 + 29) == []       # not settled yet
    moves = tuner.observe([ez, ok], G, pt.WATCH, T0 + 30)
    assert [m["message"] for m in moves] == [
        "Auto-tune (watch): ez Extra +110 -> +90 - ping now 120, learned at 60: half way "
        "back to the server value"]
    assert tuner.entry("ez").offset == 20 and tuner.entry("ez").ping == 120
    assert tuner.entry("ok").offset == 40                 # 50 ms away: kept
    ez.ping = 300
    assert tuner.observe([ez, ok], G, pt.WATCH, T0 + 60) == []        # once a visit


def test_off_does_not_fade_or_count_as_away(tuner):
    tuner.players["ez"] = pt.PlayerEntry("ez", offset=-60, ping=45, last_seen=T0 - 30 * 86400)
    row = _row("ez", ping=200, center=G)
    assert tuner.observe([row], G, pt.OFF, T0) == []
    assert tuner.observe([row], G, pt.OFF, T0 + 60) == []
    assert tuner.entry("ez").offset == -60 and tuner.entry("ez").last_seen == T0 + 60


# ------------------------------------------------------- lock and forget
def test_lock_learn_and_forget(tuner):
    s = Seat(tuner)
    s.look(dw=200)
    assert s.entry.offset == -20
    assert tuner.lock("ez", now=T0) == ("Auto-tune: ez uses the server value now, set by the "
                                        "admin (learned -20 ms is kept)")
    s.follow()
    assert s.row.want_hash == 0 and s.row.center_ms == G       # the server value
    assert tuner.own_text(s.row, G, pt.WATCH) == "locked"
    s.look(dw=300)
    assert s.entry.since_move == 0 and s.entry.offset == -20   # nothing learned
    assert s.entry.window_down_wins == 0.0 and s.entry.down == 0.0
    assert tuner.unlock("ez") == "Auto-tune: ez learns again, from -20 ms, set by the admin"
    assert tuner.wants([s.row], G, pt.WATCH) == {3: (lc.name_hash("ez"), 50)}
    assert tuner.forget("ez") == ("Auto-tune: forgot ez's learned Extra (-20 ms), set by "
                                  "the admin")
    assert tuner.entry("ez") is None
    assert tuner.wants([s.row], G, pt.WATCH) == {3: (lc.name_hash("ez"), 70)}
    assert tuner.forget("ez") == "Auto-tune: nothing learned for ez"
    # A player not seen yet can be locked too.
    tuner.lock("Later", now=T0)
    assert tuner.entry("Later").locked and tuner.locked_names() == ["Later"]


def test_the_top_limit_list_needs_30_minutes_on_the_server_there(tuner):
    tuner.players["A-99"] = pt.PlayerEntry("A-99", offset=40, ping=60)
    row = _row("A-99", slot=9, ping=60, center=110)
    tuner.observe([row], G, pt.WATCH, T0)
    for i in range(1, 29 * 12 + 1):                     # 29 minutes, a look every 5 s
        tuner.observe([row], G, pt.WATCH, T0 + 5 * i)
    assert tuner.top_limit_names() == []
    tuner.observe([], G, pt.WATCH, T0 + 3000)           # gone for a while
    tuner.observe([row], G, pt.WATCH, T0 + 7000)        # back: the gap does not count
    for i in range(1, 12 + 1):
        tuner.observe([row], G, pt.WATCH, T0 + 7000 + 5 * i)
    assert tuner.entry("A-99").top_seconds == pytest.approx(30 * 60)
    assert tuner.top_limit_names() == ["A-99"]
    assert "At the top limit for 30+ min: A-99 +110." in tuner.status_lines(G, pt.WATCH)
    # One gap between two looks of a visit counts at most 30 s...
    tuner.observe([row], G, pt.WATCH, T0 + 7060 + 50)
    assert tuner.entry("A-99").top_seconds == pytest.approx(30 * 60 + 30)
    # ...and over a minute away is a new visit: nothing.
    tuner.observe([row], G, pt.WATCH, T0 + 99999)
    assert tuner.entry("A-99").top_seconds == pytest.approx(30 * 60 + 30)


# ------------------------------------------------------------ the page's words
def test_own_extra_words(tuner):
    tuner.players["ez"] = pt.PlayerEntry("ez", offset=-20)
    tuner.players["Lock"] = pt.PlayerEntry("Lock", offset=40, locked=True)
    ez = _row("ez", ping=60, center=50)
    assert tuner.own_text(ez, G, pt.WATCH) == "+50 (watch)"
    assert tuner.own_text(ez, G, pt.OFF) == "server"
    assert tuner.own_text(ez, G, pt.ON) == "+50 (waiting)"     # not taken on yet
    ez.want_hash, ez.want_extra_ms, ez.want_seq = lc.name_hash("ez"), 50, 4
    ez.use_extra_ms, ez.use_seq, ez.use_on = 50, 4, 1
    assert tuner.own_text(ez, G, pt.ON) == "+50"
    ez.want_extra_ms, ez.want_seq = 30, 5                       # a newer value written
    assert tuner.own_text(ez, G, pt.ON) == "+50 (waiting)"
    assert tuner.own_text(_row("Lock"), G, pt.ON) == "locked"
    assert tuner.own_text(_row("New"), G, pt.WATCH) == "server"
    tuner.players["Far"] = pt.PlayerEntry("Far", offset=20)
    assert tuner.own_text(_row("Far", ping=200), G, pt.WATCH) == "server"   # cut to the server value
    tip = tuner.tooltip(ez, G, pt.ON)
    assert "ez: learned +50 (-20 on the server's +70)." in tip
    assert "Scores: lower 0.0 of 4.7, higher 0.0 of 6.0" in tip
    # The recent shots the safety rule looks at, and what a move needs.
    assert ("Of the last 0 shots where -40 and the current answer disagreed, -40 hit 0; of "
            "the last 0 for +40, +40 hit 0.") in tip.split("\n")
    assert "A move needs 200 or more such shots with 60 % or more." in tip.split("\n")
    e = tuner.entry(ez.name)
    e.window_down_wins, e.window_down_losses = 262.4, 137.6        # faded: not whole numbers
    e.window_up_wins, e.window_up_losses = 118.0, 122.0
    assert ("Of the last 400 shots where -40 and the current answer disagreed, -40 hit 262 "
            "(65 %); of the last 240 for +40, +40 hit 118 (49 %).") in tuner.tooltip(
                ez, G, pt.ON).split("\n")


def test_status_lines(tuner):
    assert tuner.status_lines(G, pt.OFF) == [
        "Auto-tune per player: off - every player uses the Extra above."]
    assert tuner.status_lines(G, pt.WATCH) == [
        "Auto-tune per player (watch): every player is on the server value so far."]
    tuner.players["ez"] = pt.PlayerEntry("ez", offset=-20)
    tuner.players["A-99"] = pt.PlayerEntry("A-99", offset=40)
    tuner.players["Lock"] = pt.PlayerEntry("Lock", offset=20, locked=True)
    assert tuner.status_lines(G, pt.WATCH) == [
        "Auto-tune per player (watch): 2 players differ from the server value: A-99 +110, ez +50.",
        "Locked to the server value: Lock."]
    assert tuner.status_lines(G, pt.ON, on_now=["ez"])[0] == (
        "Auto-tune per player (on): 2 players differ from the server value: ez +50, A-99 +110.")
    assert tuner.status_lines(G, pt.WATCH, most=1)[0].endswith("A-99 +110 and 1 more.")
    assert "needs lag compensation helper version 6" in tuner.status_lines(
        G, pt.WATCH, has_v6=False)[0]
    del tuner.players["A-99"]
    assert tuner.status_lines(G, pt.ON)[0] == (
        "Auto-tune per player (on): 1 player differs from the server value: ez +50.")


# ------------------------------------------------------------ the file
def test_what_was_learned_is_saved_and_read_back(tmp_path):
    path = tmp_path / pt.FILE_NAME
    t = pt.PlayerTuner(path)
    s = Seat(t)
    s.look(dw=200)
    s.look()                                            # the centre moves: not learned from
    s.look(dw=3, uw=1)
    t.lock("Locky", now=T0)
    t.entry("Locky").top_seconds = 75.5
    assert t.save(now=T0 + 10)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 3 and sorted(data["players"]) == ["Locky", "ez"]
    again = pt.PlayerTuner(path)
    assert {n: e.to_json() for n, e in again.players.items()} == \
        {n: e.to_json() for n, e in t.players.items()}
    ez = again.entry("ez")
    assert (ez.offset, ez.since_move, ez.down_wins, ez.ping) == (-20, 4, 3, 60)
    assert (ez.window_down_wins, ez.window_down_losses, ez.window_up_wins,
            ez.window_up_losses) == (3.0, 0.0, 1.0, 0.0)
    assert ez.down == pytest.approx(0.786) and ez.moves[0]["to"] == 50
    assert again.entry("Locky").locked and not again.problem


def test_burst_spike_after_losing_session_never_triggers_false_move_and_v1_cleans_up(tmp_path):
    """Regression (2026-12-05): OscarMike (228/475 = 48.0%) and AngelExalted
    (457/919 = 49.7%) moved down from +70 to +50 because a late burst pushed
    the 0-floored CUSUM over 4.7 even though -40 lost overall."""
    path = tmp_path / pt.FILE_NAME
    t = pt.PlayerTuner(path)
    s = Seat(t, name="OscarMike247", ping=135)
    for _ in range(210):
        s.look(dw=1, dl=1)
    s.look(dl=37)
    moves = s.look(dw=18)                               # 228 / 475 = 48.0 %, and of the last
    assert moves == [] and s.entry.offset == 0          # 400 (the recent shots) under 50 % too
    assert s.entry.down == pt.CUSUM_DOWN_H              # held: it takes 60 % of the recent ones
    e = s.entry
    assert e.window_down_wins + e.window_down_losses == pytest.approx(400)
    assert e.window_down_wins * 100 < 50 * 400

    v1_data = {
        "version": 1,
        "players": {
            "OscarMike247": {
                "offset": -20, "since_move": 100, "down_wins": 10, "down_losses": 10,
                "up_wins": 5, "up_losses": 5, "down": 0.5, "up": 0.1,
                "first_seen": T0, "last_seen": T0, "top_seconds": 0.0,
                "ping": 141, "locked": False,
                "moves": [{"time": T0, "why": "down", "from": 70, "to": 50,
                           "shots": 475, "wins": 228}],
            },
            "RealMover": {
                "offset": -20, "since_move": 0, "down_wins": 0, "down_losses": 0,
                "up_wins": 0, "up_losses": 0, "down": 0.0, "up": 0.0,
                "first_seen": T0, "last_seen": T0, "top_seconds": 0.0,
                "ping": 120, "locked": False,
                "moves": [{"time": T0, "why": "down", "from": 70, "to": 50,
                           "shots": 200, "wins": 140}],
            },
        },
    }
    path.write_text(json.dumps(v1_data), encoding="utf-8")
    reloaded = pt.PlayerTuner(path)
    assert reloaded.entry("OscarMike247").offset == 0
    assert reloaded.entry("RealMover").offset == -20


def test_it_saves_when_something_changed_at_most_once_a_minute(tmp_path):
    path = tmp_path / pt.FILE_NAME
    t = pt.PlayerTuner(path)
    assert not t.save_if_due(T0) and not path.exists()          # nothing to save
    t.lock("ez", now=T0)
    assert t.save_if_due(T0) and path.exists()
    t.unlock("ez")
    assert not t.save_if_due(T0 + 59)
    assert t.save_if_due(T0 + 60)
    assert not t.save_if_due(T0 + 200)                          # saved, nothing new


def test_passers_by_on_the_server_value_are_dropped_after_60_days(tmp_path):
    t = pt.PlayerTuner(tmp_path / pt.FILE_NAME)
    old = T0 - 61 * 86400
    t.players.update({"Passer": pt.PlayerEntry("Passer", last_seen=old),
                      "Recent": pt.PlayerEntry("Recent", last_seen=T0 - 59 * 86400),
                      "Learned": pt.PlayerEntry("Learned", offset=-20, last_seen=old),
                      "Locked": pt.PlayerEntry("Locked", locked=True, last_seen=old)})
    assert t.save(now=T0)
    assert sorted(pt.PlayerTuner(tmp_path / pt.FILE_NAME).players) == ["Learned", "Locked", "Recent"]


def test_a_broken_file_is_kept_as_bad_and_it_starts_empty(tmp_path):
    path = tmp_path / pt.FILE_NAME
    path.write_text("{not json", encoding="utf-8")
    logs = []
    t = pt.PlayerTuner(path, log=logs.append)
    assert t.players == {} and not path.exists() and _damaged(tmp_path).read_text(encoding="utf-8") == "{not json"
    assert "could not be read" in t.problem and "kept as wolfrat_player_tune.json.damaged-" in t.problem
    assert len(logs) == 1 and logs[0].startswith("Auto-tune per player: ")
    # One bad entry: only that one is left out (review-1215 verify C15), the
    # file as it was is kept as a copy, the other players stay.
    for bad_entry in ({"offset": "lots"}, {"offset": 30}, {"locked": "yes"}):
        for old in tmp_path.glob(pt.FILE_NAME + ".damaged-*"):
            old.unlink()
        broken = {"version": 3, "players": {"ez": bad_entry, "Good": {"offset": 20}}}
        path.write_text(json.dumps(broken), encoding="utf-8")
        t = pt.PlayerTuner(path)
        assert sorted(t.players) == ["Good"] and "left out" in t.problem and path.exists()
        assert json.loads(_damaged(tmp_path).read_text(encoding="utf-8")) == broken
    path.unlink()
    for broken in ({"version": 1, "players": ["ez"]},
                   ["not", "a", "table"]):
        path.write_text(json.dumps(broken), encoding="utf-8")
        before = _damaged_names(tmp_path)
        t = pt.PlayerTuner(path)
        assert t.players == {} and t.problem and not path.exists()
        assert json.loads(_damaged(tmp_path, before).read_text(encoding="utf-8")) == broken   # each kept, none written over
        assert before < _damaged_names(tmp_path)                                               # the older ones still there
    # A file that cannot be read is not what the .v2 copy is for.
    assert not (tmp_path / (pt.FILE_NAME + ".v2")).exists()
    # It works on from empty and writes a good file again, once the owner has
    # been shown the message about the damaged file (safe_store, review-1215).
    t.lock("ez", now=T0)
    assert t.save(now=T0) and not path.exists()
    from wolfrat import safe_store
    safe_store.mark_shown()
    assert pt.PlayerTuner(path).entry("ez").locked


def test_a_damaged_file_uses_the_last_good_copy_as_the_message_says(tmp_path):
    """review-1215 verify N-S9: safe_store read the .bak, the tuner used to
    drop it, and after two saves the .bak was the empty table too."""
    path = tmp_path / pt.FILE_NAME
    t = pt.PlayerTuner(path)
    t.lock("Locky", now=T0)
    assert t.save(now=T0)
    t.lock("Other", now=T0)
    assert t.save(now=T0)                                # the .bak holds Locky
    path.write_text("{cut sho", encoding="utf-8")
    again = pt.PlayerTuner(path)
    assert "last good copy" in again.problem
    assert again.entry("Locky").locked


def test_history_summary(tuner):
    s = Seat(tuner)
    s.look(dw=200)
    tuner.lock("Locky", now=T0)
    summary = tuner.summary(pt.WATCH, G, since=T0)
    assert summary["mode"] == "watch" and summary["differ"] == {"ez": 50}
    assert summary["locked"] == ["Locky"] and summary["top_limit"] == []
    assert [(m["name"], m["from"], m["to"], m["shots"], m["wins"]) for m in summary["moves"]] == [
        ("ez", 70, 50, 200, 200)]
    assert tuner.summary(pt.WATCH, G, since=s.now + 1)["moves"] == []


# ------------------------------------------------- one player, one entry
# A player is one entry whatever colour tags the name carries.  The helper
# still knows a player by the hash of the name as the game holds it.
PINK, ODD, PLAIN = "<c33CCFF>Vex</>", "<cfa00> Vex", "Vex"         # three spellings of one name


def test_the_key_is_the_name_without_its_colour_tags():
    assert [pt.player_key(n) for n in (PINK, ODD, PLAIN, "  Vex ")] == ["Vex"] * 4
    assert pt.player_key("<cFF0000>[XY]</>  <c00FF00>Vex") == "[XY] Vex"
    assert pt.player_key("Two   Words") == "Two Words"
    # Nothing but tags: the name as it is.  More than 10 characters in <...>: not a tag.
    assert pt.player_key("</>") == "</>" and pt.player_key("<c33CCFF><b>") == "<c33CCFF><b>"
    assert pt.player_key("<12345678901>x") == "<12345678901>x"


def test_three_spellings_of_one_name_are_one_player(tuner):
    a = Seat(tuner, name=PINK, slot=3)
    a.look(dw=120)
    b = Seat(tuner, name=ODD, slot=7, now=a.now)        # on at the same time, in another slot
    b.look(dw=79)
    assert list(tuner.players) == ["Vex"]
    e = tuner.entry("Vex")
    assert tuner.entry(PINK) is e and tuner.entry(ODD) is e and a.entry is e and b.entry is e
    assert e.name == "Vex" and (e.since_move, e.window_down_wins) == (199, 199.0)
    # The helper is given each slot's value under the hash of ITS name as the game holds it.
    assert tuner.wants([a.row, b.row], G, pt.WATCH) == {3: (lc.name_hash(PINK), 70),
                                                        7: (lc.name_hash(ODD), 70)}
    assert len({lc.name_hash(n) for n in (PINK, ODD, PLAIN)}) == 3
    # A later visit under the plain name carries on where the others stopped.
    c = Seat(tuner, name=PLAIN, slot=3, now=b.now + 3600)
    moves = c.look(dw=1)                                # the 200th recent shot
    assert [m["message"] for m in moves] == [
        "Auto-tune (watch): Vex Extra +70 -> +50 - of the last 200 shots where -40 and the "
        "current answer disagreed, -40 hit 200"]
    assert tuner.wants([c.row, b.row], G, pt.WATCH) == {3: (lc.name_hash(PLAIN), 50),
                                                        7: (lc.name_hash(ODD), 50)}
    assert tuner.status_lines(G, pt.WATCH, on_now=[ODD]) == [
        "Auto-tune per player (watch): 1 player differs from the server value: Vex +50."]
    # The page and the admin's menu work with any of the three.
    assert tuner.own_text(b.row, G, pt.WATCH) == "+50 (watch)"
    assert tuner.tooltip(b.row, G, pt.WATCH).startswith(
        "Vex: learned +50 (-20 on the server's +70).")
    assert tuner.lock(ODD, now=T0) == ("Auto-tune: Vex uses the server value now, set by the "
                                       "admin (learned -20 ms is kept)")
    assert tuner.entry(PINK).locked and tuner.own_text(c.row, G, pt.WATCH) == "locked"
    assert tuner.wants([c.row, b.row], G, pt.WATCH) == {} and tuner.locked_names() == ["Vex"]
    assert tuner.unlock(PINK) == "Auto-tune: Vex learns again, from -20 ms, set by the admin"
    assert tuner.unlock(PLAIN) == "Auto-tune: Vex is learning already"
    assert tuner.forget(PINK) == ("Auto-tune: forgot Vex's learned Extra (-20 ms), set by "
                                  "the admin")
    assert tuner.players == {} and tuner.forget(ODD) == "Auto-tune: nothing learned for Vex"
    assert tuner.tooltip(b.row, G, pt.WATCH).startswith("Vex: nothing learned yet")


def test_a_new_colour_in_a_slot_is_a_new_occupant_for_the_counts_and_the_same_player(tuner):
    s = Seat(tuner, name=PINK)
    s.look(dw=5)
    r = s.row
    r.name, r.down_wins = ODD, 40                       # the helper starts counting again for
    s.look()                                            # a new name: what it shows is a start
    assert list(tuner.players) == ["Vex"] and tuner.entry("Vex").since_move == 5
    s.look(dw=2)
    assert tuner.entry("Vex").since_move == 7


def test_taken_on_goes_by_the_hash_of_the_name_as_the_game_holds_it(tuner):
    tuner.players["Vex"] = pt.PlayerEntry("Vex", offset=-20)
    row = _row(PINK, ping=60, center=50)
    row.want_hash, row.want_extra_ms, row.want_seq = lc.name_hash(PINK), 50, 4
    row.use_extra_ms, row.use_seq, row.use_on = 50, 4, 1
    assert tuner.taken_on(row, G) and tuner.own_text(row, G, pt.ON) == "+50"
    row.want_hash = lc.name_hash("Vex")                 # the key's hash is not the helper's
    assert not tuner.taken_on(row, G) and tuner.own_text(row, G, pt.ON) == "+50 (waiting)"


def test_a_name_of_nothing_but_tags_is_kept_as_it_is(tuner):
    s = Seat(tuner, name="<c33CCFF></>", slot=9)
    s.look(dw=1)
    assert list(tuner.players) == ["<c33CCFF></>"] and s.entry.name == "<c33CCFF></>"
    assert tuner.wants([s.row], G, pt.WATCH) == {9: (lc.name_hash("<c33CCFF></>"), 70)}
    assert tuner.lock("<c33CCFF></>", now=T0).startswith("Auto-tune: <c33CCFF></> uses the server")


# ------------------------------------------------- the file, version 2 -> 3
# Once, for a file from 2.10.39 or older: a copy of it is kept as <file>.v2,
# the spellings of one name become one entry, the recent shots start from the
# totals since the last move, and a value learned on less than the safety rule
# asks for now goes back to the server value.
V2_KEYS = {"offset", "since_move", "down_wins", "down_losses", "up_wins", "up_losses", "down",
           "up", "first_seen", "last_seen", "top_seconds", "ping", "locked", "moves"}
WINDOW_KEYS = {"window_down_wins", "window_down_losses", "window_up_wins", "window_up_losses"}


def _old_entry(**kw):
    e = {"offset": 0, "since_move": 0, "down_wins": 0, "down_losses": 0, "up_wins": 0,
         "up_losses": 0, "down": 0.0, "up": 0.0, "first_seen": T0 - 9 * 86400,
         "last_seen": T0 - 3600, "top_seconds": 0.0, "ping": 60, "locked": False, "moves": []}
    assert set(kw) <= set(e)
    e.update(kw)
    return e


def _old_move(why, offset_from, offset_to, shots=0, wins=0, g=G):
    """A move as 2.10.39 recorded it (shots / wins: all of them since the move before)."""
    return {"time": T0 - 86400, "name": "-", "mode": "watch", "why": why, "from": g + offset_from,
            "to": g + offset_to, "offset_from": offset_from, "offset_to": offset_to,
            "server_extra": g, "ping": 60, "shots": shots, "wins": wins,
            "score": 4.716 if why in ("down", "up") else None, "evidence": "as it was"}


def _old_file(path, players, version=2):
    text = json.dumps({"version": version, "saved": "2026-12-07 18:00:00", "players": players},
                      indent=1)
    path.write_bytes(text.encode("utf-8"))
    return path.read_bytes()


OLD_PLAYERS = {
    # One player under three spellings.  The one seen last is the base.
    PINK: _old_entry(offset=-20, ping=80, last_seen=T0 - 100, first_seen=T0 - 5 * 86400,
                     down=1.5, up=0.25, since_move=30, down_wins=10, down_losses=8, up_wins=7,
                     up_losses=5, moves=[_old_move("down", 0, -20, 230, 150)]),
    ODD: _old_entry(locked=True, last_seen=T0 - 5000, first_seen=T0 - 20 * 86400,
                    since_move=12, down_wins=4, down_losses=3, up_wins=2, up_losses=3),
    PLAIN: _old_entry(offset=-40, ping=45, last_seen=T0 - 90000, first_seen=0.0, down=3.0,
                      since_move=100, down_wins=30, down_losses=20, up_wins=25, up_losses=25,
                      moves=[_old_move("down", -20, -40, 60, 40)]),
    # Learned from one burst: 53 of 75.
    "Burst": _old_entry(offset=-20, down=2.0, up=1.0, since_move=300, down_wins=80,
                        down_losses=70, up_wins=75, up_losses=75, top_seconds=12.0,
                        moves=[_old_move("down", 0, -20, 75, 53)]),
    # Enough shots, but 56 % of them.
    "Share": _old_entry(offset=20, ping=90, since_move=40, up_wins=20, up_losses=20,
                        moves=[_old_move("up", 0, 20, 280, 157)]),
    # 150 of 230 = 65 %: stays.
    "Steady": _old_entry(offset=-20, down=0.5, since_move=90, down_wins=30, down_losses=20,
                         up_wins=15, up_losses=25, moves=[_old_move("down", 0, -20, 230, 150)]),
    # The last move down or up counts, whatever faded after it.
    "FadedAfter": _old_entry(offset=-20, moves=[_old_move("down", 0, -20, 75, 53),
                                                _old_move("down", -20, -40, 90, 60),
                                                _old_move("fade_ping", -40, -20)]),
    # No move down or up on record: left alone.
    "OnlyFaded": _old_entry(offset=-20, moves=[_old_move("fade_days", -40, -20)]),
    "ByHand": _old_entry(offset=40),
    # Locked: keeps what was learned, however it was learned.
    "Locked": _old_entry(offset=20, locked=True, moves=[_old_move("up", 0, 20, 40, 30)]),
    # A regular on the server value: thousands of shots since the last move.
    "Regular": _old_entry(since_move=3347, down_wins=1412, down_losses=1535, up_wins=380,
                          up_losses=20, down=4.7),
}


def test_a_version_2_file_is_brought_to_version_3_once(tmp_path):
    path, copy = tmp_path / pt.FILE_NAME, tmp_path / (pt.FILE_NAME + ".v2")
    before = _old_file(path, OLD_PLAYERS)
    logs = []
    t = pt.PlayerTuner(path, log=logs.append)
    assert not t.problem and t.dirty
    # a. The file as it was, byte for byte, beside it - and nothing written yet.
    assert copy.read_bytes() == before and path.read_bytes() == before
    # b. One entry per player.
    assert sorted(t.players) == ["Burst", "ByHand", "FadedAfter", "Locked", "OnlyFaded",
                                 "Regular", "Share", "Steady", "Vex"]
    vex = t.entry(ODD)
    assert vex is t.entry("Vex") and vex.name == "Vex"
    assert (vex.offset, vex.ping, vex.down, vex.up) == (-20, 80, 1.5, 0.25)      # seen last
    assert vex.moves == OLD_PLAYERS[PINK]["moves"] and vex.last_seen == T0 - 100
    assert vex.locked                                                   # one of them was
    assert vex.first_seen == T0 - 20 * 86400                            # the earliest known
    assert (vex.since_move, vex.down_wins, vex.down_losses, vex.up_wins, vex.up_losses) == (
        142, 44, 31, 34, 33)                                            # added up
    # c. The recent shots start from the totals since the last move, 400 at most.
    assert (vex.window_down_wins, vex.window_down_losses, vex.window_up_wins,
            vex.window_up_losses) == (44.0, 31.0, 34.0, 33.0)
    regular = t.entry("Regular")
    assert regular.window_down_wins == pytest.approx(191.65, abs=0.005)     # 1412 x 400 / 2947
    assert regular.window_down_losses == pytest.approx(208.35, abs=0.005)
    assert (regular.window_up_wins, regular.window_up_losses) == (380.0, 20.0)   # 400: as it is
    assert (regular.down_wins, regular.down_losses, regular.since_move) == (1412, 1535, 3347)
    # d. Learned under the old rule on too little: back to the server value, said and recorded.
    assert logs == [
        "Auto-tune per player: Burst back to the server value (was +50): it was learned from "
        "53 of 75 shots under the old rule",
        "Auto-tune per player: Share back to the server value (was +90): it was learned from "
        "157 of 280 shots under the old rule",
        "Auto-tune per player: FadedAfter back to the server value (was +50): it was learned "
        "from 60 of 90 shots under the old rule"]
    burst = t.entry("Burst")
    assert (burst.offset, burst.down, burst.up, burst.since_move, burst.top_seconds) == (
        0, 0.0, 0.0, 0, 0.0)
    assert (burst.down_wins, burst.down_losses, burst.up_wins, burst.up_losses) == (0, 0, 0, 0)
    assert burst.window_down_wins == burst.window_down_losses == burst.window_up_wins == 0.0
    assert burst.moves[0] == OLD_PLAYERS["Burst"]["moves"][0] and len(burst.moves) == 2
    record = dict(burst.moves[1])
    assert abs(record.pop("time") - time.time()) < 60       # when this file was loaded
    assert record == {
        "name": "Burst", "mode": None, "why": "cleanup_v3", "from": 50, "to": 70,
        "offset_from": -20, "offset_to": 0, "server_extra": 70, "ping": 60, "shots": 75,
        "wins": 53, "score": None,
        "evidence": "learned from 53 of 75 shots under the old rule: back to the server value"}
    assert t.entry("Share").offset == 0 and t.entry("Share").moves[-1]["why"] == "cleanup_v3"
    assert t.entry("FadedAfter").offset == 0 and len(t.entry("FadedAfter").moves) == 4
    # Left as they were: enough behind it, no move down or up on record, or locked.
    assert [(n, t.entry(n).offset, len(t.entry(n).moves)) for n in (
        "Steady", "OnlyFaded", "ByHand", "Locked", "Vex")] == [
        ("Steady", -20, 1), ("OnlyFaded", -20, 1), ("ByHand", 40, 0), ("Locked", 20, 1),
        ("Vex", -20, 1)]
    steady = t.entry("Steady")
    assert (steady.down, steady.since_move, steady.window_down_wins, steady.window_up_losses) == (
        0.5, 90, 30.0, 25.0)
    assert t.differing() == [("ByHand", 40), ("OnlyFaded", -20), ("Steady", -20)]
    # e. Saved as version 3: every key 2.10.39 reads is still there, with the four new ones.
    assert t.save(now=T0)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["version"] == 3 and sorted(saved["players"]) == sorted(t.players)
    assert all(set(e) == V2_KEYS | WINDOW_KEYS for e in saved["players"].values())
    assert saved["players"]["Regular"]["window_down_wins"] == 191.653
    assert saved["players"]["Regular"]["window_down_losses"] == 208.347
    assert copy.read_bytes() == before
    # Loading the version 3 file does none of it again: nothing changes, nothing is said.
    as_saved, more_logs = path.read_bytes(), []
    again = pt.PlayerTuner(path, log=more_logs.append)
    assert more_logs == [] and not again.dirty and not again.problem
    assert {n: e.to_json() for n, e in again.players.items()} == saved["players"]
    assert path.read_bytes() == as_saved and copy.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [pt.FILE_NAME, pt.FILE_NAME + ".bak",
                                                          pt.FILE_NAME + ".v2"]


def test_a_version_3_file_is_never_cleaned_up_or_merged_again(tmp_path):
    """What a version 3 file holds was learned under the new rule (or put there
    by hand): it is taken as it is."""
    path = tmp_path / pt.FILE_NAME
    players = {"Burst": dict(OLD_PLAYERS["Burst"]), PINK: dict(OLD_PLAYERS[PINK])}
    _old_file(path, players, version=3)
    logs = []
    t = pt.PlayerTuner(path, log=logs.append)
    assert logs == [] and not t.dirty and sorted(t.players) == sorted(players)
    assert t.players["Burst"].offset == -20 and t.players["Burst"].window_down_wins == 0.0
    assert not (tmp_path / (pt.FILE_NAME + ".v2")).exists()


def test_the_copy_of_the_old_file_is_made_once_and_never_written_over(tmp_path):
    path, copy = tmp_path / pt.FILE_NAME, tmp_path / (pt.FILE_NAME + ".v2")
    first = _old_file(path, {"Burst": OLD_PLAYERS["Burst"]})
    t = pt.PlayerTuner(path)
    assert copy.read_bytes() == first and t.entry("Burst").offset == 0
    # WolfRAT closed before it saved: the same file again, the same result.
    again = pt.PlayerTuner(path)
    assert again.entry("Burst").offset == 0 and len(again.entry("Burst").moves) == 2
    # Back on 2.10.39 for a while (it writes version 2), then this build again:
    # the copy stays the one from before anything was changed.
    later = _old_file(path, {"Steady": OLD_PLAYERS["Steady"]})
    assert later != first
    third = pt.PlayerTuner(path)
    assert copy.read_bytes() == first and third.entry("Steady").offset == -20


def test_a_copy_that_cannot_be_made_is_said_and_the_file_still_loads(tmp_path, monkeypatch):
    path = tmp_path / pt.FILE_NAME
    _old_file(path, OLD_PLAYERS)

    def no_room(src, dst):
        with open(dst, "wb") as fh:
            fh.write(b"half")
        raise OSError("disk full")

    monkeypatch.setattr(pt.shutil, "copyfile", no_room)
    logs = []
    t = pt.PlayerTuner(path, log=logs.append)
    assert logs[0] == ("Auto-tune per player: could not keep a copy of wolfrat_player_tune.json "
                       "as it was before this version (disk full) - carrying on without one.")
    assert len(logs) == 4 and not t.problem and t.entry("Burst").offset == 0 and "Vex" in t.players
    assert sorted(p.name for p in tmp_path.iterdir()) == [pt.FILE_NAME]     # no half copy left


def test_a_version_1_file_gets_both_steps(tmp_path):
    """The version 1 -> 2 step still uses its own 55 % (as it ran on 5 Dec), then
    the version 3 step looks at what is left."""
    path = tmp_path / pt.FILE_NAME
    players = {
        # 110 of 201 = 54.7 %: the first step takes it (and leaves no record, as it always did).
        "Under55": _old_entry(offset=-20, moves=[_old_move("down", 0, -20, 201, 110)]),
        # 114 of 200 = 57 %: passes the first step, not the second.
        "Under60": _old_entry(offset=-20, moves=[_old_move("down", 0, -20, 200, 114)]),
        "Enough": _old_entry(offset=-20, moves=[_old_move("down", 0, -20, 200, 120)]),
    }
    before = _old_file(path, players, version=1)
    logs = []
    t = pt.PlayerTuner(path, log=logs.append)
    assert [(n, e.offset, len(e.moves)) for n, e in sorted(t.players.items())] == [
        ("Enough", -20, 1), ("Under55", 0, 1), ("Under60", 0, 2)]
    assert logs == ["Auto-tune per player: Under60 back to the server value (was +50): it was "
                    "learned from 114 of 200 shots under the old rule"]
    assert (tmp_path / (pt.FILE_NAME + ".v2")).read_bytes() == before


def test_a_move_on_record_without_its_numbers_counts_as_learned_from_nothing(tmp_path):
    path = tmp_path / pt.FILE_NAME
    bare = {"time": T0 - 86400, "why": "up", "from": 60, "to": 80}       # no shots, no wins,
    _old_file(path, {"Bare": _old_entry(offset=20, moves=[bare]),          # no server Extra
                     "Odd": _old_entry(offset=-20, moves=[dict(bare, why="down", shots="many",
                                                              wins=None, server_extra=60)])})
    logs = []
    t = pt.PlayerTuner(path, log=logs.append)
    assert logs == [
        "Auto-tune per player: Bare back to the server value (was +90): it was learned from "
        "0 of 0 shots under the old rule",
        "Auto-tune per player: Odd back to the server value (was +40): it was learned from "
        "0 of 0 shots under the old rule"]
    assert t.entry("Bare").offset == 0 and t.entry("Odd").offset == 0
    assert [(m["from"], m["to"], m["server_extra"]) for m in (
        t.entry("Bare").moves[-1], t.entry("Odd").moves[-1])] == [(90, 70, 70), (40, 60, 60)]


def test_a_version_3_file_keeps_the_recent_shots_and_a_wrong_one_is_a_broken_file(tmp_path):
    path = tmp_path / pt.FILE_NAME
    t = pt.PlayerTuner(path)
    s = Seat(t, name="Kit")
    s.look(dl=250)
    s.look(dw=200, uw=3, ul=1)                          # 450 down shots: the first ones fade
    e = s.entry
    assert e.offset == 0 and (e.down_wins, e.down_losses) == (200, 250)
    assert e.window_down_wins + e.window_down_losses == pytest.approx(400)
    assert e.window_down_wins == pytest.approx(179.3, abs=0.1)        # 44.8 % now, not 44.4 %
    assert e.window_down_wins != round(e.window_down_wins, 3)
    assert t.save(now=T0)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 3
    on_file = data["players"]["Kit"]
    assert on_file["window_down_wins"] == round(e.window_down_wins, 3)             # 3 decimals
    assert (on_file["window_up_wins"], on_file["window_up_losses"]) == (3.0, 1.0)
    again = pt.PlayerTuner(path)
    assert again.entry("Kit").to_json() == on_file == e.to_json() and not again.dirty
    assert again.entry("Kit").window_down_losses == on_file["window_down_losses"]
    # A version 3 file with no recent shots in it (one put together by hand): they
    # start at 0.
    for key in WINDOW_KEYS:
        del data["players"]["Kit"][key]
    path.write_text(json.dumps(data), encoding="utf-8")
    bare = pt.PlayerTuner(path).entry("Kit")
    assert (bare.window_down_wins, bare.window_up_losses, bare.down_wins) == (0.0, 0.0, 200)
    # Anything but a number there: that entry is left out, as for every other
    # field (and the file is kept as a copy).
    for wrong in ("lots", None, True, [1], float("nan")):
        data["players"]["Kit"]["window_up_wins"] = wrong
        path.write_text(json.dumps(data), encoding="utf-8")
        before = _damaged_names(tmp_path)
        broken = pt.PlayerTuner(path)
        assert broken.players == {} and path.exists() and _damaged(tmp_path, before).exists()
        assert "window_up_wins is not a number" in broken.problem
    # A count below 0 there is read as 0, like a score.
    data["players"]["Kit"]["window_up_wins"] = -5
    path.write_text(json.dumps(data), encoding="utf-8")
    assert pt.PlayerTuner(path).entry("Kit").window_up_wins == 0.0


# ------------------------------------------------- synthetic replays
# A simulated player whose best Extra is ``best``: every disagreeing shot is won
# by the side nearer ``best`` with an edge of 60:40 per 40 ms (50:50 when both
# sides are as near).  One look a second, 0-2 disagreeing shots per side.

def _replay(tmp_path, best, ping=60, shots=3000, edge=0.1, seed=1, mode=pt.WATCH,
            flat=False, adopt_after=0):
    rng = random.Random(seed)
    tuner = pt.PlayerTuner(tmp_path / ("replay%d.json" % seed))
    row = _row("Sim", slot=0, ping=ping, center=G)
    now = T0
    tuner.observe([row], G, mode, now)
    pending, pending_since = None, 0.0
    total, first_within, moves = 0, None, []

    def p_alt(c, a):
        if flat:
            return 0.5
        d = (abs(c - best) - abs(a - best)) / 40.0 * edge
        return 0.5 + max(-edge, min(edge, d))

    def helper_takes(extra):
        row.want_hash, row.want_extra_ms = lc.name_hash("Sim"), extra
        row.center_ms = lc.personal_extra(extra, G, ping)

    helper_takes(G)
    while total < shots:
        now += 1.0
        c = row.center_ms
        for alt, wins, losses in ((c - 40, "down_wins", "down_losses"),
                                  (c + 40, "up_wins", "up_losses")):
            for _ in range(rng.choice((0, 1, 1, 2))):
                if total < shots:
                    total += 1
                    key = wins if rng.random() < p_alt(c, alt) else losses
                    setattr(row, key, getattr(row, key) + 1)
        moves += tuner.observe([row], G, mode, now)
        _h, extra = tuner.wants([row], G, mode)[0]
        if extra != row.want_extra_ms and pending != extra:
            pending, pending_since = extra, now
        if pending is not None and now - pending_since >= adopt_after:
            helper_takes(pending)                       # On: at death or after 120 s
            pending = None
        if first_within is None and abs(row.center_ms - best) <= 20:
            first_within = total
    return first_within, moves, row.center_ms


# The disagreeing shots (down + up together) it may take to come within 20 ms:
# (best, edge per 40 ms) -> (the median of 12 runs, the slowest run).  A move
# needs 200 recent shots of ITS direction, and about half the shots are the
# other direction's, so one step is 400 or more of these; 60 ms lower is two
# steps.  Measured when written: 65:35 - median 834, slowest 1,329 (two steps)
# and 433 / 719 (one step); 60:40, which is right at the 60 % a move needs, so
# it waits for a good spell - 1,444 / 2,759 and 473 / 2,264.  (The old rule: 402 /
# 578, 219 / 496, 716 / 1,071 and 419 / 746.)
_REPLAY_WITHIN = {(G - 60, 0.15): (1000, 1500), (G + 40, 0.15): (600, 1000),
                  (G - 60, 0.10): (1600, 2900), (G + 40, 0.10): (1000, 2500)}


@pytest.mark.parametrize("best, edge", sorted(_REPLAY_WITHIN))
def test_replay_a_player_with_their_own_best_extra_gets_there(tmp_path, best, edge):
    """60 ms under the server value (ez-like) and 40 over it (A-99-like), with
    a 65:35 and a 60:40 edge per 40 ms."""
    firsts, finals = [], []
    for seed in range(12):
        first, moves, final = _replay(tmp_path, best, seed=seed, edge=edge)
        assert first is not None, f"seed {seed} never came within 20 ms of {best}"
        firsts.append(first)
        finals.append(final)
        assert all(abs(m["to"] - m["from"]) == 20 for m in moves)
        assert all(m["shots"] >= pt.PT_MIN_SHOTS
                   and m["wins"] * 100 >= pt.PT_MIN_WIN_PCT * m["shots"] for m in moves)
    # Within 20 ms, and still there at the end (no wandering off).
    assert all(abs(f - best) <= 20 for f in finals)
    # Disagreeing shots (down + up) it took: a few busy nights at most.
    median_within, all_within = _REPLAY_WITHIN[(best, edge)]
    assert statistics.median(firsts) <= median_within and max(firsts) <= all_within


def test_replay_on_mode_with_values_taken_on_two_minutes_later(tmp_path):
    # Measured when written: 2,979, 1,424, 1,870 and 2,599 (the old rule: 800 to 1,166).
    for seed in range(4):
        first, moves, final = _replay(tmp_path, G - 60, seed=seed, mode=pt.ON, shots=4000,
                                      adopt_after=pt.PT_ADOPT_WAIT_S)
        assert first is not None and first <= 3000 and abs(final - (G - 60)) <= 20
        assert all(m["mode"] == "on" for m in moves)


def test_replay_a_flat_player_is_left_alone(tmp_path):
    """50:50 on both sides, 20 players x 5,000 disagreeing shots.  Measured when
    written: 1 move in all of them (the old rule: 5; the scores alone, by the
    research's numbers, about one per 5,000 shots)."""
    counts = [len(_replay(tmp_path, G, shots=5000, seed=seed, flat=True)[1]) for seed in range(20)]
    assert sum(counts) <= 3 and max(counts) <= 1


@pytest.mark.parametrize("ping, top", [(60, G + 40), (150, G + 20), (200, G)])
def test_replay_up_moves_stop_at_the_limits(tmp_path, ping, top):
    """A player whose best is far above: +40 at most, 250 ms of ping + Extra."""
    first, moves, final = _replay(tmp_path, G + 300, ping=ping, shots=4000, edge=0.25, seed=3)
    assert final == top
    assert all(m["to"] <= G + 40 and ping + m["to"] <= 250 for m in moves if m["to"] > G)


def test_replay_down_stops_at_no_rewind(tmp_path):
    first, moves, final = _replay(tmp_path, -300, ping=30, shots=6000, edge=0.25, seed=5)
    assert final == -30                                 # rewind 0: plain JO for this shooter


def test_what_loading_changed_is_kept_for_the_event_log(tmp_path):
    """The clean-up lines go to WolfRAT's log and stay in ``notes`` (the page
    writes them into the lag comp event log); a version 3 file leaves none."""
    path = tmp_path / pt.FILE_NAME
    _old_file(path, OLD_PLAYERS)
    logs = []
    t = pt.PlayerTuner(path, log=logs.append)
    assert t.notes == logs and len(t.notes) == 3
    assert all("back to the server value" in note for note in t.notes)
    assert t.save(now=T0)
    again = pt.PlayerTuner(path, log=logs.append)
    assert again.notes == [] and len(logs) == 3


def test_the_tooltip_names_both_rules_for_a_move(tuner):
    """Review 2026-12-15, Server 51: 'N of 150 disagreeing shots before a move'
    made a player past 150 who did not move look stuck."""
    s = Seat(tuner, "Kit", ping=100)
    s.look(dw=3)
    s.entry.since_move = 180
    tip = tuner.tooltip(s.row, G, pt.WATCH)
    assert "180 disagreeing shots since the last move" in tip
    assert f"at least {pt.PT_MIN_BETWEEN} between two moves" in tip
    assert f"A move needs {pt.PT_MIN_SHOTS} or more such shots with {pt.PT_MIN_WIN_PCT} %" in tip
    assert "of 150 disagreeing shots before a move" not in tip
