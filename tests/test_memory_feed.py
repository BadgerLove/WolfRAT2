"""Chat, joins/leaves and map changes from the server's memory (memory_feed.py,
Dale 2026-12-09).

The fake memory lays out the chat block the way the game does (slot 0 newest,
every slot shifted up by the number of wrapped lines, continuation lines start
with two spaces; map load clears the block; vault Systems/Memory Map.md) and
the slot table at jo_players' offsets.  One test goes through the real Windows reader
(weather.ProcessMemory) on this test's own process.
"""

import ctypes
import os
import struct
import sys
from concurrent.futures import Future

import pytest

from wolfrat import admin_commands as ac
from wolfrat import jo_players, memory_feed as mf, weather
from wolfrat.admin_commands import AdminOperation
from wolfrat.admin_session import CommandResult
from wolfrat.protocol import ServerManager

SLOT_BASE = 0x1000000


# ---- fakes -----------------------------------------------------------------------

class FakeMemory:
    def __init__(self):
        self.data = bytearray()
        self.blocks = {}                 # address -> bytearray (sparse regions)
        self.fail = False
        self.torn = []                   # queued alternative chat blocks, one per read

    def region(self, address, size):
        for start, buf in self.blocks.items():
            if start <= address and address + size <= start + len(buf):
                return buf, address - start
        buf = bytearray(max(size, 0x10))
        self.blocks[address] = buf
        return buf, 0

    def put(self, address, raw):
        buf, off = self.region(address, len(raw))
        buf[off:off + len(raw)] = raw

    def read(self, address, size):
        if self.fail:
            raise weather.WeatherError("Could not read the server's memory (has it closed?).")
        if address == mf.CHAT_BLOCK_VA and self.torn:
            return bytes(self.torn.pop(0))
        buf, off = self.region(address, size)
        return bytes(buf[off:off + size])


class FakeServerMemory(FakeMemory):
    """Chat block + CHAT GET code + slot table + map name + round-over latch."""

    def __init__(self, capacity=8, map_name="AS-Test.bms", fingerprint=True):
        super().__init__()
        self.blocks[mf.CHAT_BLOCK_VA] = bytearray(mf.CHAT_BLOCK_SIZE)
        if fingerprint:
            for va, raw in mf.CHAT_FINGERPRINT:
                self.put(va, raw)
        self.put(jo_players.CAPACITY_VA, struct.pack("<I", capacity))
        self.put(jo_players.SLOTPTR_VA, struct.pack("<I", SLOT_BASE))
        self.blocks[SLOT_BASE] = bytearray(capacity * jo_players.SLOT_STRIDE)
        self.set_map(map_name)
        self.round_over(False)

    @property
    def chat(self):
        return self.blocks[mf.CHAT_BLOCK_VA]

    def add_chat(self, *wrapped):
        """One message, already word-wrapped into lines (the game's add)."""
        n = len(wrapped)
        block = self.chat
        block[n * 128:] = block[:(40 - n) * 128]
        block[:n * 128] = bytes(n * 128)
        # the first wrapped line is the oldest of the message: the highest slot
        for i, text in enumerate(wrapped):
            slot = n - 1 - i
            raw = text.encode("latin-1")[:119]
            block[slot * 128:slot * 128 + len(raw)] = raw
            block[slot * 128 + 120:slot * 128 + 128] = struct.pack("<II", 0xFFFFFF, 1234)

    def clear_chat(self):
        self.chat[:] = bytes(mf.CHAT_BLOCK_SIZE)

    def set_map(self, name):
        self.put(weather.Addr.MAP_FILE_NAME, name.encode("ascii").ljust(32, b"\0"))

    def round_over(self, over):
        self.put(weather.Addr.ROUND_OVER, struct.pack("<I", 1 if over else 0))

    def join(self, slot, name):
        address = SLOT_BASE + slot * jo_players.SLOT_STRIDE
        self.put(address + 4, b"\x01")
        self.put(address + jo_players.NAME_OFFSET, name.encode("latin-1").ljust(32, b"\0"))

    def leave(self, slot):
        self.put(SLOT_BASE + slot * jo_players.SLOT_STRIDE + 4, b"\x00")


