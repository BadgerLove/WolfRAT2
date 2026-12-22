"""Kills counted twice after a side change (Dale 2026-12-22; vault Development 'Handoff - Kills
counted twice after a side change').

The game wipes a player's record on a side change and Keep stats writes it back within a second.
When the match records looked in between, they took the written-back numbers for new ones: 6 kills,
a side change and 2 more kills were stored as 6 and 8.  Each part was right alone, so these tests
run the real StatsKeeper, the real Reader and the real Tracker on one made-up server."""

import random
import struct

import pytest

from tests.test_mmr_collector import FakeServer, collector_for
from wolfrat import mmr_collector as mc, mmr_core
from wolfrat.keep_stats import FRIENDLY_KILL_LIMIT_VA, StatsKeeper

K, D, XP, SHOTS = (mmr_core.NAMED[c] - 1 for c in ("kills", "deaths", "xp", "shots"))
ONE = mmr_core.NOT_A_COUNT - 1
HOME = b"\x0a\x00\x00\x01"


class Server(FakeServer):
    """The match records' made-up server, with writes, and something that happens in mid-look."""

    def __init__(self):
        super().__init__()
        self.u32(FRIENDLY_KILL_LIMIT_VA, 5)
        self.fail_writes = False
        self.at_read = None                          # (address, what to do just before it is read)

    def read(self, address, size):
        if self.at_read is not None and address == self.at_read[0]:
            (_, act), self.at_read = self.at_read, None
            act()
        return super().read(address, size)

    def write(self, address, data):
        if self.fail_writes:
            raise OSError("could not write")
        self.put(address, data)


class Game:
    def __init__(self, folder):
        self.folder, self.server, self.t = folder, Server(), 1000.0
        self.joined = 5000
        self.lines = []
        self.start_wolfrat()

    def start_wolfrat(self):
        self.keeper = StatsKeeper(clock=lambda: self.t)
        self.collector, self.lines = collector_for(self.folder, self.server)
        if hasattr(self.keeper, "notes"):            # so the faults can be shown on the code from before the fix
            self.collector.put_back_notes = self.keeper.notes
        self.state = {"next_full": 0.0, "game": 0}

    # ---- the two halves of WolfRAT -------------------------------------------------------
    def look(self):
        self.t += 1.0
        self.collector.step(self.t, self.state)

    def keep(self):
        self.keeper.tick(self.server)

    def both(self):
        self.keep()
        self.look()

    # ---- the game ------------------------------------------------------------------------
    def join(self, index, name="Ann", team=1):
        self.joined += 1
        self.wipe(index)
        self.hill(index, 0)
        self.server.join(index, name, team=team, joined=self.joined, ip=HOME)
        self.hill(index, 0)
        self.server.counter(index, ONE, 1)

    def leave(self, index):
        self.server.put(self.server.slot(index) + mc.ACTIVE, b"\0")

    def wipe(self, index):
        for i in range(mmr_core.COUNTERS):
            self.server.counter(index, i, 0)

    def side(self, index, team):
        """Server_ChangeEntityTeam: the record goes to zero, the hill score does not."""
        self.wipe(index)
        self.server.put(self.server.slot(index) + mc.TEAM, bytes([team]))

    def zero_score(self, index):
        self.wipe(index)
        self.server.counter(index, ONE, 1)

    def get(self, index, i):
        return struct.unpack("<i", self.server.read(self.server.slot(index) + mc.STATS + 4 * i, 4))[0]

    def add(self, index, kills=0, deaths=0, xp=0, shots=0):
        for i, n in ((K, kills), (D, deaths), (XP, xp), (SHOTS, shots)):
            self.server.counter(index, i, self.get(index, i) + n)

    def hill(self, index, seconds):
        self.server.put(self.server.slot(index) + mc.HILL, struct.pack("<i", seconds))

    # ---- what was stored -----------------------------------------------------------------
    def stored(self, columns="kills, deaths, xp, shots"):
        """{(name, team): the stored numbers}, from the database, after the round has ended."""
        self.server.over(winner=1)
        self.look()
        rows = self.collector._db.execute(
            "SELECT name_lower, team, %s FROM round_spans ORDER BY 1, 2" % columns).fetchall()
        assert self.collector._db.execute("SELECT COUNT(*) FROM rounds").fetchone()[0] == 1
        return {row[:2]: row[2:] for row in rows}


