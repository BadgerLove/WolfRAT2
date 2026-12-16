"""Killing sprees from the server's memory (Dale, 2026-12-03).

DM-RedneckChristmas, 3 Dec: 659 deaths in 17 minutes.  The 5 s player list threw
away kills made in the same list as the killer's own death, so 25 sprees were never
said and "spree ended" counts came out one short.  kill_feed_memory reads every kill
and death twice a second in the order the server's frame clock puts them.

The fake server keeps its memory at the real offsets and changes it the way
GameEvent_PlayerDeath does: the victim's death clock + last attacker first, then
the scoring (killer raw[5] for an enemy kill, victim raw[7] for every death).
"""

import struct

import pytest

from wolfrat import first_blood_memory as fbm
from wolfrat import kill_feed_memory as kfm

FRAMES_PER_SECOND = 62.5
BASE, ENTITIES = 0x1000000, 0x8000000
DM, AAS = 0x00000, 0x10010


class FakeMemory:
    def __init__(self):
        self.data = {}
        self.fail = False

    def put(self, address, raw):
        for i, b in enumerate(raw):
            self.data[address + i] = b

    def u32(self, address, value):
        self.put(address, struct.pack("<I", value & 0xFFFFFFFF))

    def read(self, address, size):
        if self.fail:
            raise OSError("Could not read the server's memory (has it closed?).")
        return bytes(self.data.get(address + i, 0) for i in range(size))


class FakeServer:
    def __init__(self, capacity=16, game_type=DM):
        self.mem = FakeMemory()
        self.mem.u32(fbm.CAPACITY_VA, capacity)
        self.mem.u32(fbm.SLOTPTR_VA, BASE)
        self.mem.u32(fbm.GAME_TYPE_VA, game_type)
        self.round_over(False)
        self.game_type = game_type

    def slot(self, i):
        return BASE + i * fbm.SLOT_STRIDE

    def entity(self, i):
        return ENTITIES + i * 0x1000

    def _get(self, address):
        return struct.unpack("<i", self.mem.read(address, 4))[0]

    def _add(self, address, n=1):
        self.mem.put(address, struct.pack("<i", self._get(address) + n))

    def join(self, i, name, team=1, kills=0, deaths=0):
        s = self.slot(i)
        self.mem.u32(s + fbm.ENTITY_OFFSET, self.entity(i))
        self.mem.put(s + fbm.ACTIVE_OFFSET, b"\x01")
        self.mem.put(s + fbm.NAME_OFFSET, name.encode("latin-1").ljust(fbm.NAME_LEN, b"\0"))
        self.mem.put(s + kfm.KILLS_OFFSET, struct.pack("<i", kills))
        self.mem.put(s + kfm.DEATHS_OFFSET, struct.pack("<i", deaths))
        self.mem.u32(s + fbm.DEATH_CLOCK_OFFSET, 0)
        self.mem.put(self.entity(i) + fbm.TEAM_OFFSET, bytes([team]))

    def leave(self, i):
        self.mem.put(self.slot(i) + fbm.ACTIVE_OFFSET, b"\x00")

    def round_over(self, over):
        self.mem.u32(fbm.ROUND_OVER_FLAG, 1 if over else 0)

    def die(self, killer, victim, frame, scored=True):
        """Death clock + last attacker; ``scored``: the counters too (False = the
        read lands between the stamp and the scoring)."""
        self.mem.u32(self.slot(victim) + fbm.DEATH_CLOCK_OFFSET, frame)
        self.mem.u32(self.entity(victim) + fbm.KILLER_OFFSET, self.entity(killer))
        if scored:
            self.score(killer, victim)

    def score(self, killer, victim):
        team = lambda i: self.mem.read(self.entity(i) + fbm.TEAM_OFFSET, 1)
        if killer != victim and not (self.game_type & fbm.TEAMS and team(killer) == team(victim)):
            self._add(self.slot(killer) + kfm.KILLS_OFFSET)
        self._add(self.slot(victim) + kfm.DEATHS_OFFSET)

    def spawn(self, i):
        self.mem.u32(self.slot(i) + fbm.DEATH_CLOCK_OFFSET, 0)

    def zero_scores(self):
        for i in range(16):
            self.mem.put(self.slot(i) + kfm.KILLS_OFFSET, struct.pack("<i", 0))
            self.mem.put(self.slot(i) + kfm.DEATHS_OFFSET, struct.pack("<i", 0))


