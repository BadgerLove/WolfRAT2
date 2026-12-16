"""What is happening in the running match, for the Now Playing tab (no Qt).

``read_snapshot`` takes one picture of the match from the Joint Ops server
process on this PC: the zones and how firmly each is held, the hill, the
flags, the round clock, the targets and every player.  Everything here only
reads; nothing is written to the server and nothing is said in the game.

The rest of the module turns a picture into words and numbers for the tab
(how the round is won, what each team needs, who stands where) and into a
list of things that just happened (``Feed``).

Addresses and how each was found: WolfRAT vault, Systems/Now Playing Tab.md.
"""

from __future__ import annotations

import math
import struct
import sys
import time
from dataclasses import dataclass, field
from typing import Optional

from wolfrat import coop_guard
from wolfrat import game_modes
from wolfrat import jo_players as jp
from wolfrat.zone_rules import zone_letter

TEAM_NAMES = {1: "Joint Ops", 2: "Rebels"}
TEAMS = (1, 2)

GAME_DM, GAME_KOTH, GAME_FLAG_ME = 0x00000, 0x00001, 0x00008
GAME_TDM, GAME_TKOTH, GAME_AD, GAME_CTF = 0x10000, 0x10001, 0x10002, 0x10004
GAME_FB, GAME_AAS, GAME_CAC, GAME_SD = 0x10008, 0x10010, 0x50010, 0x90002
GAME_NAMES = {
    GAME_DM: "Deathmatch", GAME_KOTH: "King of the Hill", GAME_FLAG_ME: "Flag Me",
    GAME_TDM: "Team Deathmatch", GAME_TKOTH: "Team King of the Hill",
    GAME_AD: "Attack and Defend", GAME_CTF: "Capture the Flag", GAME_FB: "Flagball",
    GAME_AAS: "Advance and Secure", GAME_CAC: "Conquer and Control",
    GAME_SD: "Search and Destroy",
}
MODE_ZONES, MODE_HILL_TEAM, MODE_HILL_SOLO = "zones", "hill_team", "hill_solo"
MODE_FLAGS, MODE_FLAG_ME, MODE_TDM, MODE_DM = "flags", "flag_me", "tdm", "dm"
MODE_TARGETS, MODE_COOP, MODE_PLAIN = "targets", "coop", "plain"

# ---- where things are in the server ---------------------------------------
ROUND_CLOCK_VA = 0x24C1958
CLOCK_PER_SECOND = 62.0              # the round clock's steps in a second on a stock server
CLOCK_RATE_MIN, CLOCK_RATE_MAX = 30.0, 260.0     # a faster server counts faster: measured, within these
CLOCK_MEASURE_SECONDS = 10.0
TIME_LIMIT_VA = 0x24D2140            # minutes
SCORE_LIMIT_VA = 0x24D2134
FLAG_RETURN_VA = 0x24D2174           # seconds a dropped flag lies before it goes home
FLAG_RETURN_FLOOR, FLAG_RETURN_DEFAULT = 5, 210
TARGET_GOAL_VA = {1: 0xC8FF04, 2: 0xC8FF08}
MISSION_VA, MISSION_LEN = 0x24D1F3E, 64
POOL_LIST_VA, POOL_COUNT = 0xA892E0, 5
WEAPON_NAMES_VA, WEAPON_STRIDE, WEAPON_NAME_OFFSET, WEAPON_NAME_LEN = 0x24E7FE0, 1120, 20, 32

ENTITY_ITEM_OFFSET, ENTITY_FLAGS_OFFSET = 0x20, 0x24
ENTITY_HEALTH_OFFSET, ENTITY_CARRIED_OFFSET = 0x11E, 0x268
ENTITY_RETURN_OFFSET, ENTITY_WEAPON_OFFSET = 0x2A4, 0x2B0
ENTITY_HEAD = 0x2B4
FLAG_DEAD = 2
ITEM_ID_OFFSET = 0x50
ZONE_RADIUS_OFFSET, ZONE_SECURE_OFFSET = 350, 540
ZONE_FRIENDS_OFFSET, ZONE_ENEMIES_OFFSET = 544, 545
ZONE_HEAD = 548
SECURE_FULL = 0x10000

SLOT_HEAD = 420
SLOT_STATS_OFFSET, SLOT_TEAM_OFFSET = 72, 416
STAT_KILLS, STAT_DEATHS, STAT_CAPS, STAT_TARGETS, STAT_POINTS = 5, 7, 12, 14, 29
SLOT_PING_OFFSET, SLOT_ALIVE_OFFSET = 0x170C0, 0x178E0
TEAM_STATS_OFFSET = 0x44

ITEM_BLUE_FLAG, ITEM_RED_FLAG, ITEM_NEUTRAL_FLAG = 4091, 4093, 4095
ITEM_BLUE_BAY, ITEM_RED_BAY = 4098, 4100
ITEM_HILL = 6006
FLAG_ITEMS = {ITEM_BLUE_FLAG: 1, ITEM_RED_FLAG: 2, ITEM_NEUTRAL_FLAG: 0}   # whose flag it is
BAY_ITEMS = {ITEM_BLUE_BAY: 1, ITEM_RED_BAY: 2}
ITEM_FAMILY = 100000                 # a mod's copy of an item keeps the last five digits

# Co-op: the mission's objectives, its text table, its bots and how long it has run.
LOSE_IDS_VA = 0xA76293               # like jp.OBJECTIVE_IDS_VA: ids at [1..8]
LOST_VA, SHOWN_VA = 0xAC86F0, 0xAC86EC       # beside jp.OBJECTIVES_DONE_VA: one bit per objective
TEXT_TABLE_VA = 0xB4C2B4             # the loaded mission's text table
TEXT_HEAD, TEXT_ENTRY = 16, 16
TEXT_MAX_SECTIONS, TEXT_MAX_KEYS, TEXT_LEN = 64, 4096, 200
WIN_SECTION, WIN_KEY = "WinConditions", "STRWINCOND%03d"
LOSE_SECTION, LOSE_KEY = "LoseConditions", "STRLOSECOND%03d"
MISSION_PHASE_VA, MISSION_SINCE_VA = 0xC87598, 0xC875A0   # the phase, and when it began (Windows' tick count)
PHASE_PLAYING = 3
MAX_MISSION_SECONDS = 7 * 86400
PEOPLE_POOL = 0
ENTITY_LIVE_OFFSET = 0x1C
FLAG_HIDDEN = 1
FLAG_POOLS, HILL_POOLS = (1, 2), (3,)
RESCAN_SECONDS = 15.0
MAX_POOL_BYTES = 16 * 1024 * 1024
UNIT = 65536.0                       # the game's own units in one metre
MAX_RADIUS_M = 2000
NO_LIMIT = jp.NO_LIMIT


