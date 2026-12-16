"""Chat, joins / leaves and map changes from the server's own memory (Dale,
2026-12-09: "Let's do this, for joiners and leavers. And the map list.").

The 5 s admin poll stays the source of truth for every list.  When WolfRAT
runs on the server's PC this module reads, read-only, three things the server
keeps in memory, about ten times a second:

* the chat the admin command ``CHAT GET`` returns.  The same block, read the
  same way, turned into exactly the tuple ``admin_commands.parse_chat`` gives,
  and fed into ``ServerManager._apply_chat`` - so own-line claims, the overlap
  dedup, raw chat for votes and every chat tab work as before, only within a
  tenth of a second instead of up to 5 s.  While this feed is live the poll's
  ``CHAT GET`` is not sent (and a late reply is ignored), so a line never
  arrives twice.
* the player slots (active flag + name): a slot that fills, empties or changes
  name asks for the admin ``PLAYER LIST`` at once, so the players tab, welcome
  lines, bans on join, auto-balance, Keep Stats and the web admin see a joiner
  or leaver within about a second, with no change to their own logic.
* the loaded map's file name and the round-over latch: a new map, or the latch
  coming down, asks for the ``MISSION LIST`` (plus game state and settings)
  at once.

Nothing here writes to the server: the process is opened with read and query
rights only (``weather.ProcessMemory(writable=False)`` through jo_players).
When the server is on another PC, or a read fails, everything falls back to
the 5 s poll by itself, with one line in the wire log.

Addresses and how each was checked: WolfRAT vault, Systems/Memory Map.md
("Chat block, joins/leaves, map change - 2026-12-09").
"""

from __future__ import annotations

import struct
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from wolfrat import jo_players, weather, wire_text
from wolfrat.admin_commands import parse_chat

# ---- the chat block CHAT GET walks -----------------------------------------
CHAT_BLOCK_VA = 0x00B3FE3C          # slot 0 = the newest line
CHAT_SLOT_SIZE = 0x80
CHAT_SLOTS = 40
CHAT_BLOCK_SIZE = CHAT_SLOT_SIZE * CHAT_SLOTS
# Proof the running exe's CHAT GET walks exactly this block (the code bytes
# holding the block's two ends).  Checked once per process before anything
# is read; another build is never read.
CHAT_FINGERPRINT = (
    (0x00404B11, bytes.fromhex("bebc11b400")),
    (0x00404B95, bytes.fromhex("81ee8000000081fe3cfeb300")),
)
TORN_RETRIES = 3                    # disagreeing double reads before a tick is skipped
TORN_GAP = 0.002                    # seconds between the two reads of one snapshot

# ---- timing ------------------------------------------------------------------
TICK = 0.1                          # chat read
SLOW_EVERY = 3                      # slots + map every 3rd tick (~3.3 a second)
CHAT_HEARTBEAT = 5.0                # an unchanged chat is still handed on this often
LIVE_GRACE = 2.0                    # chat counts as live this long after a good read
ROSTER_MIN_GAP = 1.0                # at most one joins/leaves refresh a second
MAP_SETTLE = 10.0                   # after a map change, joins/leaves wait for the poll
IDLE_SLEEP = 0.5                    # not connected / no process


def build_chat_payload(block: bytes) -> bytes:
    """What CAdminServer_HandleChatCommand writes into its reply for this
    block: from the oldest slot (39) down to the newest (0), every slot whose
    string is not empty, followed by CRLF.  The string is read like strlen
    does, from the slot's first byte up to the first NUL in the block."""
    out = bytearray()
    for index in range(CHAT_SLOTS - 1, -1, -1):
        start = index * CHAT_SLOT_SIZE
        end = block.find(b"\x00", start)
        if end < 0:
            end = len(block)
        if end > start:
            out += block[start:end]
            out += b"\r\n"
    return bytes(out)


def chat_lines(block: bytes) -> tuple:
    """The tuple ``parse_chat`` gives for the CHAT GET reply of this block
    (the admin session decodes the reply one byte a character, Latin-1:
    wire_text.from_wire; both must stay the same for the own-line check)."""
    return parse_chat(wire_text.from_wire(build_chat_payload(block)), 0)


def read_chat_snapshot(mem, sleep: Callable[[float], None] = time.sleep,
                       address: int = CHAT_BLOCK_VA) -> Optional[tuple]:
    """One stable read of the chat block, or None when the game kept moving
    it under us (``TORN_RETRIES`` double reads that disagreed).

    The game adds a line in one go on its own thread (shift every slot up,
    clear, write the new wrapped lines), which takes microseconds; two reads
    ``TORN_GAP`` apart that agree byte for byte were not taken in the middle
    of one."""
    for _ in range(TORN_RETRIES):
        first = bytes(mem.read(address, CHAT_BLOCK_SIZE))
        sleep(TORN_GAP)
        second = bytes(mem.read(address, CHAT_BLOCK_SIZE))
        if first == second:
            return chat_lines(first)
    return None