class FakeReader:
    def __init__(self, server):
        self.server = server
        self.pid = 4242
        self.readable = True
        self.status = "Server process not found on this PC."
        self.released = []

    def handle(self):
        return self.server.mem if self.readable else None

    def release(self, why):
        self.released.append(why)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def server():
    return FakeServer()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def feed(server, clock):
    f = kfm.KillFeedMemory(reader=FakeReader(server), clock=clock)
    f.start(new_map=False)
    return f


def at(seconds):
    return 4_000_000 + int(seconds * FRAMES_PER_SECOND)


def short(events):
    return [(e.kind, e.name, e.other) for e in events]


def test_kill_and_own_death_in_one_read_come_out_in_order(server, feed):
    """The case the list got wrong: Dale kills Ham, then elk kills Dale, all
    inside one read.  Kill first, then the death that ends the streak."""
    server.join(1, "FMJ-BadgerLove")
    server.join(2, "Ham")
    server.join(3, "elk road")
    assert feed.poll() == []
    server.die(1, 2, at(10.0))                     # Dale kills Ham
    server.die(3, 1, at(10.3))                     # elk road kills Dale
    assert short(feed.poll()) == [
        ("kill", "FMJ-BadgerLove", "Ham"),
        ("death", "Ham", "FMJ-BadgerLove"),
        ("kill", "elk road", "FMJ-BadgerLove"),
        ("death", "FMJ-BadgerLove", "elk road"),
    ]


def test_respawn_kill_after_death_in_one_read_starts_the_new_streak(server, feed):
    """Dale dies, respawns, kills Ham - all between two reads.  The list saw K+1
    D+1 and dropped the kill; here the kill comes after the death."""
    server.join(1, "FMJ-BadgerLove")
    server.join(2, "Ham")
    server.join(3, "elk road")
    feed.poll()
    server.die(3, 1, at(20.0))
    server.spawn(1)
    server.die(1, 2, at(23.0))
    events = feed.poll()
    assert [(e.kind, e.name) for e in events if e.name == "FMJ-BadgerLove"] == [
        ("death", "FMJ-BadgerLove"), ("kill", "FMJ-BadgerLove")]


def test_a_suicide_is_a_death_without_a_killer(server, feed):
    server.join(1, "Colinsky")
    feed.poll()
    server.die(1, 1, at(5.0))                      # fell off the chimney
    assert short(feed.poll()) == [("death", "Colinsky", "")]


def test_a_team_kill_is_a_death_without_a_killer_and_no_kill(clock):
    server = FakeServer(game_type=AAS)
    feed = kfm.KillFeedMemory(reader=FakeReader(server), clock=clock)
    server.join(1, "Belsman", team=1)
    server.join(2, "Mai ling", team=1)
    feed.poll()
    server.die(1, 2, at(5.0))
    assert short(feed.poll()) == [("death", "Mai ling", "")]


def test_a_kill_seen_before_its_victims_death_waits_for_it(server, feed, clock):
    """The read can land with the killer's counter up and the victim's stamp not
    seen yet (slots read one after another): the kill waits, then gets its clock."""
    server.join(1, "ez")
    server.join(2, "Nikolay")
    feed.poll()
    server._add(server.slot(1) + kfm.KILLS_OFFSET)  # ez's counter first ...
    assert feed.poll() == []                         # ... held
    clock.now += 0.5
    server.mem.u32(server.slot(2) + fbm.DEATH_CLOCK_OFFSET, at(7.0))
    server.mem.u32(server.entity(2) + fbm.KILLER_OFFSET, server.entity(1))
    server._add(server.slot(2) + kfm.DEATHS_OFFSET)
    events = feed.poll()
    assert short(events) == [("kill", "ez", "Nikolay"), ("death", "Nikolay", "ez")]
    assert events[0].clock == at(7.0)


def test_a_kill_with_no_victim_goes_out_after_the_hold(server, feed, clock):
    server.join(1, "ez")
    feed.poll()
    server._add(server.slot(1) + kfm.KILLS_OFFSET)   # a co-op bot: no slot death
    assert feed.poll() == []
    clock.now += kfm.HOLD_SECONDS
    assert short(feed.poll()) == [("kill", "ez", "")]


