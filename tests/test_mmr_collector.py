"""Match records inside WolfRAT (mmr_collector.py, Dale 2026-12-11).

The round logic itself is tested in test_mmr_core.py (the collector's own tests).  Here: the
reads against a made-up server memory laid out at the module's own offsets, the exe check, the
on / off / Manual mode switch, the one-collector lock and the thread's start and stop.
"""

import ctypes
import os
import sqlite3
import struct
import sys
import time

import pytest

from wolfrat import jo_players, memory_feed, mmr_collector as mc, mmr_core, weather

SLOT_BASE = 0x1000000
ENTITY_BASE = 0x2000000
NETPLAYER_BASE = 0x3000000
AMMO_VA = 0x4000000
PAGE = 0x1000
K, D, XP = (mmr_core.NAMED[c] - 1 for c in ('kills', 'deaths', 'xp'))


class FakeServer:
    """Sparse memory: unknown bytes read as 0, like a fresh slot."""

    def __init__(self, capacity=8, mission="AS-Test.npj", game=0x10010, fingerprint=True):
        self.pages = {}
        self.fail = False
        self.reads = 0
        if fingerprint:
            for va, raw in memory_feed.CHAT_FINGERPRINT:
                self.put(va, raw)
        self.u32(jo_players.CAPACITY_VA, capacity)
        self.u32(jo_players.SLOTPTR_VA, SLOT_BASE)
        self.u32(jo_players.GAME_TYPE_VA, game)
        self.put(mc.MISSION_VA, mission.encode("latin-1") + b"\0")

    def put(self, address, raw):
        for i, byte in enumerate(raw):
            page, off = divmod(address + i, PAGE)
            self.pages.setdefault(page, bytearray(PAGE))[off] = byte

    def u32(self, address, value):
        self.put(address, struct.pack("<I", value))

    def read(self, address, size):
        if self.fail:
            raise weather.WeatherError("Could not read the server's memory (has it closed?).")
        self.reads += 1
        out = bytearray(size)
        for i in range(size):
            page, off = divmod(address + i, PAGE)
            if page in self.pages:
                out[i] = self.pages[page][off]
        return bytes(out)

    # ---- the game's side ---------------------------------------------------------------
    def slot(self, index):
        return SLOT_BASE + index * jo_players.SLOT_STRIDE

    def entity(self, index):
        return ENTITY_BASE + index * 0x1000

    def join(self, index, name, team=1, state=mmr_core.IN_MATCH, joined=5000, ip=b"\x0a\x00\x00\x01",
             pos=(0, 0, 0)):
        slot = self.slot(index)
        self.u32(slot, self.entity(index))
        self.put(slot + mc.ACTIVE, b"\x01")
        self.u32(slot + mc.NETPLAYER, NETPLAYER_BASE + index * 0x400)
        self.u32(slot + mc.STATE, state)
        self.put(slot + mc.NAME, name.encode("latin-1").ljust(mc.NAME_LEN, b"\0"))
        self.put(slot + mc.TEAM, bytes([team]))
        self.put(slot + mc.HILL, struct.pack("<iI", 0, joined))
        self.u32(slot + mc.PING, 40 + index)
        self.put(slot + mc.ALIVE, b"\x01")
        self.put(NETPLAYER_BASE + index * 0x400 + mc.IP, ip)
        entity = self.entity(index)
        self.put(entity + 4, struct.pack("<iii", *(int(v * 65536) for v in pos)))
        self.put(entity + mc.ENT_TEAM, bytes([team]))
        self.put(entity + mc.ENT_HP, struct.pack("<h", 100))

    def counter(self, index, dword, value):
        self.put(self.slot(index) + mc.STATS + 4 * dword, struct.pack("<i", value))

    def die(self, index, killer=None, ammo=0):
        self.put(self.slot(index) + mc.ALIVE, b"\x00")
        attacker = 0 if killer is None else self.entity(killer)
        self.put(self.entity(index) + mc.ENT_ATTACKER, struct.pack("<II", attacker, ammo))

    def over(self, winner=0):
        self.u32(mc.ROUND_OVER_VA, 1)
        self.u32(mc.WINNER_VA, winner)
        self.u32(mc.END_WINNER_VA, winner)