def chat_code_matches(mem) -> bool:
    """True when the process's CHAT GET handler walks CHAT_BLOCK_VA."""
    try:
        return all(bytes(mem.read(va, len(want))) == want for va, want in CHAT_FINGERPRINT)
    except Exception:
        return False


def read_roster(mem) -> frozenset:
    """{(slot, name)} for every active slot but the host's (slot 0), the way
    jo_players reads them."""
    capacity = struct.unpack("<I", mem.read(jo_players.CAPACITY_VA, 4))[0]
    base = struct.unpack("<I", mem.read(jo_players.SLOTPTR_VA, 4))[0]
    if not base or not 0 < capacity <= jo_players.MAX_CAPACITY:
        raise ValueError("no slot table")
    found = set()
    head_size = jo_players.NAME_OFFSET + jo_players.NAME_LEN
    for index in range(1, capacity):
        head = mem.read(base + index * jo_players.SLOT_STRIDE, head_size)
        if not head[jo_players.SLOT_USED_OFFSET]:
            continue
        name = head[jo_players.NAME_OFFSET:head_size].split(b"\0", 1)[0].decode("latin-1", "replace")
        found.add((index, name))
    return frozenset(found)


def read_map(mem) -> tuple:
    """(map file name or None, round over?) - weather.WeatherController.loaded_map
    without the weather fingerprint step."""
    raw = bytes(mem.read(weather.Addr.MAP_FILE_NAME, 32)).split(b"\x00")[0]
    try:
        name = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        name = ""
    plausible = "." in name and name.isprintable()
    latch = struct.unpack("<I", mem.read(weather.Addr.ROUND_OVER, 4))[0]
    return (name if plausible else None), latch != 0


@dataclass
class _MapSeen:
    name: Optional[str] = None
    over: Optional[bool] = None


class MapWatch:
    """Says when the server has gone to another map: the file name changed, or
    the round-over latch came down (it comes down once the new map is
    running).  The first look only remembers."""

    def __init__(self) -> None:
        self._seen: Optional[_MapSeen] = None

    def reset(self) -> None:
        self._seen = None

    def update(self, name: Optional[str], over: bool) -> Optional[str]:
        """The reason for a refresh ("map", "started") or None."""
        if self._seen is None:
            self._seen = _MapSeen(name, over)
            return None
        why = None
        if name and self._seen.name and name != self._seen.name:
            why = "map"
        elif self._seen.over and not over:
            why = "started"
        if name:
            self._seen.name = name
        self._seen.over = over
        return why


class RosterWatch:
    """Says when a slot filled, emptied or changed name.  The first look only
    remembers."""

    def __init__(self) -> None:
        self._seen: Optional[frozenset] = None

    def reset(self) -> None:
        self._seen = None

    def update(self, roster: frozenset) -> Optional[tuple]:
        """(joined names, left names) when something changed, else None."""
        if self._seen is None:
            self._seen = roster
            return None
        if roster == self._seen:
            return None
        joined = sorted(name for _slot, name in roster - self._seen)
        left = sorted(name for _slot, name in self._seen - roster)
        self._seen = roster
        return joined, left


class Coalescer:
    """At most one refresh in flight, at most one waiting, and no two started
    closer than ``min_gap`` seconds.  ``want()`` from the feed; ``tick()`` on
    every feed tick starts the waiting one when it may."""

    def __init__(self, start: Callable[[], object], clock: Callable[[], float],
                 min_gap: float = ROSTER_MIN_GAP) -> None:
        self._start = start
        self._clock = clock
        self._min_gap = min_gap
        self._in_flight = None          # Future-like of the refresh running now
        self._waiting = False
        self._last = -1e9
        self.started = 0                # refreshes started (tests, log)

    def want(self) -> None:
        self._waiting = True
        self.tick()

    def tick(self) -> None:
        if not self._waiting:
            return
        running = self._in_flight
        if running is not None and not running.done():
            return
        now = self._clock()
        if now - self._last < self._min_gap:
            return
        self._waiting = False
        self._last = now
        self.started += 1
        try:
            self._in_flight = self._start()
        except Exception:
            self._in_flight = None

    def clear(self) -> None:
        self._waiting = False