@pytest.fixture
def game(tmp_path):
    made = Game(tmp_path)
    made.join(1)
    made.both()
    return made


def six(game, index=1):
    game.add(index, kills=6, deaths=1, xp=60, shots=50)
    game.t += 4.0                                    # a death takes a real player a few seconds
    game.both()


# ---- a side change ---------------------------------------------------------------------------

def test_a_side_change_with_a_look_before_the_numbers_are_back(game):
    six(game)
    game.side(1, 2)
    game.look()                                      # sees the wiped board
    game.keep()                                      # the numbers are back
    game.look()
    assert game.get(1, K) == 6                       # the player still has them on the board
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 10)}
    assert not any("spawn death loop" in line for line in game.lines)


def test_a_side_change_with_no_look_in_between_is_right_as_before(game):
    six(game)
    game.side(1, 2)
    game.keep()
    game.look()
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 10)}


@pytest.mark.parametrize("seen", [True, False])
def test_a_kill_in_the_same_second_as_the_write_back_counts_once(game, seen):
    six(game)
    game.side(1, 2)
    if seen:
        game.look()
    game.add(1, kills=1, xp=10, shots=3)             # before Keep stats gets there
    game.keep()
    game.add(1, kills=1, xp=10, shots=4)             # and just after it
    game.look()
    assert game.get(1, K) == 8
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 7)}


@pytest.mark.parametrize("seen", [True, False])
def test_a_kill_only_keep_stats_saw_before_the_change_counts_once(game, seen):
    six(game)
    game.add(1, kills=1, xp=10, shots=1)
    game.keep()                                      # the records have not looked since
    game.side(1, 2)
    if seen:
        game.look()
    game.keep()
    game.look()
    stored = game.stored()
    assert [sum(v[i] for v in stored.values()) for i in range(4)] == [7, 1, 70, 51]


@pytest.mark.parametrize("seen", [True, False])
def test_a_shot_only_the_records_saw_before_the_change(game, seen):
    """Keep stats wrote back 50 shots, the records had counted 51: nothing is counted again."""
    six(game)
    game.add(1, shots=1)
    game.look()
    game.side(1, 2)
    if seen:
        game.look()
    game.keep()
    game.look()
    assert game.get(1, SHOTS) == 50
    assert game.stored() == {("ann", 1): (6, 1, 60, 51), ("ann", 2): (0, 0, 0, 0)}


def test_there_and_back_again(game):
    six(game)
    game.side(1, 2)
    game.look()
    game.both()
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    game.side(1, 1)
    game.look()
    game.both()
    assert game.get(1, K) == 8
    game.add(1, kills=3, xp=30, shots=9)
    game.both()
    assert game.stored() == {("ann", 1): (9, 1, 90, 59), ("ann", 2): (2, 0, 20, 10)}


def test_keep_stats_on_team_change_off_starts_from_zero(game):
    game.keeper.keep_on_team_change = False
    six(game)
    game.side(1, 2)
    game.look()
    game.both()
    assert game.get(1, K) == 0
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 10)}


def test_an_admins_zero_score_stays_a_zero(game):
    six(game)
    game.zero_score(1)
    game.look()
    game.both()
    assert game.get(1, K) == 0
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (8, 1, 80, 60)}


@pytest.mark.parametrize("keep", [True, False])
def test_the_hill_score_is_not_counted_twice(game, keep):
    """The game leaves the hill score alone on a side change (kong.c 268277-268333)."""
    game.keeper.keep_on_team_change = keep
    six(game)
    game.hill(1, 40)
    game.both()
    game.side(1, 2)
    game.look()
    game.both()
    game.add(1, kills=1)
    game.hill(1, 45)
    game.both()
    assert game.stored("kills, hill_seconds") == {("ann", 1): (6, 40), ("ann", 2): (1, 5)}