def test_round_over_resets_once_and_the_new_map_counts_from_zero(server, feed, clock):
    server.join(1, "AngelExalted", kills=96, deaths=73)
    server.join(2, "ares2", kills=30, deaths=31)
    feed.poll()
    server.round_over(True)
    # The round end's reset says so (10 #3: the same map again is a new round).
    assert short(feed.poll()) == [("reset", "", "round over")]
    assert feed.round_over
    assert feed.poll() == []                          # only once
    server.zero_scores()
    server.die(1, 2, at(100.0))                       # first kill of the new map, before our first read
    server.round_over(False)
    # A death already there at the first read isn't matched (a player who hasn't
    # spawned still carries the old map's round-end stamp), so the kill waits
    # out the hold and goes without a victim; both still count.
    assert short(feed.poll()) == [("death", "ares2", "")]
    clock.now += kfm.HOLD_SECONDS
    assert short(feed.poll()) == [("kill", "AngelExalted", "")]
    server.die(2, 1, at(110.0))
    assert short(feed.poll()) == [("kill", "ares2", "AngelExalted"), ("death", "AngelExalted", "ares2")]


def test_scores_going_down_without_the_latch_is_a_reset(server, feed):
    server.join(1, "A-99", kills=9, deaths=10)
    server.join(2, "ez", kills=55, deaths=47)
    server.join(3, "Belsman", kills=27, deaths=31)
    feed.poll()
    server.zero_scores()
    assert short(feed.poll()) == [("reset", "", "")]
    server.die(1, 2, at(3.0))
    assert short(feed.poll()) == [("kill", "A-99", "ez"), ("death", "ez", "A-99")]


def test_keep_stats_putting_a_score_back_is_not_a_kill(server, feed):
    server.join(1, "Colinsky")
    feed.poll()
    server.mem.put(server.slot(1) + kfm.KILLS_OFFSET, struct.pack("<i", 648))
    server.mem.put(server.slot(1) + kfm.DEATHS_OFFSET, struct.pack("<i", 500))
    assert feed.poll(skip=lambda name: name == "Colinsky") == []
    server.join(2, "ez")
    feed.poll()
    server.die(1, 2, at(9.0))
    assert short(feed.poll()) == [("kill", "Colinsky", "ez"), ("death", "ez", "Colinsky")]


def test_unreadable_memory_is_none(server, feed):
    feed._reader.readable = False
    assert feed.poll() is None


def test_a_failed_read_is_none_and_releases_the_handle(server, feed):
    server.join(1, "ez")
    feed.poll()
    server.mem.fail = True
    assert feed.poll() is None
    assert feed._reader.released


def test_a_busy_deathmatch_counts_every_streak(server, clock):
    """12 players, a kill every 1.5 s, reads every 0.5 s: every streak the
    server saw comes out of the feed exactly (the list lost a third of them)."""
    import random
    rng = random.Random(267)
    feed = kfm.KillFeedMemory(reader=FakeReader(server), clock=clock)
    names = [f"P{i}" for i in range(12)]
    for i, n in enumerate(names):
        server.join(i, n)
    feed.poll()
    true_streak, true_spree, true_end = {n: 0 for n in names}, [], []
    got_streak, got_spree, got_end = {n: 0 for n in names}, [], []
    t = 0.0
    died = {i: -99.0 for i in range(12)}
    for _ in range(600):
        t += rng.choice([0.2, 0.5, 1.0, 1.5, 2.5])
        alive = [i for i in range(12) if t - died[i] >= 3.0]   # respawn takes a few seconds
        if len(alive) < 2:
            continue
        k, v = rng.sample(alive, 2)
        if rng.random() < 0.05:
            k = v                                     # a suicide now and then
        died[v] = t
        server.die(k, v, at(t))
        if k != v:
            true_streak[names[k]] += 1
            if true_streak[names[k]] in (3, 5, 7):
                true_spree.append((names[k], true_streak[names[k]]))
        if true_streak[names[v]] >= 3:
            true_end.append((names[v], true_streak[names[v]]))
        true_streak[names[v]] = 0
        while clock.now < 100.0 + t:
            clock.now += 0.5
            for e in feed.poll():
                if e.kind == "kill":
                    got_streak[e.name] += 1
                    if got_streak[e.name] in (3, 5, 7):
                        got_spree.append((e.name, got_streak[e.name]))
                elif e.kind == "death":
                    if got_streak[e.name] >= 3:
                        got_end.append((e.name, got_streak[e.name]))
                    got_streak[e.name] = 0
            for i in range(12):
                if clock.now - 100.0 - died[i] >= 2.0:
                    server.spawn(i)
    clock.now += 5
    for e in feed.poll():
        pass
    assert got_spree == true_spree
    assert got_end == true_end


