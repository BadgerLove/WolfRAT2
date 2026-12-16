"""Lifetime player stats, XP and ranks (Dale, 2026-11-15).

Replaces the kills/deaths-only !kd numbers.  Everything is read from the server's
own per-player stats record, the one the end-of-round board is built from, so a
player's XP here is the board's EXPERIENCEPOINTS column added up over every round.

Where each number comes from (kong.c, CPlayerStats_GetFieldByIndex @0x52D630: the
board's FIELD id -> the record's dword; score.ini lists the FIELD ids in order):
- EXPERIENCEPOINTS  FIELD 19 -> dword 29, as it stands (no sum, no scaling)
- NUMENEMYKILLS     FIELD 3  -> dword 5        NUMDEATHS       FIELD 4  -> dword 7
- NUMHEADSHOTKILLS  FIELD 16 -> dword 18       NUMKNIFEKILLS   FIELD 17 -> dword 19
- NUMMEDICSAVES     FIELD 10 -> dword 9 (a medic's revives: GameEvent_RevivePlayer
  @0x517CD0 scores event 6, CPlayerStats_RecordEvent 8)
- medic heals: dword 8 (GameEvent_HealPlayer @0x50DE30, RecordEvent 7; no FIELD id
  reads it, OpenNova novaworld-net-re.md, the scorer's cases 5 and 6)
- NUMPSPTAKEOVERS   FIELD 13 -> dword 16       NUMMULTIPLEKILLS FIELD 15 -> dword 17
- NUMSHOTSFIRED     FIELD 9  -> dword 2; hits: dword 3 (the scorer's HIT event)

The record is zeroed when a player changes team (Server_ChangeEntityTeam @0x518D70),
at a Zero Score and at every new round, and a slot is wiped when its player leaves,
so the totals are built from what each counter gained since the last look.  A
player keeps what they earned before a team change; one who stays on a team all
round gains exactly the board's number.

`keep_stats.StatsKeeper` reads the slots once a second and hands them on, with the
slots whose stats it has just written back (a rejoin): those are old numbers the
total already holds, so they move the baseline and add nothing.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, fields
from typing import Callable, Iterable, Optional, Sequence

SHOTS, HITS, KILLS, DEATHS, HEALS, REVIVES = 2, 3, 5, 7, 8, 9
ZONES, MULTI_KILLS, HEADSHOTS, KNIFE_KILLS, XP = 16, 17, 18, 19, 29
NOT_A_COUNT = 35

# Total column -> the record's dword.
COUNTED = {
    "xp": XP, "kills": KILLS, "deaths": DEATHS, "headshots": HEADSHOTS, "knife_kills": KNIFE_KILLS,
    "revives": REVIVES, "heals": HEALS, "zones": ZONES, "multi_kills": MULTI_KILLS,
    "shots": SHOTS, "hits": HITS,
}
IN_MATCH = (6, 7)                        # the scoreboard's own test (slot state 6/7)
LONGEST_GAP_SECONDS = 5.0                # a longer gap between looks is not play time
# The spawn death loop (vault Systems/Spawn Death Loop.md; 12-13: Brak +636, FMJ-BadgerLove
# +413 false deaths, the counter climbing 46 a second).  Nobody really dies more than once in
# two seconds (a death, then the respawn): a look that shows more deaths than that since the
# last one adds none of them, and the log says so.
SECONDS_PER_DEATH = 2.0


def max_deaths(gap_seconds: float) -> int:
    """The most deaths that can really happen in ``gap_seconds`` (the real time between two looks)."""
    return 1 + int(max(gap_seconds, 0.0) / SECONDS_PER_DEATH)
MAX_CHAT_TOKENS = 23                     # admin_commands.MAX_CHAT_TOKENS: more words than this and the line is split


# ---- ranks -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Rank:
    number: int
    name: str
    xp: int


DEFAULT_RANKS = (
    ("Recruit", 0), ("Private", 100), ("Private II", 250), ("Trooper", 450), ("Lance Corporal", 700),
    ("Corporal", 1000), ("Senior Corporal", 1400), ("Sergeant", 1900), ("Staff Sergeant", 2500),
    ("Gunnery Sergeant", 3200), ("Master Sergeant", 4000), ("First Sergeant", 5000),
    ("Sergeant Major", 6000), ("Warrant Officer", 7200), ("Chief Warrant", 8500), ("Cadet", 10000),
    ("Ensign", 12000), ("2nd Lieutenant", 14000), ("Lieutenant", 16500), ("1st Lieutenant", 19000),
    ("Captain", 22000), ("Staff Captain", 25000), ("Major", 28500), ("Senior Major", 32000),
    ("Lt Colonel", 36000), ("Colonel", 40000), ("Senior Colonel", 45000), ("Brigadier", 50000),
    ("Major General", 56000), ("Lt General", 62000), ("General", 69000), ("Field Marshal", 76000),
    ("Commander", 84000), ("High Commander", 92000), ("Operator", 100000), ("Elite Operator", 115000),
    ("Veteran", 130000), ("Elite Veteran", 150000), ("Warlord", 170000), ("Elite Warlord", 200000),
    ("Champion", 230000), ("Grand Champion", 270000), ("Hero", 310000), ("War Hero", 360000),
    ("Legend", 420000), ("War Legend", 500000), ("Mythic", 600000), ("Immortal", 720000),
    ("Godlike", 850000), ("Joint Ops Legend", 1000000),
)
MAX_RANK_NAME = 24


def chat_safe(text: str) -> str:
    """Text for a chat line: what the game has a letter for goes as it is
    (Zének, Général), typed typography becomes its plain form, and the
    rest '?' (wire_text.fold, review 2026-12-15 pattern 10; verify C6: this
    used to turn every accent into '?')."""
    from wolfrat import wire_text
    return " ".join(wire_text.fold(str(text)).split())


def build_ranks(rows: Iterable = DEFAULT_RANKS) -> tuple:
    """Rows of (name, xp) -> ranks numbered from 1 in XP order.  The first rank is
    always at 0 XP, so everyone has one.  Bad rows are dropped; no rows = the defaults."""
    cleaned = []
    for row in rows or ():
        try:
            name, xp = row[0], int(row[1])
        except (TypeError, ValueError, IndexError):
            continue
        name = chat_safe(name)[:MAX_RANK_NAME]
        if name and xp >= 0:
            cleaned.append((xp, name))
    if not cleaned:
        return build_ranks(DEFAULT_RANKS)
    cleaned.sort(key=lambda item: item[0])
    ranks, last_xp = [], None
    for xp, name in cleaned:
        if xp == last_xp:                # two ranks at the same XP: the first one wins
            continue
        last_xp = xp
        ranks.append(Rank(len(ranks) + 1, name, 0 if not ranks else xp))
    return tuple(ranks)


def rank_for(xp: int, ranks: Sequence[Rank]) -> Rank:
    current = ranks[0]
    for rank in ranks:
        if xp < rank.xp:
            break
        current = rank
    return current


def next_rank(xp: int, ranks: Sequence[Rank]) -> Optional[Rank]:
    for rank in ranks:
        if rank.xp > xp:
            return rank
    return None


# ---- one player's totals -----------------------------------------------------------------

@dataclass
class Career:
    name: str
    xp: int = 0
    kills: int = 0
    deaths: int = 0
    headshots: int = 0
    knife_kills: int = 0
    revives: int = 0
    heals: int = 0
    zones: int = 0
    multi_kills: int = 0
    shots: int = 0
    hits: int = 0
    best_streak: int = 0
    seconds: float = 0.0
    first_seen: str = ""
    last_seen: str = ""

    @property
    def headshot_percent(self) -> int:
        return round(100 * self.headshots / self.kills) if self.kills > 0 else 0

    @property
    def kd(self) -> float:
        """Kills / deaths, as the old !kd line worked it out (app.py PlayerStatsStore):
        no deaths yet = the kill count."""
        return round(self.kills / self.deaths, 2) if self.deaths > 0 else float(self.kills)


_COLUMNS = tuple(f.name for f in fields(Career))
_NUMBERS = tuple(c for c in _COLUMNS if c not in ("name", "first_seen", "last_seen"))


class CareerStore:
    """The totals on disk (SQLite), with the players being changed held in memory."""

    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(path)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS career (name_lower TEXT PRIMARY KEY, name TEXT NOT NULL, "
            + ", ".join(f"{c} {'REAL' if c == 'seconds' else 'INTEGER'} NOT NULL DEFAULT 0" for c in _NUMBERS)
            + ", first_seen TEXT NOT NULL DEFAULT '', last_seen TEXT NOT NULL DEFAULT '')")
        self._db.commit()
        self._held: dict = {}
        self._dirty: set = set()

    @staticmethod
    def key(name: str) -> str:
        return name.strip().lower()

    def _row(self, where: str, args: tuple) -> Optional[Career]:
        row = self._db.execute(f"SELECT {', '.join(_COLUMNS)} FROM career WHERE {where}", args).fetchone()
        return Career(*row) if row else None

    def hold(self, name: str) -> Career:
        """The player's totals to add to; a new player starts at zero."""
        key = self.key(name)
        career = self._held.get(key)
        if career is None:
            career = self._row("name_lower = ?", (key,)) or Career(name=name, first_seen=_stamp())
            self._held[key] = career
        career.name = name
        return career

    def touched(self, name: str) -> None:
        self._dirty.add(self.key(name))

    def release(self, names_playing: Iterable[str]) -> None:
        """Write, then let go of everyone who is no longer playing."""
        self.flush()
        playing = {self.key(n) for n in names_playing}
        for key in [k for k in self._held if k not in playing]:
            del self._held[key]

    def flush(self) -> None:
        if not self._dirty:
            return
        marks = ", ".join("?" for _ in _COLUMNS)
        updates = ", ".join(f"{c} = excluded.{c}" for c in _COLUMNS if c != "first_seen")
        for key in self._dirty:
            career = self._held.get(key)
            if career is None:
                continue
            self._db.execute(
                f"INSERT INTO career (name_lower, {', '.join(_COLUMNS)}) VALUES (?, {marks}) "
                f"ON CONFLICT(name_lower) DO UPDATE SET {updates}",
                (key, *(getattr(career, c) for c in _COLUMNS)))
        self._db.commit()
        self._dirty.clear()

    def peek(self, name: str) -> Optional[Career]:
        """Exact name (any case) only: the live totals if held, else the saved row.
        Reads only (find() writes first and also takes a part of a name)."""
        key = self.key(name)
        if not key:
            return None
        return self._held.get(key) or self._row("name_lower = ?", (key,))

    def find(self, name: str) -> Optional[Career]:
        """Exact name first (any case), then the one player whose name holds the text."""
        self.flush()
        key = self.key(name)
        if not key:
            return None
        found = self._row("name_lower = ?", (key,))
        if found is not None:
            return found
        like = "%" + key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self._db.execute(
            "SELECT name_lower FROM career WHERE name_lower LIKE ? ESCAPE '\\' LIMIT 2", (like,)).fetchall()
        return self._row("name_lower = ?", rows[0]) if len(rows) == 1 else None

    def position(self, xp: int) -> tuple:
        """(place on the server by XP, players in the table)."""
        self.flush()
        above = self._db.execute("SELECT COUNT(*) FROM career WHERE xp > ?", (xp,)).fetchone()[0]
        return above + 1, self.count()

    def count(self) -> int:
        self.flush()
        return self._db.execute("SELECT COUNT(*) FROM career").fetchone()[0]

    def top(self, limit: int = 10) -> list:
        self.flush()
        rows = self._db.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM career ORDER BY xp DESC, kills DESC LIMIT ?", (limit,)).fetchall()
        return [Career(*row) for row in rows]

    def close(self) -> None:
        try:
            self.flush()
        finally:
            self._db.close()


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ---- adding up what the server counts ----------------------------------------------------