class FakePlayers:
    """Stands in for jo_players.LocalServerPlayers: hands over the fake process."""

    def __init__(self, memory, pid=4321):
        self.memory, self._pid = memory, pid
        self.status = "The server WolfRAT is connected to is not running on this PC."
        self.released = []

    @property
    def pid(self):
        return self._pid if self.memory is not None else None

    def handle(self):
        return self.memory

    def release(self, why):
        self.released.append(why)


def reader_for(server, **kw):
    return mc.Reader(b"salt", players=FakePlayers(server, **kw), port=lambda: 4010)


# ---- the reads ---------------------------------------------------------------------------

def test_frame_reads_the_round_and_the_players():
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    server.join(3, "Bravo", team=2, joined=7000)
    server.counter(3, K, 4)
    server.counter(3, XP, 120)
    reader = reader_for(server)

    frame = reader.frame(100.0)

    assert (frame.server, frame.mission, frame.game, frame.over) == ("4010:4321", "AS-Test.npj", 0x10010, 0)
    assert [(p.slot, p.name, p.team, p.joined, p.ping) for p in frame.players] == [
        (1, "Alpha", 1, 5000, 41), (3, "Bravo", 2, 7000, 43)]
    bravo = frame.players[1]
    assert bravo.counters[K] == 4 and bravo.counters[XP] == 120 and len(bravo.counters) == mmr_core.COUNTERS
    assert bravo.state == mmr_core.IN_MATCH and bravo.key == "3:7000"
    assert bravo.ip == mmr_core.ip_hash(b"\x0a\x00\x00\x01", b"salt") and "10.0.0.1" not in bravo.ip


def test_a_name_of_32_characters_is_cut_at_the_file_ending():
    assert mc.mission_name(b"AS-A-Very-Long-Mission-Name1.npjGARBAGE\0") == "AS-A-Very-Long-Mission-Name1.npj"
    assert mc.mission_name(b"DM-Nuke130.bms\0junk") == "DM-Nuke130.bms"


def test_the_host_slot_bots_and_empty_slots_are_left_out():
    server = FakeServer()
    server.join(0, "Host")
    server.join(1, "Real")
    server.join(2, "Bot")
    server.u32(server.slot(2) + mc.NETPLAYER, 0)             # no network player = a bot
    server.join(4, "Listen")
    server.put(server.slot(4) + mc.LOCAL, b"\x01")

    assert [p.name for p in reader_for(server).frame(1.0).players] == ["Real"]


def test_another_build_of_the_exe_is_never_read():
    server = FakeServer(fingerprint=False)
    server.join(1, "Alpha")
    reader = reader_for(server)
    before = server.reads

    assert reader.frame(1.0) is None
    assert reader.why == mc.NOT_THIS_BUILD
    assert 1 <= server.reads - before <= len(memory_feed.CHAT_FINGERPRINT)     # the check, nothing else
    assert reader.deaths(1.2, 0) == []


def test_no_server_on_this_pc_says_why():
    players = FakePlayers(None)
    reader = mc.Reader(b"salt", players=players, port=lambda: 4010)

    assert reader.frame(1.0) is None
    assert reader.why == players.status


def test_a_failed_read_lets_go_of_the_process_and_comes_back():
    server = FakeServer()
    server.join(1, "Alpha")
    reader = reader_for(server)
    assert reader.frame(1.0) is not None

    server.fail = True
    assert reader.frame(2.0) is None
    assert reader.mem is None and reader._players.released

    server.fail = False
    assert [p.name for p in reader.frame(3.0).players] == ["Alpha"]