class RealBulkServer:
    """The fake server's memory, with its slot table read through the REAL
    ProcessMemory.read_bulk (out of this test process) on every poll: the bytes
    come back in exactly the type WolfRAT gets from a live server."""

    def __init__(self, server, capacity=16):
        import os

        from wolfrat import weather

        self._mem = server.mem
        self._size = capacity * fbm.SLOT_STRIDE
        self._real = weather.ProcessMemory(os.getpid(), writable=False)
        self._keep = None
        self.bulk_reads = 0

    def read(self, address, size):
        return self._mem.read(address, size)

    def read_bulk(self, address, size):
        import ctypes

        assert address == BASE and size == self._size
        table = bytearray(size)
        for at, value in self._mem.data.items():
            if BASE <= at < BASE + size:
                table[at - BASE] = value
        self._keep = ctypes.create_string_buffer(bytes(table), size)
        self.bulk_reads += 1
        return self._real.read_bulk(ctypes.addressof(self._keep), size)

    def close(self):
        self._real.close()


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows only")
def test_kills_are_read_through_the_real_one_go_read_of_a_process(server, clock):
    """2.10.36: the one-read slot table came back as a view Python would not
    index; every poll of a running map raised, the reader was let go and the
    5 s player list counted the sprees again (late)."""
    server.join(1, "Mako")
    server.join(2, "Hex")
    server.join(3, "Ivy")
    real = RealBulkServer(server)
    reader = FakeReader(server)
    reader.handle = lambda: real
    feed = kfm.KillFeedMemory(reader=reader, clock=clock, timer=clock)
    try:
        assert feed.poll() == []                       # the first read: nothing to compare yet
        assert reader.released == [], feed.status
        server.die(1, 2, frame=1000)
        server.die(1, 3, frame=1010)
        clock.now += 0.5
        events = feed.poll()
        assert reader.released == [], feed.status
        assert [(e.kind, e.name, e.other) for e in events if e.kind == "kill"] == [
            ("kill", "Mako", "Hex"), ("kill", "Mako", "Ivy")]
        assert sorted(e.name for e in events if e.kind == "death") == ["Hex", "Ivy"]
        assert real.bulk_reads == 2
        # and it gives the same rows as the slot-by-slot read
        assert kfm.KillFeedMemory._read_slots(real) == kfm.KillFeedMemory._read_slots(server.mem)
    finally:
        real.close()


def test_bulk_250_slot_read_uses_one_bulk_call(clock):
    class BulkMem:
        def __init__(self, cap=250):
            self.cap = cap
            self.bulk = bytearray(cap * fbm.SLOT_STRIDE)
            self.small = {}
            self.bulk_calls = 0
            self.read_calls = 0

        def u32(self, addr, val):
            self.small[addr] = struct.pack("<I", val & 0xFFFFFFFF)

        def read(self, addr, size):
            self.read_calls += 1
            return self.small.get(addr, b"\0" * size)[:size]

        def read_bulk(self, addr, size):
            self.bulk_calls += 1
            assert addr == BASE and size == self.cap * fbm.SLOT_STRIDE
            return memoryview(self.bulk)

    bm = BulkMem(250)
    bm.u32(fbm.ROUND_OVER_FLAG, 0)
    bm.u32(fbm.CAPACITY_VA, 250)
    bm.u32(fbm.SLOTPTR_VA, BASE)
    for i in (1, 64, 249):
        off = i * fbm.SLOT_STRIDE
        struct.pack_into("<I", bm.bulk, off + fbm.ENTITY_OFFSET, ENTITIES + i * 0x1000)
        bm.bulk[off + fbm.ACTIVE_OFFSET] = 1
        bm.bulk[off + fbm.NAME_OFFSET:off + fbm.NAME_OFFSET + 10] = f"P{i:03d}".encode().ljust(10, b"\0")
        struct.pack_into("<i", bm.bulk, off + kfm.KILLS_OFFSET, i)
        struct.pack_into("<i", bm.bulk, off + kfm.DEATHS_OFFSET, 2)
    rows = kfm.KillFeedMemory._read_slots(bm)
    assert bm.bulk_calls == 1 and bm.read_calls == 2
    assert sorted(rows) == [1, 64, 249]
    assert rows[249].name == "P249" and rows[249].kills == 249