# ---- one picture of the match ------------------------------------------------
@dataclass(frozen=True)
class Zone:
    number: int
    team: int                 # 0 nobody, 1 Joint Ops, 2 Rebels
    secure: float             # 0.0 .. 1.0, how firmly the owner holds it
    radius: float             # metres
    friends: int              # the owner's players inside, as the game counted them
    enemies: int
    pos: tuple                # (x, y, z) metres

    @property
    def letter(self) -> str:
        return zone_letter(self.number)


@dataclass(frozen=True)
class Hill:
    pos: tuple
    radius: float


@dataclass(frozen=True)
class Flag:
    team: int                 # whose flag: 1 Joint Ops, 2 Rebels, 0 = the ball
    pos: tuple
    carrier: str = ""         # the player carrying it
    carrier_team: int = 0
    dropped: bool = False
    back_in: Optional[int] = None    # seconds until a dropped one goes home


@dataclass(frozen=True)
class Bay:
    team: int
    pos: tuple


@dataclass(frozen=True)
class Objective:
    number: int               # 1 .. 8, the place on the game's own list
    text: str
    done: bool = False
    shown: bool = True        # False = the mission has not given it to the players yet


@dataclass(frozen=True)
class Bot:
    team: int
    pos: tuple


@dataclass(frozen=True)
class Player:
    name: str
    team: int
    playing: bool = True
    alive: bool = True
    health: Optional[int] = None
    pos: Optional[tuple] = None
    kills: int = 0
    deaths: int = 0
    points: int = 0
    ping: Optional[int] = None
    weapon: str = ""
    hill_s: int = 0
    caps: int = 0


@dataclass(frozen=True)
class TeamScore:
    kills: int = 0
    caps: int = 0
    targets: int = 0
    hold_s: int = 0           # the hill clock
    holders: int = 0          # its live players on the hill


@dataclass(frozen=True)
class Snapshot:
    game_type: Optional[int] = None
    mission: str = ""
    seconds_left: Optional[float] = None
    limit_min: Optional[int] = None
    score_limit: int = 0
    max_score: int = 0
    hill_limit_s: Optional[int] = None
    hill_delta: int = 0
    zones: tuple = ()
    hills: tuple = ()
    flags: tuple = ()
    bays: tuple = ()
    teams: dict = field(default_factory=dict)        # 1 / 2 -> TeamScore
    players: tuple = ()
    flag_goal: Optional[dict] = None                 # captures each team needs
    target_goal: Optional[dict] = None               # Attack and Defend: targets each team needs
    coop: Optional[tuple] = None                     # (objectives done, total)
    ai: Optional[tuple] = None                       # (alive, at the start)
    objectives: tuple = ()                           # co-op: Objective, in the game's order
    failed: tuple = ()                               # co-op: the words of what was failed
    bots: tuple = ()                                 # co-op: Bot for every live one
    running_s: Optional[float] = None                # co-op: how long the mission has been played
    from_memory: bool = True

    @property
    def mode(self) -> str:
        return mode_of(self.game_type, self.players)


def mode_of(game_type, players=None) -> str:
    """``players``: King of the Hill is shown as a two-team battle (Dale 2026-12-15,
    game_modes.has_teams) once players are seen on both Joint Ops and Rebels."""
    if game_type is None:
        return MODE_PLAIN
    if coop_guard.is_coop(game_type):
        return MODE_COOP
    if game_type == GAME_KOTH and players is not None and game_modes.has_teams(
            game_type, {getattr(p, "team", None) for p in players}):
        return MODE_HILL_TEAM
    return {GAME_AAS: MODE_ZONES, GAME_CAC: MODE_ZONES, GAME_TKOTH: MODE_HILL_TEAM,
            GAME_KOTH: MODE_HILL_SOLO, GAME_CTF: MODE_FLAGS, GAME_FB: MODE_FLAGS,
            GAME_FLAG_ME: MODE_FLAG_ME, GAME_TDM: MODE_TDM, GAME_DM: MODE_DM,
            GAME_AD: MODE_TARGETS, GAME_SD: MODE_TARGETS}.get(game_type, MODE_PLAIN)


def game_name(game_type) -> str:
    if game_type is None:
        return ""
    if coop_guard.is_coop(game_type):
        return "Co-op"
    return GAME_NAMES.get(game_type, coop_guard.game_type_label(game_type) or "")


# ---- reading -----------------------------------------------------------------
def _metres(raw) -> tuple:
    return tuple(value / UNIT for value in raw)


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("latin-1", "replace")


