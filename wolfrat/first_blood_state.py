"""First blood remembers each map across WolfRAT restarts (Dale, 2026-12-09:
"first blood always repeats after wr restart, can we have it remember each
map ... use memory if possible too").

Until now a WolfRAT started mid-map treated first blood as due and said it on
the next kill, however long the map had been running.  Now WolfRAT keeps one
small record of the map that is running, ``wolfrat_first_blood_map.json`` next
to its other settings:

    map            the map file name (MISSION LIST's current map)
    start          when that map started, as a clock time (estimate, below)
    announced      first blood was said on it
    player         to whom
    restored       players whose old score Keep Stats wrote back on this map
    pid            the server process, when WolfRAT runs on its PC
    updated        when the record was last written

The start estimate is ``now - elapsed``, elapsed from GameTime "left/limit"
(GET GAMESETTINGS: whole minutes left of the limit, so the estimate is good to
about a minute).  It is kept up to date while WolfRAT runs, so an admin's
``!gametime`` (SET GameTime starts the map's clock again) moves the record's
start with it.  When a record of the same map file exists, the decision after
a start waits for GameTime (up to 20 s); otherwise it is made at once.

The rule after a restart (``decide``):

1. The record is THIS map instance when the map file is the same, both starts
   are known and lie within ``SAME_MAP_TOLERANCE`` (2 min) of each other, and
   the server process is the same when both are known.  A map that comes round
   again in the rotation started later, so it is a new instance; so is any map
   after a server restart.
   a. First blood was said on it: not due.  The record wins.
   b. It was not said: due, unless the server's memory shows an enemy kill by a
      player Keep Stats did not restore on this map (then the first kill was
      made while WolfRAT was off: not due).
2. No record of this map instance:
   a. the server's memory can be read and the round is running: any player
      with an enemy kill (the admin list's Kills, raw[5] of the slot's
      CPlayerStats, first_blood_memory) means first blood already happened:
      not due.  Keep Stats only writes scores back while WolfRAT runs, and a
      WolfRAT that ran on this map left a record of it, so a kill seen here is
      a real one (players named in a record for the same map file are left
      out all the same).
   b. memory can't be read (WolfRAT on another PC, round over): due, as before.

Map changes re-arm first blood exactly as before; they only start a new record.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Optional

FILE_NAME = "wolfrat_first_blood_map.json"
SAME_MAP_TOLERANCE = 120.0          # seconds between the two start estimates
START_DRIFT = 90.0                  # a start estimate that moved more is written again


@dataclass
class MapRecord:
    map: str = ""
    start: Optional[float] = None
    announced: bool = False
    player: str = ""
    restored: list = field(default_factory=list)
    pid: Optional[int] = None
    updated: float = 0.0


@dataclass(frozen=True)
class Decision:
    due: bool
    reason: str


def same_map_name(a: str, b: str) -> bool:
    return bool(a) and bool(b) and a.strip().casefold() == b.strip().casefold()


def start_estimate(gametime_left: Optional[int], gametime_limit: Optional[int],
                   now: float) -> Optional[float]:
    """When the running map started, from GameTime "left/limit" minutes."""
    if gametime_left is None or not gametime_limit or gametime_limit <= 0:
        return None
    elapsed = max(0, int(gametime_limit) - int(gametime_left)) * 60
    return now - elapsed


def could_be_same(record: Optional[MapRecord], map_name: str, pid: Optional[int]) -> bool:
    """Could the record be this map instance, start times aside?  If not, the
    decision needs no GameTime and is made at once."""
    if record is None or not same_map_name(record.map, map_name):
        return False
    return record.pid is None or pid is None or record.pid == pid


def is_same_instance(record: Optional[MapRecord], map_name: str, start: Optional[float],
                     pid: Optional[int]) -> bool:
    if record is None or not same_map_name(record.map, map_name):
        return False
    if record.pid is not None and pid is not None and record.pid != pid:
        return False
    if record.start is None or start is None:
        return False
    return abs(record.start - start) <= SAME_MAP_TOLERANCE


def decide(record: Optional[MapRecord], map_name: str, start: Optional[float],
           pid: Optional[int], memory_kills: Optional[dict]) -> Decision:
    """Is first blood due on the map running when WolfRAT (re)starts?

    ``memory_kills``: {player name: enemy kills} for the players in the server
    now, read while its round runs; None when the memory can't be read."""
    restored = set()
    if record is not None and same_map_name(record.map, map_name):
        restored = {str(n).strip().casefold() for n in record.restored}
    killers = sorted(name for name, kills in (memory_kills or {}).items()
                     if kills > 0 and name.strip().casefold() not in restored)
    if is_same_instance(record, map_name, start, pid):
        if record.announced:
            who = f" (to {record.player})" if record.player else ""
            return Decision(False, f"first blood was already said on this map{who} before "
                                   f"the restart (saved record)")
        if killers:
            return Decision(False, "saved record: not said yet, but the server's memory shows "
                                   f"kills made while WolfRAT was off ({', '.join(killers[:3])})")
        return Decision(True, "saved record: this map's first blood has not happened yet")
    if memory_kills is not None:
        if killers:
            return Decision(False, "no record of this map, and the server's memory shows kills "
                                   f"already made on it ({', '.join(killers[:3])})")
        return Decision(True, "no record of this map, and nobody in the server has a kill on it yet")
    return Decision(True, "no record of this map and the server's memory can't be read: "
                          "first blood is due, as before")