class FakeReader:
    def __init__(self, mem, pid=4242):
        self.mem = mem
        self.pid = pid
        self.status = "ok"
        self.released = []
        self.gone = False

    def handle(self):
        return None if self.gone else self.mem

    def release(self, why):
        self.released.append(why)


class FakeSession:
    def __init__(self):
        self.connected = True
        self.sent = []

    def execute(self, spec, priority=None, coalesce_key=None):
        self.sent.append(spec.operation)
        future = Future()
        return future

    def close(self):
        self.connected = False


def connected_manager():
    manager = ServerManager()
    manager._session = FakeSession()
    # Connected with an empty chat window: from here every line is new (the
    # first window after starting is old chat, review 2026-12-15 pattern 7).
    manager._apply_chat(())
    # These tests are about the feed, not about who speaks: no player list
    # here, so lines from unknown names are not held for one.
    manager.CHAT_HOLD_SECONDS = 0.0
    return manager


def chat_get_reply(lines):
    """What the admin port sends for CHAT GET, decoded the session's way."""
    return "".join(f"{line}\r\n" for line in lines)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_feed(mem=None, manager=None, clock=None):
    mem = mem or FakeServerMemory()
    manager = manager or connected_manager()
    clock = clock or Clock()
    logs = []
    feed = mf.MemoryFeed(manager, reader=FakeReader(mem), log=logs.append,
                         clock=clock, sleep=lambda _s: None)
    return feed, mem, manager, clock, logs


def texts(manager):
    return [m["text"] for m in manager.chat_messages]


# ---- the chat block is turned into exactly what CHAT GET gives --------------------

def test_block_gives_the_chat_get_tuple_oldest_first():
    mem = FakeServerMemory()
    mem.add_chat("Kestrel: hello")
    mem.add_chat("fmj-badgerlove: a long line that the game wrapped", "  into two lines")
    mem.add_chat("[ADMIN] Welcome Kestrel")
    got = mf.chat_lines(bytes(mem.chat))
    want = ac.parse_chat(chat_get_reply([
        "Kestrel: hello",
        "fmj-badgerlove: a long line that the game wrapped",
        "  into two lines",
        "[ADMIN] Welcome Kestrel",
    ]), 0)
    assert got == want
    assert got[2].startswith("  ")                     # continuation kept as CHAT GET has it


def test_empty_block_and_full_block():
    mem = FakeServerMemory()
    assert mf.chat_lines(bytes(mem.chat)) == ()
    for i in range(45):
        mem.add_chat(f"p{i}: line {i}")
    got = mf.chat_lines(bytes(mem.chat))
    assert len(got) == 40
    assert got[0] == "p5: line 5" and got[-1] == "p44: line 44"


def test_non_ascii_bytes_decode_like_the_admin_session():
    mem = FakeServerMemory()
    mem.add_chat("Jos\xe9: ol\xe1")
    # One character a byte, as the admin session reads a CHAT GET reply
    # (wire_text.from_wire, review 2026-12-15 pattern 10): the two must agree
    # for the own-line check.
    from wolfrat.admin_session import RetailAdminSession
    assert mf.chat_lines(bytes(mem.chat)) == ("Jos\xe9: ol\xe1",)
    assert RetailAdminSession._decode_text(b"Jos\xe9: ol\xe1\x00") == "Jos\xe9: ol\xe1"


def test_payload_is_the_handler_s_reply_bytes():
    mem = FakeServerMemory()
    mem.add_chat("a: 1")
    mem.add_chat("b: 2")
    assert mf.build_chat_payload(bytes(mem.chat)) == b"a: 1\r\nb: 2\r\n"


# ---- torn reads ----------------------------------------------------------------------