# ---- the write and the look at the same moment ------------------------------------------------

@pytest.mark.parametrize("offset", [0, mc.HILL])     # before the counters are read, and after
def test_a_look_while_keep_stats_is_writing_is_taken_again(game, offset):
    six(game)
    game.side(1, 2)
    game.look()
    game.server.at_read = (game.server.slot(1) + offset, game.keep)
    game.look()
    assert game.server.at_read is None and game.get(1, K) == 6
    game.collector.step(game.t + mc.FAST_EVERY, game.state)      # looks again at once, not a second later
    assert game.collector._tracker.last_t == game.t + mc.FAST_EVERY
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 10)}


def test_a_failed_write_leaves_no_note(game):
    six(game)
    game.side(1, 2)
    game.look()
    game.server.fail_writes = True
    game.both()
    game.both()
    assert game.keeper.notes.take(game.keeper.notes.stamp) == [] and game.get(1, K) == 0
    game.server.fail_writes = False
    game.both()                                      # tried again a second later
    assert game.get(1, K) == 6
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 10)}


# ---- a rejoin, and a hung old copy -------------------------------------------------------------

@pytest.mark.parametrize("late_shot", [0, 1])
def test_a_leaver_who_comes_back(game, late_shot):
    six(game)
    game.add(1, shots=late_shot)                     # seen by the records only
    game.look()
    game.leave(1)
    game.both()
    game.join(2)
    game.look()                                      # back, still at zero
    game.both()
    assert game.get(2, K) == 6
    game.side(2, 2)                                  # picks the other team: wiped and written back again
    game.look()
    game.both()
    game.add(2, kills=1, xp=10, shots=5)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50 + late_shot), ("ann", 2): (1, 0, 10, 5)}


def test_real_shots_after_a_rejoin_are_never_taken_off(game):
    """The guess this replaces took one shot off again and again for a player who left with one."""
    game.add(1, shots=1)
    game.both()
    game.leave(1)
    game.both()
    game.join(2)
    game.both()
    for _ in range(5):
        game.add(2, shots=1)
        game.both()
    assert game.stored() == {("ann", 1): (0, 0, 0, 6)}


def test_moved_to_the_other_side_and_gone_the_same_second(game):
    """The records saw the wiped board, Keep stats still had the full one and gives that back."""
    six(game)
    game.side(1, 2)
    game.look()
    game.leave(1)
    game.both()
    game.join(2, team=2)
    game.look()
    game.both()
    assert game.get(2, K) == 6
    game.add(2, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 10)}


@pytest.mark.parametrize("old, new", [(1, 2), (3, 2)])           # the old copy before and after the new one
@pytest.mark.parametrize("seen", [True, False])
def test_a_hung_old_copy(tmp_path, old, new, seen):
    game = Game(tmp_path)
    game.join(old)
    game.both()
    six(game, old)
    game.hill(old, 40)
    game.both()
    game.join(new)
    if seen:
        game.look()
    game.both()
    assert (game.get(old, K), game.get(new, K)) == (0, 6)
    game.add(new, kills=2, xp=20, shots=10)
    game.hill(new, 45)
    game.both()
    game.leave(old)                                  # the server lets go of it
    game.both()
    assert game.stored("kills, deaths, xp, shots, hill_seconds") == {("ann", 1): (8, 1, 80, 60, 45)}


# ---- WolfRAT closed in mid-round ----------------------------------------------------------------

def test_a_restart_between_the_wipe_and_the_write_back(game):
    """The new WolfRAT has nothing to write back, so the new side starts from zero."""
    six(game)
    game.side(1, 2)
    game.look()
    game.collector._close()
    game.start_wolfrat()
    game.look()
    game.both()
    assert game.get(1, K) == 0
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 10)}


