"""Killing sprees from the server's own memory (Dale, 2026-12-03: "let's do this").

Sprees used to be counted from the admin player list, read once every 5 s.  On a
busy map that is too slow and it miscounts: DM-RedneckChristmas on 3 Dec had 659
deaths in 17 minutes, and 352 of the 625 kills came within 5 s of the killer's own
death.  A list that shows a player with one more death AND more kills can't say
which came first, so the kills were thrown away: 25 real sprees never announced,
20 of 64 "spree ended" lines missing, counts one short, and the lines that did go
out came a few seconds late (tmp/redneck-lag-2026-12-03/delay.py, MMR round 267).

With WolfRAT on the server's PC this reads, read-only, twice a second, what the
server itself keeps for every player slot, and hands back every kill and every
death since the last read IN THE ORDER THEY HAPPENED (the server's frame clock):

* a kill: the slot's enemy-kill counter raw[5] went up (the admin list's Kills
  column).  Matched to the victim whose last attacker is that player, so it carries
  the victim's death clock.  A kill whose victim isn't seen yet (the two can fall
  either side of one read) is held for up to HOLD_SECONDS waiting for it, then goes
  out without a clock.
* a death: the slot's death counter raw[7] went up (the admin list's Deaths column,
  CPlayerStats_GetFieldPlusOne(stats, 6), Kong L38949), so a suicide or a team kill
  ends a spree exactly as the list did.  Its clock is the slot's death clock, and
  its killer the enemy player the death was scored to ("" = suicide, team kill or
  no player).

Counting is the same as first_blood_memory.py (every offset and its source is in
that module's docstring): slot+72 CPlayerStats, slot+0x178CC death clock, entity
+0x178 last attacker, entity+354 team, ROUND_OVER_FLAG.  raw[7] = slot+72+4*7:
CPlayerStats_RecordEvent @0x52C8E0 case 6 ``++this[7]`` (first_blood_memory
docstring; the PLAYER LIST Deaths column reads the same field).

A round end, or most players' counters going down at once (a map change seen
without the latch), gives a ``reset`` event: every streak starts again.  The
round end's carries ``other="round over"`` (the latch), so a listener can tell a
new round (the same map again included) from a Zero Score.  A player who leaves
his slot, or a slot that changes name, gives a ``left`` event (review 2026-12-15,
10 #7: a streak no longer survives leaving and rejoining).
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass
from typing import Callable, Optional

from wolfrat.first_blood_memory import (
    ACTIVE_OFFSET,
    DEATH_CLOCK_OFFSET,
    KILLER_OFFSET,
    STATS_OFFSET,
    TEAM_OFFSET,
    TEAMS,
)
from wolfrat.jo_players import (
    CAPACITY_VA,
    ENTITY_OFFSET,
    GAME_TYPE_VA,
    MAX_CAPACITY,
    NAME_LEN,
    NAME_OFFSET,
    SLOT_STRIDE,
    SLOTPTR_VA,
    LocalServerPlayers,
)
from wolfrat.map_weapons import ROUND_OVER_FLAG
from wolfrat import game_modes

KILLS_OFFSET = STATS_OFFSET + 4 * 5      # raw[5] enemy kills  = the list's Kills
DEATHS_OFFSET = STATS_OFFSET + 4 * 7     # raw[7] deaths       = the list's Deaths
HEAD_SIZE = DEATHS_OFFSET + 4            # entity pointer .. deaths, one read per slot
DEATH_KEEP_SECONDS = 3.0                 # a victim's death waits this long for its killer's counter
HOLD_SECONDS = 1.0                       # a kill waits this long for its victim's death


@dataclass(frozen=True)
class FeedEvent:
    """``kind``: "kill" (``name`` killed ``other``), "death" (``name`` died,
    ``other`` = the enemy player who killed them, "" = none), "reset" (round
    over / new map: every streak starts again; ``other`` "round over" = the
    round-end latch), or "left" (``name`` is no longer in his slot)."""
    kind: str
    name: str = ""
    other: str = ""
    clock: Optional[int] = None          # server frame, None = not known
    slot: int = -1


@dataclass(frozen=True)
class _Row:
    name: str
    entity: int
    kills: int
    deaths: int
    died_at: int


@dataclass
class _Death:
    clock: int
    killer: int                          # the killer's slot
    killer_name: str
    victim: str
    seen: float


@dataclass
class _Held:
    slot: int
    name: str
    seen: float


def _u32(mem, address: int) -> int:
    return struct.unpack("<I", mem.read(address, 4))[0]


class KillFeedMemory:
    """``poll()`` -> the kills and deaths since the last poll, in the order they
    happened ([] = none), or None when the server's memory can't be read (WolfRAT
    on another PC, a read failed): then the player list counts the sprees."""

    def __init__(self, reader=None, clock: Callable[[], float] = time.monotonic,
                 timer: Callable[[], float] = time.perf_counter):
        self._reader = reader if reader is not None else LocalServerPlayers()
        self._clock = clock
        self._timer = timer
        self._seen: dict = {}            # slot -> _Row at the last poll
        self._deaths: dict = {}          # victim slot -> _Death, waiting for the killer's counter
        self._killed_by: dict = {}       # victim slot -> (killer name, seen) for the death event
        self._held: list = []            # kills waiting for their victim's death
        # King of the Hill (two teams, Dale 2026-12-15; the engine scores a kill on your own
        # side as an enemy kill there): killer slot -> [seen times] of team kills not yet
        # taken back out of that killer's counter.
        self._teamkills: dict = {}
        self._counting = False
        self._new_map = False
        self._round_over = False
        self._pid = None
        # {name lower: (kills, deaths)} at the last good read, kept when a read
        # fails: the player list carries on from these numbers (10 #6).
        self.last_counts: dict = {}
        self.last_cost = 0.0
        self.status = "Not started."

    # ---- control ---------------------------------------------------------------------
    def start(self, new_map: bool = False) -> None:
        self._seen, self._deaths, self._killed_by, self._held = {}, {}, {}, []
        self._teamkills = {}
        self._counting = False
        self._new_map = new_map

    def stop(self) -> None:
        self.start()
        try:
            self._reader.release("Killing sprees are off.")
        except Exception:
            pass
        self._pid = None

    def restored(self, name: str, kills: int, deaths: Optional[int] = None) -> None:
        """Keep Stats just wrote ``name``'s old score back: count from there."""
        name = name.strip()
        for slot, row in list(self._seen.items()):
            if row.name.strip() == name:
                self._seen[slot] = _Row(row.name, row.entity, kills,
                                        row.deaths if deaths is None else deaths, row.died_at)

    def poll(self, skip: Callable[[str], bool] = lambda _name: False) -> Optional[list]:
        mem = self._reader.handle()
        if mem is None:
            self.status = self._reader.status
            return None
        pid = getattr(self._reader, "pid", None)
        if pid != self._pid:
            if self._pid is not None:
                self.start()
            self._pid = pid
        new_map = self._new_map
        started = self._timer()
        try:
            events = self._step(mem, skip)
        except Exception as exc:
            self.status = f"Could not read the server's memory ({exc})."
            self._reader.release(self.status)
            self._pid = None
            self.start(new_map)
            return None
        finally:
            self.last_cost = self._timer() - started
        self.status = f"Reading kills from the server's memory (process {pid})."
        return events

    @property
    def round_over(self) -> bool:
        """The round-end latch was up at the last read (between rounds)."""
        return self._round_over

    # ---- one poll --------------------------------------------------------------------
    def _step(self, mem, skip) -> list:
        if _u32(mem, ROUND_OVER_FLAG):
            # Round over: nothing counts until the next map runs, and it starts every
            # counter at 0 (Game_StartMission zeroes the stats, then drops the latch).
            first = not self._round_over
            self._round_over = True
            self._seen, self._deaths, self._killed_by, self._held = {}, {}, {}, []
            self._counting, self._new_map = False, True
            self.last_counts = {}
            return [FeedEvent("reset", other="round over")] if first else []
        self._round_over = False
        rows = self._read_slots(mem)
        self.last_counts = {r.name.strip().lower(): (r.kills, r.deaths) for r in rows.values()}
        now = self._clock()
        if not self._counting:
            self._counting = True
            if self._new_map:
                self._seen = {slot: _Row(r.name, r.entity, 0, 0, r.died_at) for slot, r in rows.items()}
            else:
                self._seen = dict(rows)
            self._new_map = False
        before, self._seen = self._seen, rows
        events = []
        for slot, last in before.items():
            row = rows.get(slot)
            if row is None or row.name != last.name:
                events.append(FeedEvent("left", last.name.strip(), slot=slot))
        if self._counters_reset(rows, before):
            events.append(FeedEvent("reset"))
            self._deaths, self._killed_by, self._held = {}, {}, []
            return events                         # count on from these numbers
        self._note_deaths(mem, rows, before, now)

        # kills: counters that went up, matched to the victims they killed
        for slot, row in rows.items():
            last = before.get(slot)
            if last is None or last.name != row.name:
                continue                          # someone new in this slot: count from what they have
            gained = row.kills - last.kills
            if gained <= 0 or skip(row.name.strip()):
                continue
            for _ in range(gained):
                self._held.append(_Held(slot, row.name.strip(), now))
        still = []
        for held in self._held:
            if held.slot not in rows or rows[held.slot].name.strip() != held.name:
                continue                          # the killer left: nobody's streak
            mine = sorted(((v, d) for v, d in self._deaths.items() if d.killer == held.slot),
                          key=lambda item: item[1].clock)
            if mine:
                victim, death = mine[0]
                del self._deaths[victim]
                events.append(FeedEvent("kill", held.name, death.victim.strip(), death.clock, held.slot))
            elif self._teamkills.get(held.slot):
                self._teamkills[held.slot].pop(0)  # a KOTH team kill the counter took as a kill
            elif now - held.seen >= HOLD_SECONDS:
                events.append(FeedEvent("kill", held.name, "", None, held.slot))
            else:
                still.append(held)
        self._held = still

        # deaths: counters that went up (suicides and team kills too, as the list)
        for slot, row in rows.items():
            last = before.get(slot)
            if last is None or last.name != row.name:
                continue
            gained = row.deaths - last.deaths
            if gained <= 0 or skip(row.name.strip()):
                continue
            killer = ""
            found = self._killed_by.pop(slot, None)
            if found and now - found[1] <= DEATH_KEEP_SECONDS:
                killer = found[0]
            clock = row.died_at or None
            for _ in range(gained):
                events.append(FeedEvent("death", row.name.strip(), killer, clock, slot))

        self._deaths = {v: d for v, d in self._deaths.items()
                        if now - d.seen < DEATH_KEEP_SECONDS and v in rows}
        self._killed_by = {v: k for v, k in self._killed_by.items()
                           if now - k[1] <= DEATH_KEEP_SECONDS and v in rows}
        self._teamkills = {k: [t for t in seen if now - t < DEATH_KEEP_SECONDS]
                           for k, seen in self._teamkills.items() if k in rows}
        self._teamkills = {k: seen for k, seen in self._teamkills.items() if seen}
        # In the order they happened; a kill and a death on the same frame: the kill
        # first.  A death with no clock (the slot's clock is back to 0: respawned or
        # revived since) goes FIRST: that player is alive again, so a kill of theirs
        # in the same read came after it.  A kill with no clock (no victim seen)
        # goes last.
        def order(e):
            if e.clock is None:
                return (0 if e.kind == "death" else 2, 0, 0, e.slot)
            return (1, e.clock, e.kind != "kill", e.slot)
        events.sort(key=order)
        return events

    @staticmethod
    def _counters_reset(rows: dict, before: dict) -> bool:
        """Most players who had a score now have less of both: a new map (or a
        Zero Score) the latch didn't show.  Count on from the new numbers."""
        had = lower = 0
        for slot, row in rows.items():
            last = before.get(slot)
            if last is None or last.name != row.name or last.kills + last.deaths <= 0:
                continue
            had += 1
            if row.kills + row.deaths < last.kills + last.deaths:
                lower += 1
        return had >= 2 and lower * 2 > had

    @staticmethod
    def _read_slots(mem) -> dict:
        capacity = _u32(mem, CAPACITY_VA)
        base = _u32(mem, SLOTPTR_VA)
        if not base or not 0 < capacity <= MAX_CAPACITY:
            raise ValueError("no slot table")
        rows = {}
        bulk = None
        if hasattr(mem, "read_bulk"):
            try:
                bulk = mem.read_bulk(base, capacity * SLOT_STRIDE)
            except Exception:
                bulk = None
        if bulk is not None:
            for index in range(capacity):
                off = index * SLOT_STRIDE
                if not bulk[off + ACTIVE_OFFSET]:
                    continue
                raw_name = bytes(bulk[off + NAME_OFFSET:off + NAME_OFFSET + NAME_LEN])
                name = raw_name.split(b"\0", 1)[0].decode("latin-1", "replace")
                if not name:
                    continue
                rows[index] = _Row(name,
                                   struct.unpack_from("<I", bulk, off + ENTITY_OFFSET)[0],
                                   struct.unpack_from("<i", bulk, off + KILLS_OFFSET)[0],
                                   struct.unpack_from("<i", bulk, off + DEATHS_OFFSET)[0],
                                   struct.unpack_from("<I", bulk, off + DEATH_CLOCK_OFFSET)[0])
            return rows
        for index in range(capacity):
            address = base + index * SLOT_STRIDE
            head = mem.read(address, HEAD_SIZE)
            if not head[ACTIVE_OFFSET]:
                continue
            name = head[NAME_OFFSET:NAME_OFFSET + NAME_LEN].split(b"\0", 1)[0].decode("latin-1", "replace")
            if not name:
                continue
            rows[index] = _Row(name,
                               struct.unpack_from("<I", head, ENTITY_OFFSET)[0],
                               struct.unpack_from("<i", head, KILLS_OFFSET)[0],
                               struct.unpack_from("<i", head, DEATHS_OFFSET)[0],
                               _u32(mem, address + DEATH_CLOCK_OFFSET))
        return rows

    def _note_deaths(self, mem, rows: dict, before: dict, now: float) -> None:
        """Every player killed by an enemy player since the last poll: kept until
        the killer's counter shows the kill, and the killer's name for the death."""
        by_entity = {r.entity: slot for slot, r in rows.items() if r.entity}
        game_type = teams = None
        for slot, row in rows.items():
            last = before.get(slot)
            if (not row.died_at or not row.entity or last is None or last.name != row.name
                    or last.died_at == row.died_at):
                continue
            attacker = _u32(mem, row.entity + KILLER_OFFSET)
            killer = by_entity.get(attacker)
            if killer is None or killer == slot:
                continue                          # no player killed them, or a suicide
            if game_type is None:
                game_type = _u32(mem, GAME_TYPE_VA)
                teams = game_modes.round_has_teams(game_type, mem, by_entity, TEAM_OFFSET)
            if teams and (mem.read(attacker + TEAM_OFFSET, 1)
                          == mem.read(row.entity + TEAM_OFFSET, 1)):
                if game_modes.engine_has_no_teams(game_type):
                    self._teamkills.setdefault(killer, []).append(now)
                continue                          # a team kill
            killer_name = rows[killer].name.strip()
            self._deaths[slot] = _Death(row.died_at, killer, killer_name, row.name, now)
            self._killed_by[slot] = (killer_name, now)


__all__ = ["KillFeedMemory", "FeedEvent"]