def test_a_kill_row_has_killer_victim_distance_and_weapon():
    server = FakeServer()
    server.join(1, "Killer", team=1, pos=(0, 0, 0))
    server.join(2, "Victim", team=2, pos=(30, 40, 0))
    server.put(mc.ADM_DEFS_VA + 7 * mc.ADM_STRIDE + mc.ADM_NAME, b"WPN_M4\0")
    server.u32(server.entity(1) + mc.ENT_WEAPON, 7)
    server.put(AMMO_VA + mc.AMMO_NAME, b"AMMO_556\0")
    server.counter(1, K, 3)
    reader = reader_for(server)
    game = reader.frame(10.0).game
    assert reader.deaths(10.0, game) == []                    # everyone alive: remembered

    server.die(2, killer=1, ammo=AMMO_VA)
    rows = reader.deaths(10.2, game)

    assert len(rows) == 1
    row = rows[0]
    assert (row['how'], row['killer'], row['victim'], row['killer_team'], row['victim_team']) == (
        'kill', 'Killer', 'Victim', 1, 2)
    assert row['t'] == 10.2 and row['distance_m'] == 50.0
    assert row['weapon'] == 'WPN_M4' and row['ammo'] == 'AMMO_556' and row['killer_kills_raw'] == 3
    assert row['killer_hp'] == 100 and row['killer_ping'] == 41 and row['victim_ping'] == 42
    assert reader.deaths(10.4, game) == []                    # told once


def test_suicide_team_kill_and_ai_are_told_apart():
    server = FakeServer()
    server.join(1, "One", team=1)
    server.join(2, "Mate", team=1)
    server.join(3, "Lonely", team=2)
    server.join(4, "Eaten", team=2)
    reader = reader_for(server)
    game = reader.frame(1.0).game
    reader.deaths(1.0, game)

    server.die(2, killer=1)                                   # same team on a team game
    server.die(3, killer=3)                                   # own entity
    croc = ENTITY_BASE + 0x80000
    server.put(croc + mc.ENT_NAME, b"Crocodile\0")
    server.put(server.slot(4) + mc.ALIVE, b"\x00")
    server.put(server.entity(4) + mc.ENT_ATTACKER, struct.pack("<II", croc, 0))
    rows = {row['victim']: row for row in reader.deaths(1.2, game)}

    assert rows['Mate']['how'] == 'teamkill'
    assert rows['Lonely']['how'] == 'suicide'
    assert (rows['Eaten']['how'], rows['Eaten']['killer']) == ('ai', 'Crocodile')


def test_on_a_game_with_no_teams_a_same_team_kill_is_a_kill():
    server = FakeServer(game=0x0)                             # DM: everybody is on team 1
    server.join(1, "One", team=1)
    server.join(2, "Two", team=1)
    reader = reader_for(server)
    game = reader.frame(1.0).game
    reader.deaths(1.0, game)

    server.die(2, killer=1)

    assert reader.deaths(1.2, game)[0]['how'] == 'kill'


def test_a_death_waits_a_second_for_its_killer_then_goes_out_as_died():
    server = FakeServer()
    server.join(1, "Alone")
    reader = reader_for(server)
    game = reader.frame(1.0).game
    reader.deaths(1.0, game)

    server.die(1)                                             # no attacker written yet

    assert reader.deaths(1.2, game) == []
    assert reader.deaths(1.2 + mc.KILL_WAIT, game)[0]['how'] == 'died'


def test_zones_and_team_records_for_the_round_end():
    server = FakeServer()
    chain = 0x5000000
    server.u32(mc.ZONE_CHAIN_VA + 44, chain)
    server.u32(mc.ZONE_CHAIN_VA + 48, chain + 12)
    for i, team in enumerate((1, 2, 2)):
        entry, entity = 0x5100000 + i * 16, 0x5200000 + i * 0x1000
        server.u32(chain + 4 * i, entry)
        server.u32(entry, entity)
        server.put(entity + mc.ZONE_TEAM, bytes([team]))
    server.put(mc.TEAM_RECORDS_VA + mc.TEAM_RECORD_SIZE * 2 + mc.TEAM_SCORE, struct.pack("<i", 77))
    reader = reader_for(server)
    frame = reader.frame(1.0)

    extra = frame.extra()

    assert extra['zones'] == {1: 1, 2: 2} and extra['zones_total'] == 3
    assert extra['team2']['score'][0] == 77 and len(extra['team1']['score']) == 44