def test_torn_read_is_not_used():
    mem = FakeServerMemory()
    mem.add_chat("a: 1")
    good = bytes(mem.chat)
    half = bytearray(good)
    half[0:4] = b"a: 9"                              # the game was writing the new line
    mem.torn = [half, good] * mf.TORN_RETRIES
    assert mf.read_chat_snapshot(mem, lambda _s: None) is None


def test_second_try_agrees():
    mem = FakeServerMemory()
    mem.add_chat("a: 1")
    good = bytes(mem.chat)
    mem.torn = [bytes(mf.CHAT_BLOCK_SIZE), good, good, good]
    assert mf.read_chat_snapshot(mem, lambda _s: None) == ("a: 1",)


# ---- through the ServerManager's own chat path -----------------------------------------

def test_lines_arrive_once_as_the_block_shifts():
    feed, mem, manager, clock, _logs = make_feed()
    mem.add_chat("Kestrel: hello")
    feed.step()
    mem.add_chat("Kestrel: !ping")
    feed.step()
    feed.step()                                       # unchanged: nothing new
    for i in range(50):                               # the block fills and keeps shifting
        mem.add_chat(f"p{i}: {i}")
        feed.step()
    assert texts(manager) == ["Kestrel: hello", "Kestrel: !ping"] + [f"p{i}: {i}" for i in range(50)]
    assert feed.live and manager.memory_chat_live


def test_map_load_clear_neither_replays_nor_loses():
    feed, mem, manager, clock, _logs = make_feed()
    mem.add_chat("a: before")
    mem.add_chat("b: before")
    feed.step()
    mem.clear_chat()                                 # Game_StartMission -> Chat_ClearAllChannels
    feed.step()
    mem.add_chat("a: before")                        # same words again on the new map
    feed.step()
    mem.add_chat("c: after")
    feed.step()
    assert texts(manager) == ["a: before", "b: before", "a: before", "c: after"]


def test_own_lines_are_claimed():
    feed, mem, manager, clock, _logs = make_feed()
    manager._remember_own_chat(["Welcome Kestrel"])
    mem.add_chat("Welcome Kestrel")
    mem.add_chat("Kestrel: !ping")
    feed.step()
    own = {m["text"]: m.get("own", False) for m in manager.chat_messages}
    assert own == {"Welcome Kestrel": True, "Kestrel: !ping": False}


def test_raw_chat_hands_each_line_on_once():
    """The raw callback gets NEW lines only (review 2026-12-15 pattern 7: the
    map vote counter used to re-read the whole window every pass and count
    old votes).  The 5 s heartbeat re-applies the window, and hands on
    nothing new."""
    feed, mem, manager, clock, _logs = make_feed()
    raw = []
    manager.set_raw_chat_callback(raw.append)
    mem.add_chat("Kestrel: !1")
    feed.step()
    feed.step()                                       # unchanged within 5 s: not handed on
    assert raw == ["Kestrel: !1"]
    import time as _t
    manager._memory_chat_applied = _t.monotonic() - 6  # 5 s on: the window is applied again
    feed.step()
    assert raw == ["Kestrel: !1"]                     # ... and nothing in it is new
    assert texts(manager) == ["Kestrel: !1"]


# ---- one source at a time ----------------------------------------------------------------

def test_poll_skips_chat_get_while_memory_is_live_and_ignores_a_late_reply():
    feed, mem, manager, clock, _logs = make_feed()
    session = manager._session
    manager._polling = True
    manager._poll_tick(session, manager._connection_generation)
    assert AdminOperation.CHAT_GET in session.sent        # memory not live yet: CHAT GET
    mem.add_chat("a: 1")
    feed.step()
    session.sent.clear()
    manager._poll_tick(session, manager._connection_generation)
    assert AdminOperation.CHAT_GET not in session.sent
    assert session.sent[-1] is AdminOperation.GET_GAMESETTINGS   # still last: the cycle hook
    late = CommandResult(AdminOperation.CHAT_GET, (), True, ("a: 1", "old: stale"))
    manager._apply_result(late, quiet=True)
    assert texts(manager) == ["a: 1"]