def _tally(counters: Sequence[int]) -> int:
    """Everything that only ever goes up (XP can go down, dword 35 isn't a count)."""
    return sum(v for i, v in enumerate(counters) if i not in (NOT_A_COUNT - 1, XP - 1))


class CareerTracker:
    """Call ``observe(slots, rebased)`` about once a second with every player in the server."""

    def __init__(self, store: CareerStore, clock: Callable[[], float] = time.monotonic,
                 ranks: Callable[[], Sequence[Rank]] = lambda: build_ranks(),
                 ranked_up: Callable[[str, Rank], None] = lambda _name, _rank: None,
                 xp_offset: Callable[..., int] = lambda _name, **_info: 0,
                 log: Callable[[str], None] = lambda _text: None) -> None:
        self.store = store
        self._clock = clock
        self._ranks = ranks
        self._ranked_up = ranked_up
        # With the global TAC stats on (global_stats.py): XP the player has beyond this PC's total,
        # so a rank up is the GLOBAL XP crossing a rank through play on this server.  It is told the XP
        # about to be added and whether the slot's counters were just wiped (a new round), so it can keep
        # this server's not-yet-counted XP across new hub tables (review 2026-12-15, 04-players 37).
        self._xp_offset = xp_offset
        self._log = log
        self._last: dict = {}            # slot key -> counters at the last look
        # Best streak (Dale 2026-12-15): kills in a row without dying in one round, from the
        # kill feed in the order things happened (``feed``), never from the counters: a look
        # that shows a kill AND a death can't say which came first.  name_lower -> run.
        self._runs: dict = {}
        self._dropped: dict = {}         # slot key -> [deaths left out, last log time] (death loop)
        self._looked_at: Optional[float] = None
        self.seen = False                # has a server ever been read this session

    @property
    def tracking(self) -> int:
        return len(self._last)

    def observe(self, slots: Iterable, rebased: Iterable = ()) -> None:
        now = self._clock()
        real_gap = None if self._looked_at is None else max(now - self._looked_at, 0.0)
        gap = 0.0 if real_gap is None else min(real_gap, LONGEST_GAP_SECONDS)
        self._looked_at = now
        self.seen = True
        rebased = set(rebased)
        ranks = self._ranks()
        live = {}
        for slot in slots:
            live[slot.key] = slot
            last = self._last.get(slot.key)
            self._last[slot.key] = slot.counters
            if last is None or slot.key in rebased:      # first look, or old stats just written back
                continue
            self._credit(slot, last, gap, ranks, real_gap)
        gone = [key for key in self._last if key not in live]
        for key in gone:
            del self._last[key]
            self._dropped.pop(key, None)
        if gone:
            self.store.release(slot.name for slot in live.values())

    def feed(self, events: Iterable) -> None:
        """Kill-feed events in the order they happened (kill_feed_memory.FeedEvent: kind
        "kill" / "death" / "reset", ``name``).  A kill adds one to the killer's run, any death
        ends the dead player's run, a round end ends every run; the longest run is kept."""
        for event in events or ():
            kind = getattr(event, "kind", "")
            if kind == "reset":
                self._runs = {}
                continue
            name = str(getattr(event, "name", "") or "").strip()
            if not name:
                continue
            key = name.lower()
            if kind == "death":
                self._runs.pop(key, None)
            elif kind == "kill":
                run = self._runs.get(key, 0) + 1
                self._runs[key] = run
                career = self.store.hold(name)
                if run > career.best_streak:
                    career.best_streak = run
                    self.store.touched(name)

    def _credit(self, slot, last: Sequence[int], gap: float, ranks: Sequence[Rank],
                real_gap: Optional[float] = None) -> None:
        now = slot.counters
        wiped = _tally(now) < _tally(last)               # a team change, a Zero Score or a new round
        gained = {}
        for column, field in COUNTED.items():
            before = 0 if wiped else last[field - 1]
            gained[column] = now[field - 1] - before
            if column != "xp" and gained[column] < 0:
                gained[column] = 0
        took = real_gap if real_gap is not None else gap
        if gained["deaths"] > max_deaths(took):
            dropped = self._dropped.setdefault(slot.key, [0, None])
            dropped[0] += gained["deaths"]
            clock = self._clock()
            if dropped[1] is None or clock - dropped[1] >= 60.0:     # one line a minute per player
                dropped[1] = clock
                self._log(f"{slot.name}: the server's death counter jumped by {gained['deaths']} in "
                          f"{took:.1f} s (spawn death loop?) - not added to the career stats "
                          f"({dropped[0]} left out so far)")
            gained["deaths"] = 0
        playing = slot.state in IN_MATCH
        if not any(gained.values()) and not (playing and gap):
            return
        career = self.store.hold(slot.name)
        try:
            offset = int(self._xp_offset(slot.name, gained=gained["xp"], new_round=wiped) or 0)
        except Exception:
            offset = 0
        rank_before = rank_for(career.xp + offset, ranks)
        for column, amount in gained.items():
            setattr(career, column, max(0, getattr(career, column) + amount))
        if playing:
            career.seconds += gap
        career.last_seen = _stamp()
        self.store.touched(slot.name)
        rank_now = rank_for(career.xp + offset, ranks)
        if rank_now.number > rank_before.number:
            self._ranked_up(career.name, rank_now)