def test_extra_fails_as_oserror_so_the_tracker_can_carry_on():
    server = FakeServer()
    reader = reader_for(server)
    frame = reader.frame(1.0)
    server.fail = True

    with pytest.raises(OSError):
        frame.extra()
    assert mmr_core.Tracker._extra(frame) == {}


@pytest.mark.skipif(sys.platform != "win32", reason="the real reader is Windows only")
def test_the_reads_go_through_the_real_windows_reader():
    """Building.md, 'A fake must return what the real thing returns': the wrapper the collector
    reads through, on weather.ProcessMemory opened read-only on this test's own process."""
    block = ctypes.create_string_buffer(struct.pack("<I", 0xC0FFEE42) + b"AS-Real.bms\0" + bytes(48), 64)
    real = weather.ProcessMemory(os.getpid(), writable=False)
    try:
        mem = mc._Mem(real)
        raw = mem.read(ctypes.addressof(block), 64)

        assert isinstance(raw, bytes) and len(raw) == 64 and raw[4] == ord("A")
        assert mem.u32(ctypes.addressof(block)) == 0xC0FFEE42
        assert mc.mission_name(raw[4:]) == "AS-Real.bms"
        assert struct.unpack_from("<I", raw, 0)[0] == 0xC0FFEE42
        with pytest.raises(OSError):
            mem.read(0x10, 4)                                  # not readable: OSError, never WeatherError
    finally:
        real.close()


# ---- the collector --------------------------------------------------------------------------

def collector_for(tmp_path, server, **kw):
    lines = []
    collector = mc.MatchCollector(str(tmp_path), log=lines.append, players=FakePlayers(server), **kw)
    assert collector._open()
    return collector, lines


def play_a_round(collector, server, start=1000.0):
    """Two players, one kill, then the round ends with team 1 the winner."""
    state = {'next_full': 0.0, 'game': 0}
    t = start
    for _ in range(3):
        collector.step(t, state)
        t += 1.0
    server.counter(1, K, 1)
    server.counter(1, XP, 10)
    server.counter(2, D, 1)
    server.die(2, killer=1)
    collector.step(t, state)
    t += 1.0
    collector.step(t, state)
    server.over(winner=1)
    t += 1.0
    collector.step(t, state)
    return t