class MatchReader:
    """``read(mem)`` -> Snapshot from a read-only handle to the server, or
    None when the process does not look right.  Keeps what is slow to find
    (which entities are flags, bays and hills; weapon names) between reads."""

    def __init__(self, clock=time.monotonic, tick_count=None):
        # ``clock`` times the round clock's rate: monotonic, so a change to the
        # PC's clock can't put time left out by half (review 02-now-playing 13).
        self._clock = clock
        self._tick_count = tick_count if tick_count is not None else _windows_tick_count()
        self._texts: dict = {}           # (table, section, key) -> text
        self._found_for = None           # (mission, game type) the lists below belong to
        self._found_at = 0.0
        self._objects: list = []         # (address, item pointer, item id)
        self._weapons: dict = {}
        self._rate = CLOCK_PER_SECOND    # the round clock's steps in a second, as measured
        self._clock_mark = None          # (mission, when, clock value) the measuring started from

    def forget(self) -> None:
        self._found_for, self._objects, self._weapons = None, [], {}
        self._rate, self._clock_mark = CLOCK_PER_SECOND, None
        self._texts = {}

    def _seconds_left(self, mission, clock) -> Optional[float]:
        """The round clock in seconds.  How fast it counts depends on the
        server's speed, so it is timed against this PC's clock as it runs."""
        if clock <= 0:
            self._clock_mark = None
            return None
        now = self._clock()
        mark = self._clock_mark
        if mark is None or mark[0] != mission or clock > mark[2] or now < mark[1]:
            self._clock_mark = (mission, now, clock)
        elif now - mark[1] >= CLOCK_MEASURE_SECONDS:
            rate = (mark[2] - clock) / (now - mark[1])
            if CLOCK_RATE_MIN <= rate <= CLOCK_RATE_MAX:
                self._rate = rate
            self._clock_mark = (mission, now, clock)
        return clock / self._rate

    def read(self, mem) -> Optional[Snapshot]:
        dword = lambda va: struct.unpack("<i", mem.read(va, 4))[0]
        try:
            game_type = struct.unpack("<I", mem.read(jp.GAME_TYPE_VA, 4))[0]
            capacity = struct.unpack("<I", mem.read(jp.CAPACITY_VA, 4))[0]
            base = struct.unpack("<I", mem.read(jp.SLOTPTR_VA, 4))[0]
            if not base or capacity == 0 or capacity > jp.MAX_CAPACITY:
                return None
            mission = _text(mem.read(MISSION_VA, MISSION_LEN))
            clock, limit_min = dword(ROUND_CLOCK_VA), dword(TIME_LIMIT_VA)
            score_limit, max_score = dword(SCORE_LIMIT_VA), dword(jp.MAX_SCORE_VA)
            hill_limit, hill_delta = struct.unpack("<ii", mem.read(jp.HILL_LIMIT_VA, 8))
        except Exception:
            return None
        mode = mode_of(game_type)
        players, by_entity, bodies = self._players(mem, base, capacity)
        zones = self._zones(mem) if mode == MODE_ZONES else ()
        hills, flags, bays = (), (), ()
        if mode in (MODE_HILL_TEAM, MODE_HILL_SOLO, MODE_FLAGS, MODE_FLAG_ME):
            self._find_objects(mem, mission, game_type, mode)
            hills, flags, bays = self._objects_now(mem, mode, by_entity)
        coop = ai = running = None
        objectives, failed, bots = (), (), ()
        if mode == MODE_COOP:
            coop, ai, objectives, failed = self._coop(mem)
            bots = self._bots(mem, bodies)
            running = self._running(mem)
        return Snapshot(
            game_type=game_type, mission=mission,
            seconds_left=self._seconds_left(mission, clock),
            limit_min=limit_min if 0 < limit_min < NO_LIMIT else None,
            score_limit=score_limit if 0 < score_limit < NO_LIMIT else 0,
            max_score=max_score if 0 < max_score < NO_LIMIT else 0,
            hill_limit_s=60 * hill_limit if 0 < hill_limit < jp.HILL_NO_LIMIT else None,
            hill_delta=hill_delta if 0 <= hill_delta <= jp.MAX_HILL_SECONDS else 0,
            zones=zones, hills=hills, flags=flags, bays=bays,
            teams=koth_team_scores(self._teams(mem), players, hills) if game_type == GAME_KOTH
            else self._teams(mem), players=players,
            flag_goal=self._goal(mem, game_type, max_score),
            target_goal=self._targets(mem, mode), coop=coop, ai=ai,
            objectives=objectives, failed=failed, bots=bots, running_s=running)

    # -- players
    def _players(self, mem, base, capacity) -> tuple:
        found, by_entity, bodies = [], {}, set()
        bulk = None
        if hasattr(mem, "read_bulk"):
            try:
                bulk = mem.read_bulk(base, capacity * jp.SLOT_STRIDE)
            except Exception:
                bulk = None
        if bulk is not None:
            bodies.add(struct.unpack_from("<I", bulk, 0)[0])
        else:
            try:
                bodies.add(struct.unpack("<I", mem.read(base, 4))[0])     # the host's own body is no bot
            except Exception:
                pass
        for index in range(1, capacity):                 # slot 0 is the host
            slot = base + index * jp.SLOT_STRIDE
            if bulk is not None:
                off = index * jp.SLOT_STRIDE
                head = bulk[off:off + SLOT_HEAD]
            else:
                try:
                    head = mem.read(slot, SLOT_HEAD)
                except Exception:
                    continue
            bodies.add(struct.unpack_from("<I", head, jp.ENTITY_OFFSET)[0])
            if not head[jp.SLOT_USED_OFFSET]:
                continue
            name = _text(bytes(head[jp.NAME_OFFSET:jp.NAME_OFFSET + jp.NAME_LEN]))
            if not name:
                continue
            entity = struct.unpack_from("<I", head, jp.ENTITY_OFFSET)[0]
            playing = struct.unpack_from("<I", head, jp.SLOT_STATE_OFFSET)[0] == jp.STATE_PLAYING
            stat = lambda n: struct.unpack_from("<i", head, SLOT_STATS_OFFSET + 4 * n)[0]
            ping = alive = None
            hill_s = 0
            if bulk is not None:
                off = index * jp.SLOT_STRIDE
                ping = struct.unpack_from("<i", bulk, off + SLOT_PING_OFFSET)[0]
                alive = bool(bulk[off + SLOT_ALIVE_OFFSET])
                hill_s = struct.unpack_from("<i", bulk, off + jp.SLOT_HILL_OFFSET)[0]
            else:
                try:
                    ping = struct.unpack("<i", mem.read(slot + SLOT_PING_OFFSET, 4))[0]
                    alive = bool(mem.read(slot + SLOT_ALIVE_OFFSET, 1)[0])
                    hill_s = struct.unpack("<i", mem.read(slot + jp.SLOT_HILL_OFFSET, 4))[0]
                except Exception:
                    pass
            pos = health = None
            weapon = ""
            if entity:
                try:
                    body = mem.read(entity, ENTITY_HEAD)
                    pos = _metres(struct.unpack_from("<iii", body, jp.POSITION_OFFSET))
                    health = struct.unpack_from("<h", body, ENTITY_HEALTH_OFFSET)[0]
                    if struct.unpack_from("<I", body, ENTITY_FLAGS_OFFSET)[0] & FLAG_DEAD:
                        alive = False
                    weapon = self._weapon(mem, struct.unpack_from("<I", body, ENTITY_WEAPON_OFFSET)[0] & 0xFF)
                    carried = struct.unpack_from("<I", body, ENTITY_CARRIED_OFFSET)[0]
                    if carried:
                        by_entity[carried] = len(found)
                except Exception:
                    pos = None
            found.append(Player(
                name=name, team=head[SLOT_TEAM_OFFSET], playing=playing and bool(entity),
                alive=bool(alive) and playing and bool(entity), health=health, pos=pos,
                kills=max(0, stat(STAT_KILLS)), deaths=max(0, stat(STAT_DEATHS)),
                points=stat(STAT_POINTS), ping=ping if ping is not None and 0 <= ping < 10000 else None,
                weapon=weapon, hill_s=hill_s if 0 <= hill_s <= jp.MAX_HILL_SECONDS else 0,
                caps=max(0, stat(STAT_CAPS))))
        return tuple(found), {address: found[index] for address, index in by_entity.items()}, bodies - {0}

    def _weapon(self, mem, index) -> str:
        if index not in self._weapons:
            try:
                raw = mem.read(WEAPON_NAMES_VA + index * WEAPON_STRIDE + WEAPON_NAME_OFFSET, WEAPON_NAME_LEN)
                self._weapons[index] = _text(raw)
            except Exception:
                return ""
        return self._weapons[index]

    # -- zones
    def _zones(self, mem) -> tuple:
        try:
            begin, end = struct.unpack("<II", mem.read(jp.ZONE_CHAIN_VA + 44, 8))
        except Exception:
            return ()
        if not begin or end < begin or (end - begin) > 4 * jp.MAX_ZONES:
            return ()
        zones = []
        for address in range(begin, end, 4):
            try:
                entry = struct.unpack("<I", mem.read(address, 4))[0]
                entity = struct.unpack("<I", mem.read(entry, 4))[0] if entry else 0
                if not entity:
                    continue
                body = mem.read(entity, ZONE_HEAD)
            except Exception:
                continue
            secure = struct.unpack_from("<i", body, ZONE_SECURE_OFFSET)[0]
            zones.append(Zone(
                number=body[jp.ZONE_TIER_OFFSET] & 31, team=body[jp.ZONE_TEAM_OFFSET],
                secure=min(1.0, max(0.0, secure / SECURE_FULL)),
                radius=float(struct.unpack_from("<H", body, ZONE_RADIUS_OFFSET)[0]),
                friends=body[ZONE_FRIENDS_OFFSET], enemies=body[ZONE_ENEMIES_OFFSET],
                pos=_metres(struct.unpack_from("<iii", body, jp.POSITION_OFFSET))))
        return tuple(sorted(zones, key=lambda zone: zone.number))

    # -- flags, bays, hills
    def _find_objects(self, mem, mission, game_type, mode) -> None:
        now = self._clock()
        key = (mission, game_type)
        if key == self._found_for and now - self._found_at < RESCAN_SECONDS:
            return
        wanted = {ITEM_HILL} if mode in (MODE_HILL_TEAM, MODE_HILL_SOLO) else set(FLAG_ITEMS) | set(BAY_ITEMS)
        pools = HILL_POOLS if mode in (MODE_HILL_TEAM, MODE_HILL_SOLO) else FLAG_POOLS
        objects, items = [], {}
        try:
            table = mem.read(POOL_LIST_VA, 16 * POOL_COUNT)
        except Exception:
            return
        for pool in pools:
            base, stride, used, _capacity = struct.unpack_from("<IIII", table, 16 * pool)
            # an entry smaller than an entity's head can't be one: reading the
            # item at +0x20 would run off the block (review 02-now-playing 3)
            if not base or not ENTITY_HEAD <= stride < 0x4000 or not 0 < used or used * stride > MAX_POOL_BYTES:
                continue
            try:
                block = mem.read(base, used * stride)
            except Exception:
                continue
            if len(block) < used * stride:
                continue
            for index in range(used):
                item = struct.unpack_from("<I", block, index * stride + ENTITY_ITEM_OFFSET)[0]
                if not item:
                    continue
                if item not in items:
                    try:
                        items[item] = struct.unpack("<I", mem.read(item + ITEM_ID_OFFSET, 4))[0] % ITEM_FAMILY
                    except Exception:
                        items[item] = 0
                if items[item] in wanted:
                    objects.append((base + index * stride, item, items[item]))
        self._objects, self._found_for, self._found_at = objects, key, now

    def _objects_now(self, mem, mode, carriers) -> tuple:
        hills, flags, bays = [], [], []
        try:
            lie = struct.unpack("<i", mem.read(FLAG_RETURN_VA, 4))[0]
        except Exception:
            lie = 0
        lie = FLAG_RETURN_DEFAULT if lie < FLAG_RETURN_FLOOR else lie
        for address, item, item_id in self._objects:
            try:
                body = mem.read(address, ENTITY_HEAD)
            except Exception:
                self._found_for = None           # the map moved on: look again next time
                continue
            if struct.unpack_from("<I", body, ENTITY_ITEM_OFFSET)[0] != item:
                self._found_for = None
                continue
            pos = _metres(struct.unpack_from("<iii", body, jp.POSITION_OFFSET))
            if item_id == ITEM_HILL:
                radius = struct.unpack_from("<I", body, 0)[0] / UNIT
                if 0 < radius <= MAX_RADIUS_M:
                    hills.append(Hill(pos, radius))
            elif item_id in BAY_ITEMS:
                bays.append(Bay(BAY_ITEMS[item_id], pos))
            else:
                carrier = carriers.get(address)
                back = struct.unpack_from("<i", body, ENTITY_RETURN_OFFSET)[0]
                dropped = carrier is None and 0 < back < lie
                if carrier is not None and carrier.pos:
                    pos = carrier.pos
                flags.append(Flag(team=FLAG_ITEMS[item_id], pos=pos,
                                  carrier=carrier.name if carrier else "",
                                  carrier_team=carrier.team if carrier else 0,
                                  dropped=dropped, back_in=back if dropped else None))
        return tuple(hills), tuple(flags), tuple(bays)

    # -- scores and targets
    def _teams(self, mem) -> dict:
        teams = {}
        for team in TEAMS:
            record = jp.TEAM_RECORD_VA + jp.TEAM_RECORD_STRIDE * team
            try:
                stats = struct.unpack("<15i", mem.read(record + TEAM_STATS_OFFSET, 60))
                holders, hold = struct.unpack("<ii", mem.read(record + jp.TEAM_HOLDERS_OFFSET, 8))
            except Exception:
                continue
            teams[team] = TeamScore(
                kills=max(0, stats[STAT_KILLS]), caps=max(0, stats[STAT_CAPS]),
                targets=max(0, stats[STAT_TARGETS]),
                hold_s=hold if 0 <= hold <= jp.MAX_HILL_SECONDS else 0,
                holders=holders if 0 <= holders <= jp.MAX_HOLDERS else 0)
        return teams

    def _goal(self, mem, game_type, max_score) -> Optional[dict]:
        if game_type == GAME_CTF:
            try:
                goal = {team: struct.unpack("<i", mem.read(va, 4))[0] for team, va in jp.CTF_GOAL_VA.items()}
            except Exception:
                return None
            return jp.cap_goals(game_type, goal, max_score)
        if game_type in (GAME_FB, GAME_FLAG_ME):
            return {1: max_score, 2: max_score} if 0 < max_score < NO_LIMIT else None
        return None

    def _targets(self, mem, mode) -> Optional[dict]:
        if mode != MODE_TARGETS:
            return None
        try:
            goal = {team: struct.unpack("<i", mem.read(va, 4))[0] for team, va in TARGET_GOAL_VA.items()}
        except Exception:
            return None
        return goal if any(0 < n < NO_LIMIT for n in goal.values()) else None

    def _coop(self, mem) -> tuple:
        """(objectives done and total, bots alive and at the start, the
        objectives one by one, the words of what was failed)."""
        coop = ai = None
        objectives, failed = [], []
        try:
            ids = mem.read(jp.OBJECTIVE_IDS_VA, jp.MAX_OBJECTIVES + 1)
            done = struct.unpack("<I", mem.read(jp.OBJECTIVES_DONE_VA, 4))[0]
            coop = jp.count_objectives(ids, done)
            lost, shown = (struct.unpack("<I", mem.read(va, 4))[0] for va in (LOST_VA, SHOWN_VA))
            for number in range(1, jp.MAX_OBJECTIVES + 1):
                if ids[number] in (0, 255):
                    break
                text = self._text(mem, WIN_SECTION, WIN_KEY % ids[number]) or f"Objective {number}"
                # a mission that never shows any objective keeps them all in view here
                objectives.append(Objective(number, text, bool(done & (1 << number)),
                                            bool(shown & (1 << number)) or not shown))
            lose_ids = mem.read(LOSE_IDS_VA, jp.MAX_OBJECTIVES + 1)
            for number in range(1, jp.MAX_OBJECTIVES + 1):
                if lose_ids[number] in (0, 255):
                    break
                if lost & (1 << number):
                    failed.append(self._text(mem, LOSE_SECTION, LOSE_KEY % lose_ids[number])
                                  or f"Condition {number}")
        except Exception:
            pass
        try:
            ai = jp.ai_left(mem.read(jp.AI_GROUPS_VA, jp.AI_GROUP_STRIDE * jp.AI_GROUP_COUNT))
        except Exception:
            ai = None
        return (coop if coop and coop[1] else None), ai, tuple(objectives), tuple(failed)

    def _text(self, mem, section: str, key: str) -> str:
        """One line of the loaded mission's text table, "" when it is not there."""
        try:
            table = struct.unpack("<I", mem.read(TEXT_TABLE_VA, 4))[0]
        except Exception:
            return ""
        if not table:
            return ""
        if self._texts and next(iter(self._texts))[0] != table:
            self._texts = {}                 # another mission's table
        where = (table, section.lower(), key.lower())
        if where not in self._texts:
            try:
                self._texts[where] = self._find_text(mem, table, section, key)
            except Exception:
                return ""
        return self._texts[where]

    @staticmethod
    def _strings(mem, address: int, count: int) -> list:
        """``count`` texts that lie one after another from ``address``."""
        found, data = [], b""
        while len(found) < count and len(data) < 64 * TEXT_MAX_KEYS:
            try:
                data += mem.read(address + len(data), 2048)
            except Exception:
                data += mem.read(address + len(data), 64)
            found = data.split(b"\0")[:-1][:count]
        return [raw.decode("latin-1", "replace") for raw in found]

    def _find_text(self, mem, table: int, section: str, key: str) -> str:
        _magic, meta, _size, entries = struct.unpack("<4sIII", mem.read(table, TEXT_HEAD))
        sections = struct.unpack("<I", mem.read(meta, 4))[0]
        if not 0 < sections <= TEXT_MAX_SECTIONS:
            return ""
        rows = struct.unpack(f"<{2 * sections}I", mem.read(meta + 4, 8 * sections))
        names = self._strings(mem, meta + 4 + 8 * sections, sections)
        first = 0                            # the section's first line among all the table's lines
        for index, name in enumerate(names):
            keys_at, count = rows[2 * index], rows[2 * index + 1]
            if name.lower() == section.lower():
                if not 0 < count <= TEXT_MAX_KEYS:
                    return ""
                keys = [k.lower() for k in self._strings(mem, keys_at, count)]
                if key.lower() not in keys:
                    return ""
                line = first + keys.index(key.lower())
                if line >= entries:
                    return ""
                text_at = struct.unpack("<I", mem.read(table + TEXT_HEAD + TEXT_ENTRY * line, 4))[0]
                return " ".join(self._strings(mem, text_at, 1)[0][:TEXT_LEN].split())
            first += count
        return ""

    def _bots(self, mem, bodies: set) -> tuple:
        """Every live body that is not a player's: where it is and whose side it is on."""
        try:
            base, stride, used, _capacity = struct.unpack("<IIII", mem.read(POOL_LIST_VA + 16 * PEOPLE_POOL, 16))
            if not base or not ENTITY_HEAD <= stride < 0x4000 or not 0 < used or used * stride > MAX_POOL_BYTES:
                return ()
            block = mem.read(base, used * stride)
        except Exception:
            return ()
        bots = []
        for index in range(used):
            at = index * stride
            if base + at in bodies:
                continue
            live, item, flags = struct.unpack_from("<III", block, at + ENTITY_LIVE_OFFSET)
            if not live or not item or flags & (FLAG_HIDDEN | FLAG_DEAD):
                continue
            if struct.unpack_from("<h", block, at + ENTITY_HEALTH_OFFSET)[0] <= 0:
                continue
            bots.append(Bot(block[at + jp.ZONE_TEAM_OFFSET],
                            _metres(struct.unpack_from("<iii", block, at + jp.POSITION_OFFSET))))
        return tuple(bots)

    def _running(self, mem) -> Optional[float]:
        """Seconds this mission has been in play, from the server's own mark
        of when play began.  None while it loads or after it ends."""
        if self._tick_count is None:
            return None
        try:
            phase = struct.unpack("<I", mem.read(MISSION_PHASE_VA, 4))[0]
            since = struct.unpack("<I", mem.read(MISSION_SINCE_VA, 4))[0]
        except Exception:
            return None
        if phase != PHASE_PLAYING or not since:
            return None
        seconds = ((int(self._tick_count()) - since) & 0xFFFFFFFF) / 1000.0
        return seconds if seconds <= MAX_MISSION_SECONDS else None