def test_fallback_when_memory_cannot_be_read():
    feed, mem, manager, clock, logs = make_feed()
    mem.add_chat("a: 1")
    feed.step()
    assert manager.memory_chat_live
    mem.fail = True
    assert feed.step() is False
    assert not feed.live and not manager.memory_chat_live
    assert any("back to the 5 s admin poll" in line for line in logs)
    session = manager._session
    session.sent.clear()
    manager._polling = True
    manager._poll_tick(session, manager._connection_generation)
    assert AdminOperation.CHAT_GET in session.sent
    # the CHAT GET reply is used again, and continues where memory stopped
    manager._apply_result(CommandResult(AdminOperation.CHAT_GET, (), True, ("a: 1", "b: 2")), quiet=True)
    assert texts(manager) == ["a: 1", "b: 2"]


def test_no_process_logs_once_and_stays_on_the_poll():
    feed, mem, manager, clock, logs = make_feed()
    feed._reader.gone = True
    feed._reader.status = "not on this PC"
    for _ in range(5):
        assert feed.step() is False
    assert not manager.memory_chat_live
    assert len([line for line in logs if "MEMFEED" in line]) == 1


def test_another_exe_is_never_read():
    mem = FakeServerMemory(fingerprint=False)
    feed, mem, manager, clock, logs = make_feed(mem)
    mem.add_chat("a: 1")
    assert feed.step() is False
    assert texts(manager) == [] and not manager.memory_chat_live
    assert feed._reader.released


def test_not_connected_feeds_nothing():
    feed, mem, manager, clock, _logs = make_feed()
    manager._session.connected = False
    mem.add_chat("a: 1")
    assert feed.step() is False
    assert texts(manager) == []


def test_new_server_process_starts_over():
    feed, mem, manager, clock, _logs = make_feed()
    mem.add_chat("a: 1")
    feed.step()
    new = FakeServerMemory()                        # the server restarted: empty chat
    feed._reader.mem, feed._reader.pid = new, 9999
    feed.step()
    new.add_chat("b: 2")
    feed.step()
    assert texts(manager) == ["a: 1", "b: 2"]


# ---- joins and leaves --------------------------------------------------------------------------

def run_slow(feed, clock, seconds=0.1):
    """Three ticks (one slot/map read), the clock moved on."""
    for _ in range(mf.SLOW_EVERY):
        clock.now += seconds / mf.SLOW_EVERY
        feed.step()


def test_join_and_leave_ask_for_the_player_list_once():
    feed, mem, manager, clock, logs = make_feed()
    session = manager._session
    mem.join(1, "Kestrel")
    run_slow(feed, clock)                              # first look only remembers
    assert AdminOperation.PLAYER_LIST not in session.sent
    mem.join(2, "Bob")
    run_slow(feed, clock)
    assert session.sent.count(AdminOperation.PLAYER_LIST) == 1
    # mission list first, as in the poll (first blood, 2026-11-08)
    i = session.sent.index(AdminOperation.PLAYER_LIST)
    assert session.sent[i - 1] is AdminOperation.MISSION_LIST
    assert any("joined: Bob" in line for line in logs)


def test_refreshes_coalesce():
    feed, mem, manager, clock, logs = make_feed()
    session = manager._session
    run_slow(feed, clock)
    for slot in range(1, 7):                           # six joins in quick succession
        mem.join(slot, f"p{slot}")
        run_slow(feed, clock, seconds=0.3)
    # the first refresh is still in flight (its Future never finished): no second
    assert session.sent.count(AdminOperation.PLAYER_LIST) == 1
    feed._players._in_flight.set_result(None)
    clock.now += 2
    feed.step()
    assert session.sent.count(AdminOperation.PLAYER_LIST) == 2   # one more for all the waiting ones
    feed._players._in_flight.set_result(None)
    for _ in range(10):
        clock.now += 2
        feed.step()
    assert session.sent.count(AdminOperation.PLAYER_LIST) == 2


