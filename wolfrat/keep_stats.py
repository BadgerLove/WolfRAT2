"""Save a player's round stats when they leave, and give them back when they
rejoin (OscarMike's request, Dale 2026-11-04).

Joint Ops wipes a player's slot the moment they go and again when they join
(Server_HandlePlayerDisconnect @0x51B5C0, server_PlayerAdd), so there is nothing
to read afterwards.  WolfRAT reads every player's counters once a second, keeps
the last copy when a player goes, and adds it to their new slot when that name is
back in the match.  Saved stats end with the round: the server's round-over latch
goes up at every round end and down at the next map's start.

What is written and why (kong.c):
- The counters are dwords 1-42 of the stats record at slot+72
  (CPlayerStats_AccumulateFields @0x52C390).  Dword 0 is the entity pointer and
  dwords 46-64 are buffers: never touched.  Dword 35 is not a count (set to 1 at
  join by CPlayerStats_InitWeaponTracking, assigned by event 34): left alone.
- King of the Hill's score lives outside the record, at slot+94380 (the third
  argument of ScoreRules_GetPrimaryScoreField @0x52C850).
- Team scores have their own records, fed when the kill happens (GameEvent_ProcessScoring,
  kong.c 288427 + 288431), so a player's stats coming back does not count twice.
- Server_CheckPlayerViolations @0x51ABD0 punts over the friendly-kill limit or at
  more than 9 suicides, so stats over either are from a punt: not saved, or the
  player would be punted again straight away.
- Server_ChangeEntityTeam @0x518D70 (kong.c 268277) zeroes the record
  (CPlayerStats_ResetAllArrays on slot+72) but not the hill score.  Every way of
  changing side goes through it: JO's own auto-balance (kong.c 39041 / 39048),
  WolfRAT's balancing and Swap, a player picking the other team.
- Keep stats on team change (Dale 2026-12-10, for tournaments): a slot whose team
  byte changed since the last look and whose counts went down gets the counters
  it had a second ago put back (the hill score is left alone, the game kept it).
  A wipe with no team change is an admin's Zero Score and stays.
- Back while the old copy hangs (Dale 2026-12-11): a hung player's slot stays until the
  server's receive timeout, 120 s (CNapiNetwork_Init @0x4CA4A0; OpenNova docs
  net/novaworld-net-re.md, the receive reap), and server_PlayerAdd (kong.c 271507) gives
  the rejoin a second slot with the same name.  The admin port cannot drop the old one:
  PLAYER PUNT only sends the player's game a leave message (kong.c 39025 ->
  Server_SendValidatedChatToPlayer @0x50A210, channel 33), which a hung game never reads.
  So when a newer slot with the same name AND the same IP (netplayer+196, as jo_players)
  is in the match, the old slot's counters and hill score are moved onto it and the old
  slot is zeroed.  Different IPs = different people: never touched.
- A rejoining player can pick a team just after the stats go back, so for a while
  after a restore a wipe that comes with a team change is undone even with Keep
  stats on team change unticked (the guard below).

Addresses and how each was found: WolfRAT vault, Systems/Memory Map.md.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass, replace
from typing import Callable, Optional

from wolfrat.jo_players import (CAPACITY_VA, IP_OFFSET, MAX_CAPACITY, NAME_LEN, NAME_OFFSET, NETPLAYER_OFFSET,
                                SLOT_STRIDE, SLOTPTR_VA)
from wolfrat.map_weapons import ROUND_OVER_FLAG
from wolfrat.put_back import PutBack, PutBackNotes

FRIENDLY_KILL_LIMIT_VA = 0x24D2244      # numallowablefriendlykills, negative = no limit
SUICIDE_LIMIT = 9

ACTIVE_OFFSET, LOCAL_OFFSET = 4, 5
STATE_OFFSET = 32
IN_MATCH = (6, 7)                       # the scoreboard's own test (slot state 6/7)
COUNTERS_OFFSET = 72 + 4                # stats record dword 1
COUNTER_COUNT = 42
TEAM_OFFSET = 416
HEAD_SIZE = TEAM_OFFSET + 1
HILL_OFFSET = 94380
JOINED_OFFSET = 94384                   # GetTickCount at server_PlayerAdd: a new value = a new player

# Raw field number -> place in the counters tuple is number - 1.
FRIENDLY_KILLS, KILLS, SUICIDES, DEATHS, POINTS, NOT_A_COUNT = 4, 5, 6, 7, 29, 35

TEAM_PICK_SECONDS = 300.0


@dataclass(frozen=True)
class Slot:
    index: int
    address: int
    name: str
    state: int
    team: int
    joined: int
    counters: tuple
    hill: int
    ip: int = 0                          # the network player's IPv4 as read (0 = not known)

    @property
    def key(self) -> tuple:
        return self.index, self.joined

    @property
    def kills(self) -> int:
        return self.counters[KILLS - 1]

    @property
    def deaths(self) -> int:
        return self.counters[DEATHS - 1]


@dataclass(frozen=True)
class Saved:
    counters: tuple
    hill: int
    ip: int = 0                          # the address the player left from (0 = not known)
    key: Optional[tuple] = None          # the slot they were earned in (Slot.key)

    @property
    def kills(self) -> int:
        return self.counters[KILLS - 1]

    @property
    def deaths(self) -> int:
        return self.counters[DEATHS - 1]


@dataclass
class _Guard:
    saved: Saved
    team: int
    until: float


def _has_stats(counters: tuple, hill: int) -> bool:
    return bool(hill) or any(v for i, v in enumerate(counters) if i != NOT_A_COUNT - 1)


def _tally(counters: tuple) -> int:
    """Everything that only ever goes up (points can go down, dword 35 isn't a count)."""
    return sum(v for i, v in enumerate(counters) if i not in (NOT_A_COUNT - 1, POINTS - 1))


class StatsKeeper:
    """Call ``tick(memory)`` about once a second with a writable handle to the server, or None."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 log: Callable[[str], None] = lambda _text: None,
                 restored: Callable[[str, int, int], None] = lambda _n, _k, _d: None):
        self._clock = clock
        self._log = log
        self._restored = restored
        self.enabled = True                      # Restore disconnected stats
        self.keep_on_team_change = True          # Keep stats on team change
        self.hand_over_hung = True               # Back while the old copy hangs
        self.linked = False
        self.watch: Optional[Callable[[list, frozenset], None]] = None   # career.CareerTracker.observe
        # Manual mode (04-players #12): while it is quiet this copy writes nothing into the
        # server (another WolfRAT looks after it, or the owner switched to Manual): it only
        # watches, so the stats box keeps counting.
        self.quiet: Callable[[], bool] = lambda: False
        # Every write that gives numbers back, for the match records (put_back.py).
        self.notes = PutBackNotes()
        self._handle = None
        self._tracked: dict = {}
        self._saved: dict = {}
        self._guards: dict = {}
        self._rebased: set = set()

    # ---- what the panel shows --------------------------------------------------------
    @property
    def active(self) -> bool:
        return self.enabled or self.keep_on_team_change or self.hand_over_hung

    @property
    def tracking(self) -> int:
        return len(self._tracked)

    @property
    def saved(self) -> dict:
        return dict(self._saved)

    def forget(self) -> None:
        self._tracked, self._saved, self._guards = {}, {}, {}

    def forget_saved(self) -> None:
        """Restore disconnected stats unticked: nobody waiting to rejoin is kept."""
        self._saved, self._guards = {}, {}

    # ---- the once-a-second pass ------------------------------------------------------
    def tick(self, mem, reader=None) -> None:
        """``reader`` is a handle that can at least read: all the watcher needs when
        saving is off or the handle isn't writable."""
        try:
            quiet = bool(self.quiet())
        except Exception:
            quiet = False
        if not self.active or quiet:
            self.forget()
            self._watch_only(reader if reader is not None else mem)
            return
        self.linked = mem is not None
        if mem is not self._handle:              # a different server, or the link went
            self.forget()
            self._handle = mem
        if mem is None:
            self._watch_only(reader)
            return
        try:
            over = self._dword(mem, ROUND_OVER_FLAG)
            limit = self._dword(mem, FRIENDLY_KILL_LIMIT_VA)
            live = self._read_slots(mem)
        except Exception:                        # mid map load or the server closed: decide nothing on this
            return
        if over:
            self.forget()
            self._tell_watcher(live, frozenset())
            return
        self._step(mem, live, limit)
        self._tell_watcher(list(self._tracked.values()), frozenset(self._rebased))

    def _watch_only(self, mem) -> None:
        if self.watch is None or mem is None:
            return
        try:
            live = self._read_slots(mem)
        except Exception:
            return
        self._tell_watcher(live, frozenset())

    def _tell_watcher(self, slots: list, rebased: frozenset) -> None:
        if self.watch is None:
            return
        try:
            self.watch(slots, rebased)
        except Exception as exc:                 # the watcher never stops stats being saved
            self._log(f"stats watcher failed: {exc}")

    @staticmethod
    def _dword(mem, address: int) -> int:
        return struct.unpack("<i", mem.read(address, 4))[0]

    def _read_slots(self, mem) -> list:
        capacity = self._dword(mem, CAPACITY_VA)
        base = self._dword(mem, SLOTPTR_VA)
        if not base or not 0 < capacity <= MAX_CAPACITY:
            raise ValueError("no slot table")
        found = []
        for index in range(capacity):
            address = base + index * SLOT_STRIDE
            head = mem.read(address, HEAD_SIZE)
            if not head[ACTIVE_OFFSET] or head[LOCAL_OFFSET]:
                continue
            netplayer = struct.unpack_from("<I", head, NETPLAYER_OFFSET)[0]
            if not netplayer:                    # the host and bots have no network player
                continue
            name = head[NAME_OFFSET:NAME_OFFSET + NAME_LEN].split(b"\0", 1)[0].decode("latin-1", "replace")
            if not name:
                continue
            hill, joined = struct.unpack("<iI", mem.read(address + HILL_OFFSET, 8))
            try:
                ip = struct.unpack("<I", mem.read(netplayer + IP_OFFSET, 4))[0]
            except Exception:                    # no IP = never matched to another slot
                ip = 0
            found.append(Slot(index, address, name, struct.unpack_from("<i", head, STATE_OFFSET)[0],
                              head[TEAM_OFFSET], joined,
                              struct.unpack_from(f"<{COUNTER_COUNT}i", head, COUNTERS_OFFSET), hill, ip))
        return found

    def _step(self, mem, live: list, limit: int) -> None:
        now = self._clock()
        self._rebased = set()
        if not self.enabled:                     # Restore disconnected stats unticked: nobody waits to rejoin
            self._saved.clear()
        by_key = {slot.key: slot for slot in live}
        switched = {key for key, slot in by_key.items()
                    if key in self._tracked and self._tracked[key].team != slot.team}
        if self._everyone_wiped(by_key, switched):
            self._saved.clear()
        for key in list(self._tracked):
            if key not in by_key:
                self._save(self._tracked.pop(key), limit)
                self._guards.pop(key, None)
        if self.hand_over_hung:
            live = self._hand_over_hung(mem, live, limit)
        for slot in live:
            try:
                if slot.key in switched and self.keep_on_team_change:
                    slot = self._keep_through_team_change(mem, slot, self._tracked[slot.key])
                slot = self._check_guard(mem, slot, now)
                saved = self._saved.get(slot.name) if self.enabled else None
                if saved is not None and saved.ip and slot.ip and saved.ip != slot.ip:
                    # 04-players #13: the same name from another address is somebody else;
                    # the score stays kept for the player who left.
                    saved = None
                if saved is not None and slot.state in IN_MATCH:
                    slot = self._put_back_noted(mem, slot, saved, saved.key)
                    self._rebased.add(slot.key)
                    del self._saved[slot.name]
                    self._guards[slot.key] = _Guard(saved, slot.team, now + TEAM_PICK_SECONDS)
                    self._log(f"{slot.name} rejoined: stats back ({slot.kills} kills, {slot.deaths} deaths)")
                    self._restored(slot.name, slot.kills, slot.deaths)
            except Exception as exc:             # try this player again next second
                self._log(f"could not write {slot.name}'s stats: {exc}")
                if slot.key in switched:         # keep the copy from before the switch to try again with
                    continue
            self._tracked[slot.key] = slot

    def _keep_through_team_change(self, mem, slot: Slot, last: Slot) -> Slot:
        """The team byte changed since the last look: if the game wiped the counts with
        it, put back what they had (plus anything scored since the switch)."""
        if not _wiped(last.counters, slot.counters):
            return slot
        slot = self._put_back_noted(mem, slot, Saved(last.counters, 0), slot.key, hill=False)
        self._rebased.add(slot.key)
        self._log(f"{slot.name} changed team: stats kept ({slot.kills} kills, {slot.deaths} deaths)")
        self._restored(slot.name, slot.kills, slot.deaths)
        return slot

    def _hand_over_hung(self, mem, live: list, limit: int) -> list:
        """A player came back while their old slot still hangs: same name, same IP, two
        slots.  Once the newest is in the match, the older ones' scores move onto it."""
        groups: dict = {}
        for slot in live:
            if slot.ip:
                groups.setdefault((slot.name, slot.ip), []).append(slot)
        out = {slot.key: slot for slot in live}
        for (name, _ip), slots in groups.items():
            if len(slots) < 2:
                continue
            first = slots[0].joined
            newest = max(slots, key=lambda s: (s.joined - first + 0x80000000) & 0xFFFFFFFF)
            if newest.state not in IN_MATCH:
                continue
            for old in slots:
                if old is newest or not _has_stats(old.counters, old.hill):
                    continue
                if _over_limit(old.counters, limit):
                    continue                     # the game would punt the new slot for them
                target = out[newest.key]
                try:
                    with self.notes.writing():
                        moved = self._put_back(mem, target, Saved(old.counters, old.hill))
                        try:
                            emptied = self._clear(mem, old)
                        except Exception:
                            self._write(mem, target)     # never leave the score on both
                            raise
                        self.notes.add(_note(target, old.key, old.counters, old.hill))
                except Exception as exc:         # try again next second
                    self._log(f"could not move {name}'s stats from the hung copy: {exc}")
                    continue
                out[newest.key], out[old.key] = moved, emptied
                self._rebased.update((newest.key, old.key))
                self._log(f"{name} came back while the old connection still hangs: "
                          f"stats moved to the new one ({moved.kills} kills, {moved.deaths} deaths)")
                self._restored(name, moved.kills, moved.deaths)
        return [out[slot.key] for slot in live]

    @staticmethod
    def _write(mem, slot: Slot) -> None:
        mem.write(slot.address + COUNTERS_OFFSET, struct.pack(f"<{COUNTER_COUNT}i", *slot.counters))
        mem.write(slot.address + HILL_OFFSET, struct.pack("<i", slot.hill))

    @classmethod
    def _clear(cls, mem, slot: Slot) -> Slot:
        counters = tuple(v if i == NOT_A_COUNT - 1 else 0 for i, v in enumerate(slot.counters))
        emptied = replace(slot, counters=counters, hill=0)
        cls._write(mem, emptied)
        return emptied

    def _everyone_wiped(self, by_key: dict, switched: set = frozenset()) -> bool:
        """A backstop for a new round the latch didn't show: every score still here just went to zero.
        A player who changed team was wiped by the game for that, not by a new round."""
        wiped = False
        for key, last in self._tracked.items():
            slot = by_key.get(key)
            if (slot is None or key in self._guards or key in switched
                    or not _has_stats(last.counters, last.hill)):
                continue
            if _has_stats(slot.counters, slot.hill):
                return False
            wiped = True
        return wiped

    def _save(self, last: Slot, limit: int) -> None:
        if not self.enabled or not _has_stats(last.counters, last.hill):   # Restore disconnected stats unticked
            return
        if _over_limit(last.counters, limit):
            self._log(f"{last.name} left over the friendly-kill or suicide limit: stats not saved")
            return
        self._saved[last.name] = Saved(last.counters, last.hill, last.ip, last.key)
        self._log(f"{last.name} left: saved {last.kills} kills, {last.deaths} deaths")

    def _check_guard(self, mem, slot: Slot, now: float) -> Slot:
        guard = self._guards.get(slot.key)
        if guard is None:
            return slot
        if now >= guard.until:
            del self._guards[slot.key]
            return slot
        if _tally(slot.counters) >= _tally(guard.saved.counters):
            guard.team = slot.team
            return slot
        if slot.team == guard.team:              # no team change: an admin's Zero Score
            del self._guards[slot.key]
            return slot
        guard.team = slot.team
        slot = self._put_back_noted(mem, slot, guard.saved, slot.key, hill=False)   # a team change leaves the hill score alone
        self._rebased.add(slot.key)
        self._log(f"{slot.name} changed team after rejoining: stats back again ({slot.kills} kills, {slot.deaths} deaths)")
        self._restored(slot.name, slot.kills, slot.deaths)
        return slot

    def _put_back_noted(self, mem, slot: Slot, saved: Saved, source: tuple, hill: bool = True) -> Slot:
        """Give the numbers back and leave the match records a note of it (none when it fails)."""
        with self.notes.writing():
            given = self._put_back(mem, slot, saved, hill)
            self.notes.add(_note(slot, source, saved.counters, saved.hill if hill else 0))
        return given

    @staticmethod
    def _put_back(mem, slot: Slot, saved: Saved, hill: bool = True) -> Slot:
        counters = tuple(now if i == NOT_A_COUNT - 1 else now + kept
                         for i, (now, kept) in enumerate(zip(slot.counters, saved.counters)))
        mem.write(slot.address + COUNTERS_OFFSET, struct.pack(f"<{COUNTER_COUNT}i", *counters))
        if not hill:
            return replace(slot, counters=counters)
        total = slot.hill + saved.hill
        mem.write(slot.address + HILL_OFFSET, struct.pack("<i", total))
        return replace(slot, counters=counters, hill=total)


def _note(slot: Slot, source: tuple, counters: tuple, hill: int) -> PutBack:
    """``slot`` as it was before the write."""
    return PutBack("%d:%d" % slot.key, "%d:%d" % source, slot.counters, counters, hill)


def _over_limit(counters: tuple, limit: int) -> bool:
    """Over the friendly-kill or suicide limit: Server_CheckPlayerViolations @0x51ABD0 punts."""
    friendly = counters[FRIENDLY_KILLS - 1]
    return (limit >= 0 and friendly > limit) or counters[SUICIDES - 1] > SUICIDE_LIMIT


def _wiped(before: tuple, after: tuple) -> bool:
    """The record went back to zero between two looks: a count that only goes up went
    down, or (nothing but points so far) the points went to nothing."""
    if _tally(after) < _tally(before):
        return True
    return _tally(before) == 0 and _has_stats(before, 0) and not _has_stats(after, 0)


def waiting_text(reason: str = "") -> str:
    """'Waiting - ...' with the real reason when there is one (04-players #17)."""
    reason = str(reason or "").strip()
    return f"Waiting - {reason}" if reason else "Waiting - needs the server running on this PC."


def status_text(keeper: StatsKeeper, waiting: str = "") -> str:
    if not keeper.active:
        return "Off - a player who leaves and rejoins, or changes team, starts from zero."
    try:
        quiet = bool(keeper.quiet())
    except Exception:
        quiet = False
    if quiet:
        return ("Held - Manual mode: this WolfRAT writes nothing into the server, so no stats "
                "are given back here.")
    if not keeper.linked:
        return waiting_text(waiting)
    saved = keeper.saved
    count = keeper.tracking
    parts = []
    if keeper.enabled:
        parts.append("a player who disconnects gets this round's stats back when they rejoin")
    if keeper.keep_on_team_change:
        parts.append("a player who changes team or is balanced keeps their stats")
    if keeper.hand_over_hung:
        parts.append("a player back while their old connection still hangs gets its score at once")
    text = f"On - {'; '.join(parts)}. Watching {count} player{'' if count == 1 else 's'}."
    if saved:
        names = ", ".join(f"{name} ({s.kills}/{s.deaths})" for name, s in sorted(saved.items()))
        text += f" Waiting to rejoin: {names}."
    return text


__all__ = ["Saved", "Slot", "StatsKeeper", "status_text", "waiting_text"]