def _windows_tick_count():
    """Windows' own millisecond counter, the one the server stamps with; None elsewhere."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return ctypes.windll.kernel32.GetTickCount
    except Exception:
        return None


def plain_snapshot(players) -> Snapshot:
    """The picture a WolfRAT on another PC can make: the admin port's player
    list only (names, teams, kills, deaths, ping)."""
    rows = []
    for entry in players or ():
        get = entry.get if isinstance(entry, dict) else (lambda key, default=None: getattr(entry, key, default))
        name = str(get("name", "") or "").strip()
        if not name:
            continue
        number = lambda key: _whole(get(key))
        rows.append(Player(name=name, team=number("team") or 0, kills=number("kills") or 0,
                           deaths=number("deaths") or 0, ping=number("ping")))
    teams = {team: TeamScore(kills=sum(p.kills for p in rows if p.team == team)) for team in TEAMS}
    return Snapshot(players=tuple(rows), teams=teams, from_memory=False)


def _whole(value) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


# ---- a picture into words -----------------------------------------------------
def clock_text(seconds) -> str:
    """m:ss, or h:mm:ss past an hour; a dash without a time."""
    if seconds is None:
        return "-"
    seconds = max(0, int(seconds))
    if seconds >= 3600:
        return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    return f"{seconds // 60}:{seconds % 60:02d}"


def plural(count, word) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def koth_team_scores(teams: dict, players, hills) -> dict:
    """King of the Hill as two teams (Dale 2026-12-15).  The engine keeps a hill clock
    per PLAYER in 0x00001 (jo_players.read_hill reads the slots' clocks there; the team
    records' clocks are TKOTH's), so each side shows its best player's clock and how
    many of its live players are on the hill now."""
    out = dict(teams or {})
    for team in TEAMS:
        mine = [p for p in players if p.team == team]
        on_it = sum(1 for p in mine if p.alive and any(inside(p.pos, h.pos, h.radius, tall=False)
                                                       for h in hills))
        base = out.get(team, TeamScore())
        out[team] = TeamScore(kills=base.kills, caps=base.caps, targets=base.targets,
                              hold_s=max((p.hill_s for p in mine), default=0), holders=on_it)
    return out


def inside(pos, centre, radius, tall=True) -> bool:
    """A player inside a zone: a flat circle, and no further above or below
    it than half its radius (the hill has no height limit)."""
    if not pos or not centre:
        return False
    if math.hypot(pos[0] - centre[0], pos[1] - centre[1]) > radius:
        return False
    return not tall or abs(pos[2] - centre[2]) <= radius / 2


def players_in(snapshot: Snapshot, centre, radius, tall=True) -> list:
    return [p for p in snapshot.players if p.alive and inside(p.pos, centre, radius, tall)]


def front_line(snapshot: Snapshot) -> set:
    """The zone numbers that can change hands now: a zone next to one the
    other side holds.  On Conquer and Control every zone can."""
    owners = {}
    for zone in snapshot.zones:
        owners.setdefault(zone.number, set()).add(zone.team)
    if snapshot.game_type == GAME_CAC:
        return set(owners)
    front = set()
    for number, teams in owners.items():
        for team in TEAMS:
            if teams == {team}:
                continue                     # theirs already
            if any(team in owners.get(near, ()) for near in (number - 1, number + 1)):
                front.add(number)
    return front


def zone_state(zone: Zone, front: set, before: Optional[Zone] = None) -> tuple:
    """(words, tone) for a zone row; tone is "hot", "up", "calm" or ""."""
    if zone.team not in TEAMS:
        return ("Nobody holds it", "calm")
    owner = TEAM_NAMES[zone.team]
    falling = before is not None and before.team == zone.team and zone.secure < before.secure
    rising = before is not None and before.team == zone.team and zone.secure > before.secure
    if zone.enemies > 0 or falling:
        if zone.secure <= 0:
            return ("Open: one touch of the flag takes it", "hot")
        return ("Under attack", "hot")
    if zone.secure < 1.0:
        return (f"{owner} securing it" if rising or zone.friends > 0 else "Not secured", "up")
    return ("On the front line" if zone.number in front else "Secure", "calm" if zone.number in front else "")


def where(player: Player, snapshot: Snapshot) -> str:
    """Where a player is, in a few words, for the players list."""
    if not player.playing:
        return "not in yet"
    if not player.alive:
        return "dead"
    for flag in snapshot.flags:
        if flag.carrier == player.name:
            return "has the ball" if flag.team == 0 else f"has the {TEAM_NAMES[flag.team]} flag"
    for zone in snapshot.zones:
        if inside(player.pos, zone.pos, zone.radius):
            return f"in zone {zone.letter}"
    for hill in snapshot.hills:
        if inside(player.pos, hill.pos, hill.radius, tall=False):
            return "on the hill"
    return ""


def win_rule(snapshot: Snapshot) -> str:
    """How this round is won, in one line."""
    mode = snapshot.mode
    if mode == MODE_ZONES:
        return "Hold every zone to win. When time runs out, the team with more zones wins."
    if mode == MODE_HILL_TEAM and snapshot.game_type == GAME_KOTH:
        # Two teams, but the engine's hill clock is each player's own.
        if snapshot.hill_limit_s is None:
            return ("Joint Ops against Rebels. Each side shows its best player's hill time; "
                    "the longest on the hill when time runs out wins.")
        return (f"Joint Ops against Rebels. First player to hold the hill for "
                f"{clock_text(snapshot.hill_limit_s)} wins; each side shows its best player's time.")
    if mode in (MODE_HILL_TEAM, MODE_HILL_SOLO):
        who = "team" if mode == MODE_HILL_TEAM else "player"
        if snapshot.hill_limit_s is None:
            return f"The {who} longest on the hill when time runs out wins."
        text = f"First {who} to hold the hill for {clock_text(snapshot.hill_limit_s)} wins."
        if mode == MODE_HILL_TEAM and snapshot.hill_delta:
            text += f" Off the hill a team loses {plural(snapshot.hill_delta, 'second')} a second."
        return text
    if mode in (MODE_FLAGS, MODE_FLAG_ME):
        word = "flag" if snapshot.game_type == GAME_CTF else "goal"
        who = "player" if mode == MODE_FLAG_ME else "team"
        goal = snapshot.flag_goal
        if not goal:
            return f"Most {word}s when time runs out wins."
        if goal[1] == goal[2]:
            return f"First {who} to {plural(goal[1], word)} wins."
        return f"Joint Ops need {plural(goal[1], word)}, Rebels need {plural(goal[2], word)}."
    if mode in (MODE_TDM, MODE_DM):
        who = "team" if mode == MODE_TDM else "player"
        if snapshot.score_limit:
            return f"First {who} to {plural(snapshot.score_limit, 'kill')} wins, or most kills when time runs out."
        return "Most kills when time runs out wins."
    if mode == MODE_TARGETS:
        return "Destroy the other side's targets to win."
    if mode == MODE_COOP:
        return "Finish every objective to win."
    return ""


@dataclass(frozen=True)
class Side:
    """One team on the score strip."""
    big: str                  # the number that decides the round
    unit: str
    small: str
    share: Optional[float]    # 0.0 .. 1.0 of the bar, None = no bar for this side


def _team_players(snapshot: Snapshot, team: int) -> list:
    return [p for p in snapshot.players if p.team == team]


def sides(snapshot: Snapshot) -> dict:
    """{1: Side, 2: Side}: what each team shows on the score strip."""
    mode = snapshot.mode
    out = {}
    for team in TEAMS:
        score = snapshot.teams.get(team, TeamScore())
        count = len(_team_players(snapshot, team))
        people = plural(count, "player")
        kills = score.kills if snapshot.from_memory else sum(p.kills for p in _team_players(snapshot, team))
        if mode == MODE_ZONES:
            held = sum(1 for zone in snapshot.zones if zone.team == team)
            total = len(snapshot.zones)
            out[team] = Side(str(held), "zone" if held == 1 else "zones",
                             f"{plural(kills, 'kill')}, {people}", held / total if total else None)
        elif mode == MODE_HILL_TEAM:
            limit = snapshot.hill_limit_s
            on_it = f"{score.holders} on the hill" if score.holders else "nobody on the hill"
            if limit is None:
                out[team] = Side(clock_text(score.hold_s), "held", f"{on_it}, {people}", None)
            else:
                out[team] = Side(clock_text(limit - score.hold_s), "to win", f"{on_it}, {people}",
                                 min(1.0, score.hold_s / limit) if limit else None)
        elif mode == MODE_FLAGS:
            goal = (snapshot.flag_goal or {}).get(team)
            word = "flag" if snapshot.game_type == GAME_CTF else "goal"
            out[team] = Side(str(score.caps), f"of {goal}" if goal else (word if score.caps == 1 else word + "s"),
                             f"{plural(kills, 'kill')}, {people}",
                             min(1.0, score.caps / goal) if goal else None)
        elif mode == MODE_TARGETS:
            goal = (snapshot.target_goal or {}).get(team)
            out[team] = Side(str(score.targets), f"of {goal}" if goal else "targets",
                             f"{plural(kills, 'kill')}, {people}",
                             min(1.0, score.targets / goal) if goal else None)
        else:
            limit = snapshot.score_limit if mode == MODE_TDM else 0
            out[team] = Side(str(kills), f"of {limit}" if limit else ("kill" if kills == 1 else "kills"),
                             people, min(1.0, kills / limit) if limit else None)
    return out


def headline(snapshot: Snapshot) -> str:
    """Who is ahead, in one line, for under the score strip."""
    mode = snapshot.mode
    if mode in (MODE_DM, MODE_HILL_SOLO, MODE_FLAG_ME, MODE_COOP):
        return ""
    a, b = (snapshot.teams.get(team, TeamScore()) for team in TEAMS)
    if mode == MODE_ZONES:
        x, y = (sum(1 for z in snapshot.zones if z.team == t) for t in TEAMS)
        word = "zone"
    elif mode == MODE_HILL_TEAM:
        if a.hold_s == b.hold_s:
            return "Level"
        return (f"{TEAM_NAMES[1 if a.hold_s > b.hold_s else 2]} ahead by "
                f"{clock_text(abs(a.hold_s - b.hold_s))} on the hill")
    elif mode == MODE_FLAGS:
        x, y, word = a.caps, b.caps, "flag" if snapshot.game_type == GAME_CTF else "goal"
    elif mode == MODE_TARGETS:
        x, y, word = a.targets, b.targets, "target"
    else:
        if snapshot.from_memory:
            x, y = a.kills, b.kills
        else:
            x, y = (sum(p.kills for p in _team_players(snapshot, t)) for t in TEAMS)
        word = "kill"
    if x == y:
        return "Level"
    return f"{TEAM_NAMES[1 if x > y else 2]} ahead by {plural(abs(x - y), word)}"


def leaders(snapshot: Snapshot, rows: int = 8) -> list:
    """[(name, big, small)] for the games with no teams, best first."""
    mode = snapshot.mode
    players = [p for p in snapshot.players if p.name]
    if mode == MODE_HILL_SOLO:
        limit = snapshot.hill_limit_s
        players.sort(key=lambda p: (-p.hill_s, p.name.casefold()))
        return [(p.name, clock_text(limit - p.hill_s) if limit is not None else clock_text(p.hill_s),
                 ("to win, " if limit is not None else "held, ") + plural(p.kills, "kill"))
                for p in players[:rows]]
    if mode == MODE_FLAG_ME:
        players.sort(key=lambda p: (-p.caps, -p.kills, p.name.casefold()))
        return [(p.name, str(p.caps), plural(p.kills, "kill")) for p in players[:rows]]
    players.sort(key=lambda p: (-p.kills, p.deaths, p.name.casefold()))
    return [(p.name, str(p.kills), plural(p.deaths, "death")) for p in players[:rows]]


def players_side(snapshot: Snapshot) -> int:
    """The team most players are on (Joint Ops when level): on a co-op map
    the bots on any other team are the enemy."""
    counts = {team: sum(1 for p in snapshot.players if p.team == team) for team in TEAMS}
    return 2 if counts[2] > counts[1] else 1


def enemies_text(count: int) -> str:
    if count <= 0:
        return "No enemies left"
    return "1 enemy left" if count == 1 else f"{count} enemies left"


def objective_state(objective: Objective) -> tuple:
    """(words, tone) for a co-op objective row."""
    if objective.done:
        return ("Done", "up")
    if not objective.shown:
        return ("Not given to the players yet", "")
    return ("To do", "calm")


def flag_name(flag: Flag) -> str:
    return "The ball" if flag.team == 0 else f"{TEAM_NAMES[flag.team]} flag"


def flag_state(flag: Flag) -> tuple:
    """(words, tone) for a flag row."""
    if flag.carrier:
        return (f"Carried by {flag.carrier}", "hot")
    if flag.dropped:
        back = f", back in {clock_text(flag.back_in)}" if flag.back_in is not None else ""
        return (f"Dropped{back}", "up")
    return ("At its base" if flag.team else "Waiting to be picked up", "")


def nearest_bay(flag: Flag, snapshot: Snapshot) -> Optional[float]:
    """Metres from a carried flag to where its carrier scores, or None."""
    if not flag.carrier:
        return None
    bays = [bay for bay in snapshot.bays if bay.team == flag.carrier_team]
    if not bays:
        return None
    return min(math.hypot(flag.pos[0] - bay.pos[0], flag.pos[1] - bay.pos[1]) for bay in bays)


def number_now(snapshot: Snapshot) -> Optional[tuple]:
    """(Joint Ops, Rebels): the two numbers the round graph follows, or None."""
    mode = snapshot.mode
    a, b = (snapshot.teams.get(team, TeamScore()) for team in TEAMS)
    if mode == MODE_ZONES:
        return tuple(sum(z.secure for z in snapshot.zones if z.team == t) for t in TEAMS)
    if mode == MODE_HILL_TEAM:
        return (a.hold_s, b.hold_s)
    if mode in (MODE_FLAGS, MODE_TARGETS):
        return (a.caps, b.caps) if mode == MODE_FLAGS else (a.targets, b.targets)
    if mode == MODE_TDM:
        return (a.kills, b.kills)
    return None


# ---- what just happened --------------------------------------------------------
TONE_JO, TONE_REB, TONE_PLAIN = "jo", "reb", ""
TONE_GOOD, TONE_BAD = "up", "hot"
ENEMY_MARKS = (50, 25, 10, 5, 3, 1, 0)       # co-op: said as the bots left fall to each of these


ROUND_CLOCK_JUMP_S = 60.0   # the round clock going UP by more than this = the round began again


def new_round(before: Optional[Snapshot], now: Snapshot) -> bool:
    """True when ``now`` is not the same round as ``before``: another map or
    game type, or the same map loaded again (the second half of an x2 map, a
    restart), seen as the round clock jumping back up or the co-op mission
    time starting again (review 02-now-playing 6)."""
    if before is None:
        return True
    if before.mission != now.mission or before.game_type != now.game_type:
        return True
    if before.seconds_left is not None and now.seconds_left is not None:
        jump = max(ROUND_CLOCK_JUMP_S, 0.05 * before.seconds_left)
        if now.seconds_left > before.seconds_left + jump:
            return True
    if before.running_s is not None and now.running_s is not None:
        if now.running_s + ROUND_CLOCK_JUMP_S < before.running_s:
            return True
    return False


def _tone(team) -> str:
    return {1: TONE_JO, 2: TONE_REB}.get(team, TONE_PLAIN)


class Feed:
    """``update(snapshot)`` once per read -> [(text, tone), ...] for what
    changed since the last one.  The first picture of a map only remembers."""

    def __init__(self):
        self._last: Optional[Snapshot] = None
        self._attacked: set = set()          # zone numbers whose attack was already said

    def reset(self) -> None:
        self._last, self._attacked = None, set()

    def update(self, snapshot: Snapshot) -> list:
        before, self._last = self._last, snapshot
        if before is None or new_round(before, snapshot):
            # an attack already going on is not news
            self._attacked = {zone.number for zone in snapshot.zones if zone.enemies > 0}
            if before is not None and snapshot.mission:
                if before.mission == snapshot.mission and before.game_type == snapshot.game_type:
                    return [(f"Map started again: {snapshot.mission}", TONE_PLAIN)]
                return [(f"New map: {snapshot.mission}", TONE_PLAIN)]
            return []
        return (self._zones(before, snapshot) + self._hill(before, snapshot)
                + self._flags(before, snapshot) + self._lead(before, snapshot)
                + self._coop(before, snapshot))

    def _coop(self, before, now) -> list:
        if now.mode != MODE_COOP:
            return []
        events = []
        was = {objective.number: objective for objective in before.objectives}
        for objective in now.objectives:
            old = was.get(objective.number)
            if old is None:
                continue
            if objective.done and not old.done:
                events.append((f"Objective done: {objective.text}", TONE_GOOD))
            elif objective.shown and not old.shown and not objective.done:
                events.append((f"New objective: {objective.text}", TONE_PLAIN))
        for text in now.failed:
            if text not in before.failed:
                events.append((f"Failed: {text}", TONE_BAD))
        if before.ai and now.ai and now.ai[0] < before.ai[0]:
            passed = [mark for mark in ENEMY_MARKS if now.ai[0] <= mark < before.ai[0]]
            if passed:
                events.append((enemies_text(now.ai[0]), TONE_PLAIN))
        return events

    def _zones(self, before, now) -> list:
        events = []
        was = {zone.number: zone for zone in before.zones}
        for zone in now.zones:
            old = was.get(zone.number)
            if old is None:
                continue
            if zone.team != old.team:
                self._attacked.discard(zone.number)
                if zone.team in TEAMS:
                    events.append((f"{TEAM_NAMES[zone.team]} took zone {zone.letter}", _tone(zone.team)))
                else:
                    events.append((f"Zone {zone.letter} is nobody's", TONE_PLAIN))
                continue
            if zone.team not in TEAMS:
                continue
            attacker = 3 - zone.team
            if zone.enemies > 0 and zone.number not in self._attacked:
                self._attacked.add(zone.number)
                events.append((f"{TEAM_NAMES[attacker]} are attacking zone {zone.letter} "
                               f"({zone.enemies} inside)", _tone(attacker)))
            elif zone.enemies == 0 and zone.secure >= 1.0:
                self._attacked.discard(zone.number)
            if zone.secure <= 0 < old.secure:
                events.append((f"Zone {zone.letter} is open: {TEAM_NAMES[attacker]} can take it", _tone(attacker)))
            if zone.secure >= 1.0 > old.secure:
                events.append((f"{TEAM_NAMES[zone.team]} secured zone {zone.letter}", _tone(zone.team)))
        return events

    @staticmethod
    def _holder(snapshot) -> Optional[int]:
        """The one team on the hill, 0 when both are, None when nobody is."""
        holding = [team for team in TEAMS if snapshot.teams.get(team, TeamScore()).holders > 0]
        return holding[0] if len(holding) == 1 else (0 if holding else None)

    def _hill(self, before, now) -> list:
        if now.mode != MODE_HILL_TEAM:
            return []
        was, holder = self._holder(before), self._holder(now)
        if holder == was:
            return []
        if holder is None:
            return [("Nobody is on the hill", TONE_PLAIN)]
        if holder == 0:
            return [("The hill is contested", TONE_PLAIN)]
        return [(f"{TEAM_NAMES[holder]} hold the hill", _tone(holder))]

    def _flags(self, before, now) -> list:
        events = []
        if now.mode in (MODE_FLAGS, MODE_FLAG_ME):
            was = {flag.team: flag for flag in before.flags}
            for flag in now.flags:
                old = was.get(flag.team)
                if old is None:
                    continue
                what = flag_name(flag)
                what = what[0].lower() + what[1:] if what.startswith("The") else "the " + what
                if flag.carrier and flag.carrier != old.carrier:
                    events.append((f"{flag.carrier} picked up {what}", _tone(flag.carrier_team)))
                elif old.carrier and not flag.carrier and flag.dropped:
                    events.append((f"{old.carrier} dropped {what}", TONE_PLAIN))
                elif old.dropped and not flag.dropped and not flag.carrier:
                    events.append((f"{what[0].upper()}{what[1:]} is back at its base", TONE_PLAIN))
        if now.mode == MODE_FLAGS:
            word = "captured a flag" if now.game_type == GAME_CTF else "scored"
            for team in TEAMS:
                caps = now.teams.get(team, TeamScore()).caps
                if caps > before.teams.get(team, TeamScore()).caps:
                    goal = (now.flag_goal or {}).get(team)
                    events.append((f"{TEAM_NAMES[team]} {word}" + (f" ({caps} of {goal})" if goal else f" ({caps})"),
                                   _tone(team)))
        return events

    def _lead(self, before, now) -> list:
        if now.mode != MODE_TDM:
            return []
        lead = lambda s: (lambda a, b: 1 if a > b else 2 if b > a else 0)(
            *(s.teams.get(team, TeamScore()).kills for team in TEAMS))
        was, leader = lead(before), lead(now)
        if leader == was or leader == 0:
            return []
        a, b = (now.teams.get(team, TeamScore()).kills for team in TEAMS)
        return [(f"{TEAM_NAMES[leader]} take the lead, {max(a, b)} to {min(a, b)}", _tone(leader))]


__all__ = ["Bay", "Bot", "Feed", "Flag", "Hill", "MatchReader", "Objective", "Player", "Side", "Snapshot",
           "TeamScore", "Zone", "clock_text", "enemies_text", "flag_name", "flag_state", "front_line",
           "game_name", "headline", "inside", "leaders", "mode_of", "nearest_bay", "number_now",
           "objective_state", "plain_snapshot", "players_in", "players_side", "plural", "sides", "where",
           "win_rule", "zone_state"]