class MemoryFeed:
    """The reader thread.  ``server`` is the ServerManager; ``reader`` a
    jo_players.LocalServerPlayers of its own (attach, CHECK_SECONDS re-match
    to the admin connection, read-only handle)."""

    def __init__(self, server, reader=None, log: Callable[[str], None] = lambda _m: None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._server = server
        self._reader = reader if reader is not None else jo_players.LocalServerPlayers()
        self._log = log
        self._clock = clock
        self._sleep = sleep
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pid = None
        self._checked_pid = None        # process whose CHAT GET code was checked
        self._live = False
        self._why_not = ""
        self._said_why: set = set()     # reasons already logged since it last worked
        self._ticks = 0
        self._map = MapWatch()
        self._roster = RosterWatch()
        self._players = Coalescer(self._refresh_players, clock)
        self._settle_until = 0.0
        self.last_chat_cost = 0.0
        self.status = "Not started."

    # ---- life --------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wolfrat-memory-feed", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._thread = None
        self._go_offline("WolfRAT is closing.", quiet=True)

    @property
    def live(self) -> bool:
        return self._live

    def _run(self) -> None:
        while not self._stop.is_set():
            started = self._clock()
            try:
                busy = self.step()
            except Exception as exc:                     # never let the thread die
                self._go_offline(f"memory feed error: {exc}")
                busy = False
            spent = self._clock() - started
            self._stop.wait(max(0.0, (TICK if busy else IDLE_SLEEP) - spent))

    # ---- one tick (tests drive this directly) ---------------------------------
    def step(self) -> bool:
        """One read.  True while the memory is being read (next tick soon)."""
        server = self._server
        if not server.is_connected:
            self._go_offline("Not connected.", quiet=not self._live)
            return False
        # Before the handle is taken: if WolfRAT switches server while this
        # read is on its way, the server manager refuses these lines (they
        # are the old server's chat; review-1215 verify N-S1).
        epoch = getattr(server, "chat_epoch", None)
        mem = self._reader.handle()
        if mem is None:
            self._go_offline(self._reader.status or "No server process on this PC.")
            return False
        pid = getattr(self._reader, "pid", None)
        if pid != self._pid:
            self._pid = pid
            self._map.reset()
            self._roster.reset()
        if self._checked_pid != pid:
            if not chat_code_matches(mem):
                self._reader.release("not the Joint Ops build these addresses are for")
                self._go_offline("the server exe is not the build WolfRAT's chat read was checked "
                                 "against (CHAT GET code differs)")
                return False
            self._checked_pid = pid
        self._ticks += 1
        began = time.perf_counter()
        try:
            lines = read_chat_snapshot(mem, self._sleep)
        except Exception as exc:
            self._reader.release(f"Lost the server process ({exc}).")
            self._checked_pid = None
            self._go_offline(f"could not read the chat block ({exc})")
            return False
        self.last_chat_cost = time.perf_counter() - began
        if lines is not None:
            taken = (server.apply_memory_chat(lines) if epoch is None
                     else server.apply_memory_chat(lines, epoch=epoch))
            if taken:
                if not self._live:
                    self._live = True
                    self._said_why = set()
                    self.status = f"Reading chat, joins/leaves and map changes from the server's memory (process {pid})."
                    self._log(f"[MEMFEED] {self.status}")
            else:
                self._go_offline("Not connected.", quiet=not self._live)
                return False
        if self._ticks % SLOW_EVERY == 0:
            self._slow(mem)
        self._players.tick()
        return True

    def _slow(self, mem) -> None:
        now = self._clock()
        try:
            name, over = read_map(mem)
            roster = read_roster(mem)
        except Exception as exc:
            self._reader.release(f"Lost the server process ({exc}).")
            self._checked_pid = None
            self._go_offline(f"could not read the slot table ({exc})")
            return
        why = self._map.update(name, over)
        if why is not None:
            self._settle_until = now + MAP_SETTLE
            self._players.clear()
            self._log(f"[MEMFEED] map change seen in memory ({why}: {name}) - map list asked for now")
            self._refresh_map()
        change = self._roster.update(roster)
        if over or now < self._settle_until:
            # Round over / map loading: every slot can flicker.  The 5 s poll
            # sees the settled list; no refresh storm.
            return
        if change is not None:
            joined, left = change
            self._log("[MEMFEED] players changed in memory"
                      + (f", joined: {', '.join(joined)}" if joined else "")
                      + (f", left: {', '.join(left)}" if left else "")
                      + " - player list asked for now")
            self._players.want()

    # ---- refreshes (the admin port, same commands the poll sends) -------------
    def _refresh_players(self):
        return self._server.memory_refresh_players()

    def _refresh_map(self) -> None:
        try:
            self._server.memory_refresh_map()
        except Exception:
            pass

    def _go_offline(self, why: str, quiet: bool = False) -> None:
        if self._live:
            self._live = False
            try:
                self._server.memory_chat_lost()
            except Exception:
                pass
            if not quiet:
                self._log(f"[MEMFEED] server memory not readable ({why}) - back to the 5 s admin poll")
            self._said_why = {why}
        elif not quiet and why not in self._said_why:
            # Each reason once while it cannot start (WolfRAT on another PC, ...).
            # Only the first reason was ever said: a later, different one (the
            # exe check failing after a server update) went unseen (review
            # 2026-12-15, Server 56).  A handful at most: the set is cleared
            # when the memory read works again.
            if len(self._said_why) < 8:
                self._log(f"[MEMFEED] not reading the server's memory ({why}) - the 5 s admin "
                          "poll is used")
            self._said_why.add(why)
        if not quiet:
            self._why_not = why
        self.status = why
        # The map seen last is kept (same process): a map change while the
        # admin connection was down is still noticed.  A new process resets it.
        self._roster.reset()
        self._players.clear()


__all__ = [
    "MemoryFeed", "MapWatch", "RosterWatch", "Coalescer", "build_chat_payload",
    "chat_lines", "read_chat_snapshot", "chat_code_matches", "read_roster", "read_map",
]