class FirstBloodStore:
    """The record on disk.  Every write is whole-file and atomic (tmp + replace)."""

    def __init__(self, path, clock=time.time) -> None:
        self._path = str(path)
        self._clock = clock
        self.record: Optional[MapRecord] = self._load()

    @property
    def path(self) -> str:
        return self._path

    def _load(self) -> Optional[MapRecord]:
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not data.get("map"):
            return None
        try:
            start = data.get("start")
            pid = data.get("pid")
            return MapRecord(
                map=str(data.get("map", "")),
                start=float(start) if start is not None else None,
                announced=bool(data.get("announced", False)),
                player=str(data.get("player", "")),
                restored=[str(n) for n in (data.get("restored") or [])][:64],
                pid=int(pid) if pid is not None else None,
                updated=float(data.get("updated", 0.0) or 0.0),
            )
        except (TypeError, ValueError):
            return None

    def _save(self) -> None:
        if self.record is None:
            return
        self.record.updated = self._clock()
        temporary = self._path + ".tmp"
        try:
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(asdict(self.record), handle, indent=2)
            os.replace(temporary, self._path)
        except OSError:
            pass

    # ---- what WolfRAT does ---------------------------------------------------
    def new_map(self, map_name: str, start: Optional[float], pid: Optional[int]) -> None:
        """A map change seen while running: a fresh record, first blood not said."""
        self.record = MapRecord(map=map_name, start=start, pid=pid)
        self._save()

    def adopt(self, map_name: str, start: Optional[float], pid: Optional[int],
              announced: bool) -> None:
        """After a restart: keep the record of this instance, or start one."""
        rec = self.record
        if rec is not None and is_same_instance(rec, map_name, start, pid):
            if pid is not None:
                rec.pid = pid
            rec.announced = rec.announced or announced
            self._save()
            return
        self.record = MapRecord(map=map_name, start=start, pid=pid, announced=announced)
        self._save()

    def note_start(self, map_name: str, start: Optional[float]) -> None:
        """A fresh GameTime: keep the start estimate current (``!gametime``)."""
        rec = self.record
        if rec is None or start is None or not same_map_name(rec.map, map_name):
            return
        if rec.start is None or abs(rec.start - start) > START_DRIFT:
            rec.start = start
            self._save()

    def note_pid(self, pid: Optional[int]) -> None:
        rec = self.record
        if rec is not None and pid is not None and rec.pid != pid:
            rec.pid = pid
            self._save()

    def announced(self, map_name: str, player: str) -> None:
        rec = self.record
        if rec is None or not same_map_name(rec.map, map_name):
            self.record = rec = MapRecord(map=map_name)
        rec.announced = True
        rec.player = player
        self._save()

    def restored(self, map_name: str, player: str) -> None:
        rec = self.record
        if rec is None or not same_map_name(rec.map, map_name) or not player:
            return
        if player not in rec.restored:
            rec.restored = (rec.restored + [player])[-64:]
            self._save()


__all__ = ["MapRecord", "Decision", "FirstBloodStore", "decide", "is_same_instance", "could_be_same",
           "start_estimate", "FILE_NAME", "SAME_MAP_TOLERANCE"]