def test_a_round_ends_up_in_the_database(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    server.join(2, "Bravo", team=2)
    collector, lines = collector_for(tmp_path, server)

    play_a_round(collector, server)
    collector._close()

    db = sqlite3.connect(str(tmp_path / mc.DATABASE_FILE))
    assert db.execute("SELECT mission, mode, winner, end_seen, players_seen, end_reason FROM rounds").fetchall() == [
        ("AS-Test.npj", "AAS", 1, 1, 2, "round_end")]
    assert db.execute("SELECT name_lower, team, kills, deaths, xp FROM round_spans ORDER BY 1").fetchall() == [
        ("alpha", 1, 1, 0, 10), ("bravo", 2, 0, 1, 0)]
    assert db.execute("SELECT how, killer_lower, victim_lower, round_id IS NOT NULL FROM kills").fetchall() == [
        ("kill", "alpha", "bravo", 1)]
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 2
    stored = " ".join(str(v) for row in db.execute("SELECT * FROM player_ips") for v in row)
    assert "10.0.0.1" not in stored                           # an IP is never stored, only its hash
    assert any("round 1 opened" in line for line in lines) and any("round 1 closed" in line for line in lines)


def test_the_status_says_what_it_is_doing(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    server.join(2, "Bravo", team=2)
    collector, _lines = collector_for(tmp_path, server)
    state = {'next_full': 0.0, 'game': 0}

    collector.step(1000.0, state)
    assert collector.status == "Collecting: round on AS-Test.npj, 2 playing. 0 rounds kept so far."

    collector._close()                                        # WolfRAT closed in the round ...
    collector._open()                                         # ... and came back long after it
    play_a_round(collector, server, start=2000.0)
    collector._counted_at = 0.0
    collector.step(2100.0, {'next_full': 0.0, 'game': 0})
    assert collector.status == "Collecting: between rounds. 2 rounds kept so far."
    assert collector._db.execute("SELECT end_reason FROM rounds ORDER BY id").fetchall() == [
        ("collector_stopped",), ("round_end",)]
    collector._close()


def test_closed_and_opened_again_within_the_round_it_carries_on(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    server.counter(1, K, 2)
    collector, _lines = collector_for(tmp_path, server)
    state = {'next_full': 0.0, 'game': 0}
    for t in (1000.0, 1001.0, 1002.0):
        collector.step(t, state)

    collector._close()                                        # a WolfRAT update, say
    lines = []
    again = mc.MatchCollector(str(tmp_path), log=lines.append, players=FakePlayers(server))
    assert again._open()
    server.counter(1, K, 3)
    again.step(1030.0, {'next_full': 0.0, 'game': 0})
    again._close()

    assert any("round 1 carried on after a restart" in line for line in lines)
    db = sqlite3.connect(str(tmp_path / mc.DATABASE_FILE))
    assert db.execute("SELECT COUNT(*) FROM rounds").fetchone()[0] == 1
    assert db.execute("SELECT kills FROM round_spans").fetchall() == [(3,)]     # 2 found on the board + 1 after


def test_the_ratings_are_there_at_once_and_worked_out_again_after_each_round(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    server.join(2, "Bravo", team=2)
    quiet = mc.MatchCollector(str(tmp_path))
    assert quiet.ratings is None and quiet.rating_text("Alpha") is None       # no records open yet

    collector, _lines = collector_for(tmp_path, server)
    first = collector.ratings
    assert first is not None and first.known() == 0
    # not one duel in the records = no ratings to speak of: no "NEW" for everybody, no 950 for
    # the balance (04-players fault 19)
    assert collector.rating_text("Alpha") is None and collector.balance_rating("Alpha") is None
    assert collector.usable_ratings() is None

    collector.step(1000.0, {'next_full': 0.0, 'game': 0})
    seen_joining = collector.ratings
    assert seen_joining is not first                          # two names joined: looked at again (linked names)
    collector.step(1001.0, {'next_full': 0.0, 'game': 0})
    assert collector.ratings is seen_joining                  # nothing new, nothing closed: not worked out again
    first = seen_joining

    play_a_round(collector, server, start=1001.0)

    assert collector.ratings is not first
    assert collector.ratings.duels("Alpha") == 1 and collector.ratings.duels("bravo") == 1
    assert collector.ratings.raw("Alpha") > 1000 > collector.ratings.raw("Bravo")
    assert collector.rating_text("Alpha") == "NEW"            # one duel is nowhere near 100
    collector._close()


def test_history_already_in_the_folder_is_rated_when_wolfrat_starts(tmp_path):
    db = mmr_core.open_db(str(tmp_path / mc.DATABASE_FILE))
    db.execute("INSERT INTO rounds (id, started, mission, game_type) VALUES (1, 0.0, 'TDM-Test.bms', 65536)")
    for killer, victim, n in (("vet", "other", 90), ("other", "vet", 30)):
        db.executemany("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (1, 1.0, 'kill', ?, ?)",
                       [(killer, victim)] * n)
    db.commit()
    db.close()

    collector, _lines = collector_for(tmp_path, FakeServer())

    assert collector.ratings.known() == 2
    assert int(collector.rating_text("Vet")) > 1000 > int(collector.rating_text("Other"))
    assert collector.rating_text("Stranger") == "NEW"
    collector._close()


def test_a_fit_that_fails_keeps_the_last_ratings(tmp_path, monkeypatch):
    collector, lines = collector_for(tmp_path, FakeServer())
    before = collector.ratings

    def broken(duels, before=None, main=None):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(mc.Ratings, "from_duels", staticmethod(broken))
    collector._rate()

    assert collector.ratings is before
    assert any("ratings could not be worked out" in line for line in lines)
    collector._close()


def test_closing_on_an_empty_server_leaves_no_round_behind(tmp_path):
    collector, _lines = collector_for(tmp_path, FakeServer())
    state = {'next_full': 0.0, 'game': 0}
    for t in (1000.0, 1001.0, 1002.0):
        collector.step(t, state)
    assert collector.status == "Collecting: round on AS-Test.npj, 0 playing. 0 rounds kept so far."

    collector._close()

    db = sqlite3.connect(str(tmp_path / mc.DATABASE_FILE))
    assert db.execute("SELECT COUNT(*) FROM rounds").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM meta WHERE key = 'open_round'").fetchone()[0] == 0


def test_unticked_it_reads_nothing_and_says_off(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha")
    collector, _lines = collector_for(tmp_path, server)
    collector.enabled = False
    before = server.reads

    collector.step(1000.0, {'next_full': 0.0, 'game': 0})

    assert server.reads == before
    assert collector.status == "Off: no match records are being kept."
    collector._close()


def test_manual_mode_holds_it_back(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha")
    quiet = [True]
    collector, _lines = collector_for(tmp_path, server, quiet=lambda: quiet[0])
    state = {'next_full': 0.0, 'game': 0}
    before = server.reads

    collector.step(1000.0, state)
    assert server.reads == before and collector.status.startswith("Not collecting: this WolfRAT is in Manual mode")

    quiet[0] = False
    collector.step(1001.0, state)
    assert collector.status.startswith("Collecting:")
    collector._close()


def test_turned_off_in_a_round_the_round_is_closed_not_left_open(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    server.counter(1, K, 2)
    collector, _lines = collector_for(tmp_path, server)
    state = {'next_full': 0.0, 'game': 0}
    for t in (1000.0, 1001.0, 1002.0):
        collector.step(t, state)
    collector.enabled = False

    collector.step(1003.0, state)
    collector.step(1003.0 + mmr_core.GONE_SECONDS + 1, state)

    assert collector._tracker.round is None
    assert collector._reader.mem is None                      # the process was let go
    assert collector._db.execute("SELECT end_reason FROM rounds").fetchall() == [("server_stopped",)]
    collector._close()


def test_with_no_server_it_says_why(tmp_path):
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(None))
    assert collector._open()

    collector.step(1000.0, {'next_full': 0.0, 'game': 0})

    assert collector.status == "Not collecting: The server WolfRAT is connected to is not running on this PC."
    collector._close()


def test_a_second_collector_on_the_same_folder_stands_back(tmp_path):
    first = mc.MatchCollector(str(tmp_path), players=FakePlayers(None))
    second = mc.MatchCollector(str(tmp_path), players=FakePlayers(None))
    assert first._open()
    try:
        assert second._open() is False
        assert second.status == "Another WolfRAT is already keeping the match records in this folder."
    finally:
        second._close()
        first._close()
    assert second._open()                                     # free again once the first has closed
    second._close()


def test_the_salt_is_made_once_and_kept(tmp_path):
    first = mc.load_salt(str(tmp_path))

    assert len(first) == 32 and mc.load_salt(str(tmp_path)) == first


def test_the_thread_starts_collects_and_stops(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(server))

    collector.start()
    deadline = time.time() + 5.0
    while not collector.status.startswith("Collecting:") and time.time() < deadline:
        time.sleep(0.05)
    status = collector.status
    collector.stop()

    assert status.startswith("Collecting: round on AS-Test.npj, 1 playing.")
    assert collector._thread is None and collector._db is None
    db = sqlite3.connect(str(tmp_path / mc.DATABASE_FILE))          # the lock is free and the file whole
    assert db.execute("SELECT COUNT(*) FROM players").fetchone()[0] == 1