# ---- chat lines --------------------------------------------------------------------------

def compact(value: int) -> str:
    """9999 -> 9999, 41200 -> 41.2k, 412300 -> 412k, 1230000 -> 1.23M."""
    value = int(value)
    if abs(value) < 10000:
        return str(value)
    if abs(value) < 100000:
        return f"{value / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    if abs(value) < 1000000:
        return f"{value // 1000}k"
    return f"{value / 1000000:.2f}".rstrip("0").rstrip(".") + "M"


def xp_text(xp: int) -> str:
    """XP is shown in thousands from 1k up: 950, 1.2k, 41.2k, 412k, 1.23M."""
    xp = int(xp)
    if 1000 <= abs(xp) < 10000:
        return f"{xp / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    return compact(xp)


def played_text(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f"{minutes}m" if minutes < 60 else f"{compact(minutes // 60)}h"


# ---- colours (long chat servers only) ---------------------------------------------------
# A stock server strips colour codes from chat, so colour is only asked for where
# the long chat patch is in (chat_markup.py; First Blood does the same).  A code is
# 9 characters of the line and sits against a word, so it never adds a word.

NAME_COLOUR, PLACE_COLOUR, XP_COLOUR, QUIET_COLOUR = "ffff00", "40c0ff", "00ff00", "808080"
# The rank's colour climbs with the ladder, a tenth of the ranks each:
# grey, bronze, green, cyan, light blue, purple, pink, orange, red, gold.
TIER_COLOURS = ("c0c0c0", "cd7f32", "00ff00", "00ffff", "40c0ff", "8080ff", "ff80c0", "ff8000", "ff3030", "ffd700")
STAT_COLOURS = ("00ff00", "ff3030", "ff8000", "ff80c0", "00ffff", "40c0ff", "8080ff", "c0c0c0")


def tier_colour(rank: Rank, ranks: Sequence[Rank]) -> str:
    """The top rank is always gold and the first always grey, however many ranks there are."""
    if rank.number >= len(ranks):
        return TIER_COLOURS[-1]
    return TIER_COLOURS[min(len(TIER_COLOURS) - 1, (rank.number - 1) * len(TIER_COLOURS) // len(ranks))]


def _c(colour: str, text: str) -> str:
    return f"<c{colour}>{text}"


def colour_name(name: str) -> str:
    """A < or > in a name would be read as the start of a colour code."""
    return chat_safe(name).replace("<", "(").replace(">", ")")


def fits(line: str, limit: int) -> bool:
    return len(line) <= limit and len(line.split()) <= MAX_CHAT_TOKENS


def _first_fit(candidates: Iterable[str], limit: int) -> str:
    last = ""
    for last in candidates:
        if fits(last, limit):
            return last
    return " ".join(last.split()[:MAX_CHAT_TOKENS])[:limit].rstrip()


def rank_line(name: str, place: int, players: int, xp: int, ranks: Sequence[Rank], limit: int,
              colour: bool = False) -> str:
    rank = rank_for(xp, ranks)
    after = next_rank(xp, ranks)
    title = f"Rank {rank.number} {rank.name}"
    points = f"{xp_text(xp)} XP"
    candidates = []
    if colour:
        who = _c(NAME_COLOUR, colour_name(name))
        where = _c(PLACE_COLOUR, f"#{place} of {players}")
        what = _c(tier_colour(rank, ranks), title)
        worth = _c(XP_COLOUR, points)
        bar = _c(QUIET_COLOUR, "|")
        if after is not None:
            ahead = f"Next {after.name} in {xp_text(after.xp - xp)}"
            ahead = _c(tier_colour(after, ranks), ahead)     # in the colour of the rank to come
            candidates += [
                f"{who} {where} {bar} {what} {bar} {worth} {bar} {ahead}",
                f"{who} {where} {what} {worth} {ahead}",
                f"{who} {_c(PLACE_COLOUR, f'#{place}')} {what} {worth} {ahead}",
                f"{who} #{place} of {players} {what} {worth} {ahead}",
                f"{who} #{place} {what} {worth} {ahead}",
            ]
        candidates += [f"{who} {where} {bar} {what} {bar} {worth}", f"{who} {where} {what} {worth}"]
    name = chat_safe(name)
    if after is not None:
        candidates.append(f"{name}: #{place} of {players} | {title} | {points} | "
                          f"Next {after.name} in {xp_text(after.xp - xp)}")
    candidates += [
        f"{name}: #{place} of {players} | {title} | {points}",
        f"{name}: #{place} | {title} | {points}",
        f"{name}: #{place} {title} {points}",
        f"{name}: #{place} Rank {rank.number} {points}",
    ]
    return _first_fit(candidates, limit)


def kd_text(career: Career) -> str:
    """1.21, 0.50, 12.00; 1000 and up without decimals (no deaths and a lot of kills)."""
    kd = career.kd
    return f"{kd:.2f}" if kd < 1000 else compact(int(kd))


def _stat_parts(career: Career, short: bool, played: str = "Played ", totals: bool = True) -> tuple:
    """totals=False leaves the kills/deaths counts out of K/D and keeps the ratio."""
    n = compact if short else str
    kd = f"K/D {kd_text(career)}"
    if totals:
        kd += f" ({n(career.kills)}/{n(career.deaths)})"
    first = (kd,
             f"HS {n(career.headshots)} {career.headshot_percent}%",
             f"KK {n(career.knife_kills)}")
    second = (f"Streak {n(career.best_streak)}", f"Revives {n(career.revives)}", f"Heals {n(career.heals)}",
              f"Zones {n(career.zones)}", f"{played}{played_text(career.seconds)}")
    return first, second


def _colour_stats(career: Career, limit: int) -> Optional[list]:
    """Every stat in its own colour.  Eight colours are 72 characters of codes, more
    than one line has to spare, so the coloured reply is always two lines."""
    who = _c(NAME_COLOUR, colour_name(career.name))
    for short, totals in ((False, True), (True, True), (True, False)):
        first, second = _stat_parts(career, short, totals=totals)
        parts = [_c(shade, part) for shade, part in zip(STAT_COLOURS, first + second)]
        head, tail = " ".join([who] + parts[:len(first)]), " ".join(parts[len(first):])
        if fits(head, limit) and fits(tail, limit):
            return [head, tail]
    return None


def stats_lines(career: Career, limit: int, colour: bool = False) -> list:
    """One line when it fits (long chat), two when it doesn't.  Never more than two.
    In colour it is two lines (see _colour_stats).
    Each bar is a word to the server, and a line holds 23 words: the one-line form
    uses commas when the bars would take it over."""
    if colour:
        coloured = _colour_stats(career, limit)
        if coloured:
            return coloured
    name = chat_safe(career.name)
    for short, bar in ((False, " | "), (False, ", "), (True, ", ")):
        first, second = _stat_parts(career, short)
        whole = f"{name}: " + bar.join(first + second)
        if fits(whole, limit):
            return [whole]
    heads, tails = [], []
    for short, bar, played, totals in ((False, " | ", "Played ", True), (False, " | ", "", True),
                                       (True, " | ", "", True), (True, " | ", "", False),
                                       (True, " ", "", False)):
        first, second = _stat_parts(career, short, played, totals)
        heads.append(f"{name}: " + bar.join(first))
        tails.append(bar.join(second))
    return [_first_fit(heads, limit), _first_fit(tails, limit)]


def rank_up_line(name: str, rank: Rank, limit: int, colour: bool = False,
                 ranks: Optional[Sequence[Rank]] = None) -> str:
    candidates = []
    if colour:
        shade = tier_colour(rank, ranks or build_ranks())
        who = _c(NAME_COLOUR, colour_name(name))
        candidates += [f"{who} {_c(QUIET_COLOUR, 'is now')} {_c(shade, f'Rank {rank.number} {rank.name}!')}",
                       f"{who} {_c(shade, f'Rank {rank.number} {rank.name}!')}"]
    name = chat_safe(name)
    return _first_fit(candidates + [f"{name} is now Rank {rank.number} {rank.name}!",
                                    f"{name}: Rank {rank.number} {rank.name}!",
                                    f"{name}: Rank {rank.number}!"], limit)


__all__ = ["Career", "CareerStore", "CareerTracker", "DEFAULT_RANKS", "Rank", "build_ranks", "chat_safe", "compact",
           "fits", "kd_text", "next_rank", "tier_colour", "played_text", "rank_for", "rank_line", "rank_up_line", "stats_lines",
           "xp_text"]