def test_a_restart_just_after_the_write_back(game):
    six(game)
    game.side(1, 2)
    game.look()
    game.keep()
    game.collector._close()                          # closed before the records looked again
    game.start_wolfrat()
    game.look()
    game.add(1, kills=2, xp=20, shots=10)
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (2, 0, 20, 10)}


def test_a_round_saved_by_the_version_before_carries_on(game):
    six(game)
    del game.collector._tracker.round["wiped"]
    game.collector._close()
    game.start_wolfrat()
    game.both()
    game.side(1, 2)
    game.look()
    game.both()
    assert game.stored() == {("ann", 1): (6, 1, 60, 50), ("ann", 2): (0, 0, 0, 0)}


def test_notes_from_an_old_round_are_dropped(game):
    six(game)
    game.collector.enabled = False                   # match records off: nobody reads the notes
    game.side(1, 2)
    game.keep()
    for _ in range(40):
        game.look()
    assert game.collector._tracker.round is None
    game.server.over()
    game.keep()
    game.collector.enabled = True
    game.look()
    game.wipe(1)
    game.server.u32(mc.ROUND_OVER_VA, 0)
    game.server.put(mc.MISSION_VA, b"AS-Next.npj\0")
    game.both()
    game.add(1, kills=3)
    game.both()
    game.server.over()
    game.look()
    assert game.collector._db.execute("SELECT team, kills FROM round_spans ORDER BY round_id DESC").fetchone() == (2, 3)


# ---- a | in the name -------------------------------------------------------------------------------

def test_a_bar_in_the_name(tmp_path):
    """The name and the team were cut apart at the first |, so every save failed for him."""
    game = Game(tmp_path)
    game.join(1, name="Kill|er|")
    game.join(2, name="Kill", team=2)
    game.both()
    game.add(1, kills=3)
    game.add(2, kills=1)
    for _ in range(70):                              # over a save and a snapshot
        game.both()
    assert game.stored("kills, name, at_end") == {("kill|er|", 1): (3, "Kill|er|", 1), ("kill", 2): (1, "Kill", 1)}
    db = game.collector._db
    assert db.execute("SELECT winner, players_seen, end_reason FROM rounds").fetchone() == (1, 2, "round_end")
    assert dict(db.execute("SELECT name_lower, kills FROM snapshots").fetchall()) == {"kill|er|": 3, "kill": 1}


# ---- anything, in any order --------------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(40))
def test_whatever_happens_every_kill_is_stored_once(tmp_path, seed):
    """Side changes, rejoins and hung copies in a made-up order, with the two halves of WolfRAT
    looking whenever they like: what is stored for each side is what was really done there."""
    rng = random.Random(seed)
    game = Game(tmp_path)
    slot, team, old = 1, 1, None
    game.join(slot, team=team)
    game.both()
    # A score to lose: a player with 2 kills who makes 2 more in the second he is wiped looks
    # to Keep stats and to the records as if he was never wiped.
    game.add(slot, kills=20, shots=200)
    game.both()
    done = {1: [20, 200], 2: [0, 0]}

    def play():
        kills, shots = rng.randint(0, 2), rng.randint(0, 5)
        game.add(slot, kills=kills, shots=shots)
        done[team][0] += kills
        done[team][1] += shots

    for _ in range(40):
        play()
        what = rng.choice(["play", "play", "side", "rejoin", "hang"])
        if what != "play":
            game.look()                              # what nobody ever saw cannot be stored
            if rng.random() < 0.5:
                game.keep()
        if what == "side":
            team = 3 - team
            game.side(slot, team)
        elif what in ("rejoin", "hang"):
            if old is not None:
                game.leave(old)
                old = None
                game.both()
            if what == "rejoin":
                game.leave(slot)
            else:
                old = slot
            if what == "rejoin" and rng.random() < 0.5:
                game.both()
            slot = slot % 5 + 1
            game.join(slot, team=team)
        for act in rng.sample([game.look, game.keep, play], 3):
            act()
        game.keep()                                  # Keep stats looks once a second
    game.both()
    stored = game.stored("kills, shots")
    assert {t: list(stored.get(("ann", t), (0, 0))) for t in (1, 2)} == done