def test_min_gap_between_refreshes():
    clock = Clock()
    started = []

    def start():
        f = Future()
        f.set_result(None)
        started.append(clock.now)
        return f

    c = mf.Coalescer(start, clock, min_gap=1.0)
    c.want()
    clock.now += 0.2
    c.want()
    c.tick()
    assert len(started) == 1
    clock.now += 0.9
    c.tick()
    assert len(started) == 2 and started[1] - started[0] >= 1.0


def test_name_change_in_a_slot_counts():
    feed, mem, manager, clock, _logs = make_feed()
    mem.join(1, "Kestrel")
    run_slow(feed, clock)
    mem.join(1, "Bob")
    run_slow(feed, clock)
    assert manager._session.sent.count(AdminOperation.PLAYER_LIST) == 1


# ---- map changes ---------------------------------------------------------------------------------

def test_map_change_asks_for_the_map_list_at_once_and_no_storm():
    feed, mem, manager, clock, logs = make_feed()
    session = manager._session
    for slot in range(1, 5):
        mem.join(slot, f"p{slot}")
    run_slow(feed, clock)
    session.sent.clear()
    mem.round_over(True)
    run_slow(feed, clock)
    mem.set_map("AS-Next.bms")
    for slot in range(1, 5):                           # every slot flickers while it loads
        mem.leave(slot)
    run_slow(feed, clock)
    assert session.sent[:3] == [AdminOperation.MISSION_LIST, AdminOperation.GET_GAMESTATE,
                                AdminOperation.GET_GAMESETTINGS]
    for slot in range(1, 5):
        mem.join(slot, f"p{slot}")
    run_slow(feed, clock)
    mem.round_over(False)                              # the new map is running
    run_slow(feed, clock)
    assert session.sent.count(AdminOperation.MISSION_LIST) == 2   # name change + start
    assert AdminOperation.PLAYER_LIST not in session.sent         # the poll sees the settled list
    clock.now += mf.MAP_SETTLE + 1
    mem.join(5, "late")
    run_slow(feed, clock)
    assert session.sent.count(AdminOperation.PLAYER_LIST) == 1    # joins count again
    assert any("map change seen in memory" in line for line in logs)


def test_map_watch_first_look_only_remembers():
    w = mf.MapWatch()
    assert w.update("A.bms", False) is None
    assert w.update("A.bms", False) is None
    assert w.update("B.bms", True) == "map"
    assert w.update("B.bms", True) is None
    assert w.update("B.bms", False) == "started"
    assert w.update(None, False) is None             # an unreadable name is not a change


# ---- the real reader -------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="ReadProcessMemory is Windows only")
def test_real_process_reader_on_our_own_process():
    """weather.ProcessMemory, read-only, on a chat block laid out in THIS process."""
    block = (ctypes.c_char * mf.CHAT_BLOCK_SIZE)()
    lines = [b"Kestrel: hello", b"fmj-badgerlove: wrapped first", b"  second"]
    # newest in slot 0
    for slot, raw in enumerate(reversed(lines)):
        ctypes.memmove(ctypes.addressof(block) + slot * 128, raw, len(raw))
    mem = weather.ProcessMemory(os.getpid(), writable=False)
    try:
        got = mf.read_chat_snapshot(mem, address=ctypes.addressof(block))
    finally:
        mem.close()
    assert got == ("Kestrel: hello", "fmj-badgerlove: wrapped first", "  second")


def test_a_later_different_reason_is_said_too():
    """Review 2026-12-15, Server 56: only the first reason it could not start
    was ever logged; a later one (the exe check failing after a server update)
    was never said."""
    feed, mem, manager, clock, logs = make_feed()
    feed._reader.gone = True
    feed._reader.status = "not on this PC"
    for _ in range(3):
        feed.step()
    feed._reader.status = "the server exe is another build"
    for _ in range(3):
        feed.step()
    said = [line for line in logs if "MEMFEED" in line]
    assert len(said) == 2
    assert "not on this PC" in said[0] and "another build" in said[1]
