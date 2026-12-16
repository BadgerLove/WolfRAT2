"""Each player's IP and position, read from the Joint Ops server process on this PC.

The admin port never sends an IP or a position, so this is the only way
WolfRAT can see them.  The read needs no elevation when WolfRAT runs as the
same Windows user as the server, and this module never opens the process for
writing.  Slot 0 is the host itself (no network player).

Also read here, for the vote and announcer rules: AAS zone owners, the game
type (values in coop_guard.GAME_TYPES), co-op objectives and AI left, and
CTF / Flagball captures against the win target.  For the phone page's score
card: the hill clocks on King of the Hill and Team King of the Hill.

Addresses and how each was found: WolfRAT vault, Systems/Memory Map.md.
"""

from __future__ import annotations

import socket
import struct
import sys
import time
from dataclasses import dataclass, field
from typing import Optional

from wolfrat import server_process, weather

CAPACITY_VA = 0x24C0CA4
SLOTPTR_VA = 0x24C0CA8
SLOT_STRIDE = 0x188E8
NAME_OFFSET, NAME_LEN = 40, 32
NETPLAYER_OFFSET = 28
IP_OFFSET = 196
# The admin port's player number: the dword at slot+20.  PLAYER LIST prints
# it as '#' (Kong.c L38948: playerStats = slot+72, *(playerStats - 13)), and
# PLAYER PUNT / BAN pick the first slot with [slot+4] set and [slot+20] == #
# (L38998-39006).
SERVER_ID_OFFSET = 20
# The account ID (NovaWorld PCID) the admin PLAYER BAN bans: [slot+28] + 592,
# up to 512 bytes, NUL-ended (Kong.c L39158; copied with a 512 cap, L201367).
# Empty on a LAN server (TAC).  Used only by game_ban's safety check.
PCID_OFFSET, PCID_LEN = 592, 512
ENTITY_OFFSET = 0
POSITION_OFFSET = 4          # three int32: X, Y, Z(height)
MAX_CAPACITY = 256
RETRY_SECONDS = 10
CHECK_SECONDS = 2            # how often a held process is re-matched to the connection
ZONE_CHAIN_VA = 0x24D1EBC
ZONE_TEAM_OFFSET, ZONE_TIER_OFFSET = 354, 538
MAX_ZONES = 64
GAME_TYPE_VA = 0x24D2128
OBJECTIVE_IDS_VA = 0xA7628B     # ids at [1..8]
OBJECTIVES_DONE_VA = 0xAC86F4
MAX_OBJECTIVES = 8
TEAM_SCORE_VA = {1: 0xC87CA8, 2: 0xC87DFC}
CAPS_OFFSET = 4 * (11 + 1)
CTF_GOAL_VA = {1: 0xC8FF00, 2: 0xC8FEFC}
MAX_SCORE_VA = 0x24D2138
GAME_CTF, GAME_FB = 0x10004, 0x10008
NO_LIMIT = 65000
GAME_KOTH, GAME_TKOTH = 0x00001, 0x10001
HILL_GAME_TYPES = (GAME_KOTH, GAME_TKOTH)
HILL_LIMIT_VA = 0x24D2144       # minutes a hill clock must reach; then the delta, in seconds
HILL_NO_LIMIT = 100000          # this and above (or 0 and below) = no hill limit
TEAM_RECORD_VA, TEAM_RECORD_STRIDE = 0xC87B10, 0x154
TEAM_HOLDERS_OFFSET = 0x14C     # live players of the team in the hill zone, then its clock
SLOT_USED_OFFSET, SLOT_STATE_OFFSET = 4, 0x20
STATE_PLAYING = 6
SLOT_ZONE_MASK_OFFSET = 0x15F0C  # bit 0 = inside a hill zone now
SLOT_HILL_OFFSET = 0x170AC      # the player's own hill clock, in seconds
MAX_HILL_SECONDS = 86400
MAX_HOLDERS = 256
AI_GROUPS_VA = 0xA33FA4
AI_GROUP_STRIDE, AI_GROUP_COUNT = 48, 64
AI_INITIAL_OFFSET, AI_LIVE_OFFSET = 4, 8

# Proof that the running exe is the build every address above was traced from
# (review 2026-12-15, Server 28 / Now Playing 4: another build's memory was
# shown as "Live" junk).  The two instructions in Server_PlayerPuntCRCMisMatch
# @0x50F380 (the function the slot chain was read from, Memory Map.md) that
# load the slot table: cmp esi,[0x24C0CA4] @0x50F3A4 and add esi,[0x24C0CA8]
# @0x50F3B6; plus the weather map's own fingerprint (same build, weather.py).
# Bytes read from the untouched TAC exe on 2026-12-15; all 30 Jointops*.exe
# on Dale's box (stock, Steam, TAC, patched, the live server) carry them.
SLOT_FINGERPRINT = (
    (0x0050F3A4, bytes.fromhex("3b35a40c4c02")),
    (0x0050F3B6, bytes.fromhex("0335a80c4c02")),
) + tuple(weather.FINGERPRINT)

NOT_THIS_BUILD = ("This server's exe is not the Joint Ops build WolfRAT's memory map was "
                  "made for, so WolfRAT does not read it (it would only show junk). "
                  "Everything from the admin connection still works.")
ANOTHER_SERVER = "Connected to a different server - switching."


def build_matches(mem) -> bool:
    """True when the process is the build these addresses belong to."""
    try:
        return all(bytes(mem.read(va, len(want))) == want for va, want in SLOT_FINGERPRINT)
    except Exception:
        return False


@dataclass(frozen=True)
class SlotInfo:
    slot: int
    name: str
    ip: str
    pos: Optional[tuple] = None      # (x, y, z) engine units, None when unreadable
    # Not part of equality: older callers compare slots by slot/name/ip/pos.
    server_id: Optional[int] = field(default=None, compare=False)   # the admin port's '#'
    pcid: str = field(default="", compare=False)                     # account ID, '' on LAN / TAC


@dataclass(frozen=True)
class ZoneInfo:
    tier: int
    team: int
    pos: Optional[tuple] = None


@dataclass(frozen=True)
class HillTeam:
    team: int            # 1 Joint Ops, 2 Rebels
    hold_s: int          # where the team's hill clock stands, in seconds
    holders: int         # its live players inside the hill zone now


@dataclass(frozen=True)
class HillPlayer:
    name: str
    hold_s: int          # the player's own hill clock, in seconds
    in_zone: bool


@dataclass(frozen=True)
class HillInfo:
    """The hill clocks: ``teams`` on Team King of the Hill (Joint Ops first),
    ``players`` on King of the Hill."""
    limit_s: Optional[int]       # seconds a clock must reach to win, None = no limit
    delta: int                   # seconds a team's clock loses each second it is off the hill
    teams: tuple = ()
    players: tuple = ()


class LocalServerPlayers:
    """``read()`` -> list of SlotInfo, or [] with ``status`` saying why."""

    def __init__(self, clock=time.time, find=None, open_memory=None, check_build=None):
        self._clock = clock
        self._find = find or weather.find_process_ids
        self._open = open_memory or (lambda pid: weather.ProcessMemory(pid, writable=False))
        # Tests with a fake memory pass check_build=lambda mem: True.
        self._check_build = check_build or (build_matches if open_memory is None
                                            else (lambda _mem: True))
        self._memory = None
        self._pid: Optional[int] = None
        self._held_end = None            # server_process.server_end() when opened
        self._wrong_build_pid: Optional[int] = None
        self._next_try = 0.0
        self._next_check = 0.0
        self.status = "Not looked yet."
        self.available = False

    def _attach(self) -> bool:
        now = self._clock()
        if self._memory is not None:
            # The admin link moved (Disconnect, Connect to another server:
            # server_process.forget()): look again at once, not up to
            # CHECK_SECONDS later, so no read of the old server reaches the
            # new one (review-1215 verify N-S1).
            moved = server_process.server_end() != self._held_end
            if now < self._next_check and not moved:
                return True
            self._next_check = now + CHECK_SECONDS
            try:
                current = self._find()
            except Exception:                    # pragma: no cover - OS oddities
                return True
            # No match right now (map change, reconnecting): keep the process
            # only while the admin link still points at the same server.  A
            # DIFFERENT process, a server on another PC or a Disconnect lets
            # it go: never keep reading the old one (pattern 9).
            if server_process.held_is_current(self._pid, self._held_end, current):
                return True
            self._drop(ANOTHER_SERVER if current else server_process.why_not())
            self._next_try = 0.0
        if now < self._next_try:
            return False
        self._next_try = now + RETRY_SECONDS
        if sys.platform != "win32":
            self.status = "IP reading only works on Windows."
            return False
        try:
            pids = self._find()
        except Exception as exc:                 # pragma: no cover - OS oddities
            self.status = f"Could not list processes: {exc}"
            return False
        if not pids:
            self.status = server_process.why_not()
            return False
        if pids[0] == self._wrong_build_pid:
            self.status = NOT_THIS_BUILD          # checked once per process
            return False
        try:
            memory = self._open(pids[0])
        except Exception as exc:
            self.status = str(exc)
            self._memory = None
            return False
        if not self._check_build(memory):
            try:
                memory.close()
            except Exception:
                pass
            self._wrong_build_pid = pids[0]
            self.status = NOT_THIS_BUILD
            return False
        self._memory, self._pid = memory, pids[0]
        self._held_end = server_process.server_end()
        return True

    def _drop(self, why: str) -> None:
        try:
            if self._memory is not None:
                self._memory.close()
        except Exception:
            pass
        self._memory, self._pid = None, None
        self._held_end = None
        self.status = why
        self.available = False

    @property
    def pid(self) -> Optional[int]:
        return self._pid

    def handle(self):
        """The read-only handle to the connected server, or None (``status``
        says why).  For readers with their own layout (first_blood_memory)."""
        if not self._attach():
            self.available = False
            return None
        return self._memory

    def release(self, why: str) -> None:
        """Close the handle (a read failed, or it is not needed now)."""
        self._drop(why)

    def exe_path(self) -> str:
        if self._memory is None:
            return ""
        try:
            return self._memory.exe_path()
        except Exception:
            return ""

    def read(self) -> list:
        if not self._attach():
            self.available = False
            return []
        mem = self._memory
        try:
            capacity = struct.unpack("<I", mem.read(CAPACITY_VA, 4))[0]
            base = struct.unpack("<I", mem.read(SLOTPTR_VA, 4))[0]
        except Exception as exc:
            self._drop(f"Lost the server process ({exc}).")
            return []
        if not base or capacity == 0 or capacity > MAX_CAPACITY:
            self._drop("The server process does not look like Joint Ops (slot table not found).")
            return []
        found = []
        for index in range(capacity):
            slot = base + index * SLOT_STRIDE
            try:
                head = mem.read(slot, NAME_OFFSET + NAME_LEN)
            except Exception:
                continue
            if not head[4]:
                continue
            name = head[NAME_OFFSET:NAME_OFFSET + NAME_LEN].split(b"\0", 1)[0].decode("latin-1", "replace")
            netplayer = struct.unpack_from("<I", head, NETPLAYER_OFFSET)[0]
            server_id = struct.unpack_from("<i", head, SERVER_ID_OFFSET)[0]
            ip = ""
            pcid = ""
            if netplayer:
                try:
                    raw = mem.read(netplayer + IP_OFFSET, 4)
                    if any(raw):
                        ip = socket.inet_ntoa(raw)
                except Exception:
                    ip = ""
                try:
                    raw_id = bytes(mem.read(netplayer + PCID_OFFSET, PCID_LEN))
                    pcid = raw_id.split(b"\0", 1)[0].decode("latin-1", "replace")
                except Exception:
                    pcid = ""
            entity = struct.unpack_from("<I", head, ENTITY_OFFSET)[0]
            pos = None
            if entity:
                try:
                    pos = struct.unpack("<iii", mem.read(entity + POSITION_OFFSET, 12))
                except Exception:
                    pos = None
            found.append(SlotInfo(index, name, ip, pos, server_id=server_id, pcid=pcid))
        self.available = True
        self.status = f"Reading IPs from the connected server (process {self._pid})."
        return found


    def read_zones(self) -> list:
        """Every AAS zone on the current map, or [] (non-AAS map or no process)."""
        if not self._attach():
            return []
        mem = self._memory
        try:
            begin = struct.unpack("<I", mem.read(ZONE_CHAIN_VA + 44, 4))[0]
            end = struct.unpack("<I", mem.read(ZONE_CHAIN_VA + 48, 4))[0]
        except Exception:
            return []
        if not begin or end < begin or (end - begin) > 4 * MAX_ZONES:
            return []
        zones = []
        for address in range(begin, end, 4):
            try:
                entry = struct.unpack("<I", mem.read(address, 4))[0]
                entity = struct.unpack("<I", mem.read(entry, 4))[0] if entry else 0
                if not entity:
                    continue
                team = mem.read(entity + ZONE_TEAM_OFFSET, 1)[0]
                tier = mem.read(entity + ZONE_TIER_OFFSET, 1)[0]
                pos = struct.unpack("<iii", mem.read(entity + POSITION_OFFSET, 12))
            except Exception:
                continue
            zones.append(ZoneInfo(tier, team, pos))
        return zones


    def read_game_type(self) -> Optional[int]:
        """The running game type (coop_guard.GAME_TYPES), or None with no process."""
        if not self._attach():
            return None
        try:
            return struct.unpack("<I", self._memory.read(GAME_TYPE_VA, 4))[0]
        except Exception:
            return None


    def read_team_caps(self, game_type) -> Optional[dict]:
        """{1: Joint Ops captures, 2: Rebels captures} on CTF / Flagball, else None."""
        if game_type not in (GAME_CTF, GAME_FB) or not self._attach():
            return None
        try:
            return {t: struct.unpack("<i", self._memory.read(va + CAPS_OFFSET, 4))[0]
                    for t, va in TEAM_SCORE_VA.items()}
        except Exception:
            return None

    def _cap_numbers(self) -> tuple:
        """(captures, CTF targets, Flagball target) as the server holds them now."""
        dword = lambda va: struct.unpack("<i", self._memory.read(va, 4))[0]
        caps = {t: dword(va + CAPS_OFFSET) for t, va in TEAM_SCORE_VA.items()}
        goal = {t: dword(va) for t, va in CTF_GOAL_VA.items()}
        return caps, goal, dword(MAX_SCORE_VA)

    def read_caps_to_go(self, game_type) -> Optional[int]:
        """caps_to_go() from the live server, None off CTF/Flagball."""
        if game_type not in (GAME_CTF, GAME_FB) or not self._attach():
            return None
        try:
            caps, goal, max_score = self._cap_numbers()
        except Exception:
            return None
        return caps_to_go(game_type, caps, goal, max_score)

    def read_cap_goals(self, game_type) -> Optional[dict]:
        """cap_goals() from the live server, None off CTF/Flagball."""
        if game_type not in (GAME_CTF, GAME_FB) or not self._attach():
            return None
        try:
            _caps, goal, max_score = self._cap_numbers()
        except Exception:
            return None
        return cap_goals(game_type, goal, max_score)

    def read_hill(self, game_type) -> Optional[HillInfo]:
        """The hill clocks on King of the Hill / Team King of the Hill, else None.
        None too when a value read makes no sense: better no card than a wrong one."""
        if game_type not in HILL_GAME_TYPES or not self._attach():
            return None
        mem = self._memory
        try:
            limit, delta = struct.unpack("<ii", mem.read(HILL_LIMIT_VA, 8))
            if game_type == GAME_TKOTH:
                teams = []
                for team in (1, 2):
                    record = TEAM_RECORD_VA + TEAM_RECORD_STRIDE * team
                    holders, clock = struct.unpack("<ii", mem.read(record + TEAM_HOLDERS_OFFSET, 8))
                    teams.append(HillTeam(team, clock, holders))
                return hill_info(limit, delta, teams=teams)
            capacity = struct.unpack("<I", mem.read(CAPACITY_VA, 4))[0]
            base = struct.unpack("<I", mem.read(SLOTPTR_VA, 4))[0]
            if not base or capacity == 0 or capacity > MAX_CAPACITY:
                return None
            players = []
            for index in range(1, capacity):         # slot 0 is the host
                slot = base + index * SLOT_STRIDE
                head = mem.read(slot, NAME_OFFSET + NAME_LEN)
                if not head[SLOT_USED_OFFSET]:
                    continue
                name = head[NAME_OFFSET:NAME_OFFSET + NAME_LEN].split(b"\0", 1)[0].decode("latin-1", "replace")
                playing = struct.unpack_from("<I", head, SLOT_STATE_OFFSET)[0] == STATE_PLAYING
                mask = struct.unpack("<I", mem.read(slot + SLOT_ZONE_MASK_OFFSET, 4))[0]
                clock = struct.unpack("<i", mem.read(slot + SLOT_HILL_OFFSET, 4))[0]
                players.append(HillPlayer(name, clock, playing and bool(mask & 1)))
            return hill_info(limit, delta, players=players)
        except Exception:
            return None

    def read_ai_left(self) -> Optional[tuple]:
        """ai_left() from the live server."""
        if not self._attach():
            return None
        try:
            table = self._memory.read(AI_GROUPS_VA, AI_GROUP_STRIDE * AI_GROUP_COUNT)
        except Exception:
            return None
        return ai_left(table)

    def read_objectives(self) -> Optional[tuple]:
        """(done, total) for the co-op mission's objectives, or None."""
        if not self._attach():
            return None
        try:
            ids = self._memory.read(OBJECTIVE_IDS_VA, MAX_OBJECTIVES + 1)
            done_mask = struct.unpack("<I", self._memory.read(OBJECTIVES_DONE_VA, 4))[0]
        except Exception:
            return None
        return count_objectives(ids, done_mask)


def caps_to_go(game_type, caps: dict, ctf_goal: dict, max_score: int):
    """Fewest flags (CTF) or goals (Flagball) any team still needs, or None."""
    if game_type == GAME_CTF:
        left = [ctf_goal[t] - caps[t] for t in (1, 2) if ctf_goal.get(t, 0) > 0]
        return max(0, min(left)) if left else None
    if game_type == GAME_FB:
        if not 0 < max_score < NO_LIMIT:
            return None
        return max(0, max_score - max(caps.values()))
    return None


def cap_goals(game_type, ctf_goal: dict, max_score: int) -> Optional[dict]:
    """{1: n, 2: n}: the flags (CTF) or goals (Flagball) each team needs to win,
    or None when there is no target."""
    if game_type == GAME_CTF:
        goals = {t: int(ctf_goal.get(t, 0)) for t in (1, 2)}
        return goals if all(0 < n < NO_LIMIT for n in goals.values()) else None
    if game_type == GAME_FB:
        return {1: int(max_score), 2: int(max_score)} if 0 < max_score < NO_LIMIT else None
    return None


def hill_info(limit_minutes: int, delta: int, teams=(), players=()) -> Optional[HillInfo]:
    """HillInfo from the numbers as read, or None when one of them cannot be
    right (a clock below 0 or over a day, more holders than slots, a delta
    below 0 or over a day)."""
    clocks = [t.hold_s for t in teams] + [p.hold_s for p in players]
    if any(not 0 <= clock <= MAX_HILL_SECONDS for clock in clocks):
        return None
    if any(not 0 <= t.holders <= MAX_HOLDERS for t in teams):
        return None
    if not 0 <= delta <= MAX_HILL_SECONDS:
        return None
    limit_s = 60 * limit_minutes if 0 < limit_minutes < HILL_NO_LIMIT else None
    return HillInfo(limit_s, int(delta), tuple(teams), tuple(players))


def ai_left(table: bytes):
    """(alive, at start) summed over the mission's groups, or None without AI."""
    alive = start = 0
    for group in range(1, AI_GROUP_COUNT):
        base = group * AI_GROUP_STRIDE
        initial = struct.unpack_from("<i", table, base + AI_INITIAL_OFFSET)[0]
        live = struct.unpack_from("<i", table, base + AI_LIVE_OFFSET)[0]
        if initial > 0:
            start += initial
            alive += min(max(live, 0), initial)
    return (alive, start) if start else None


def count_objectives(ids: bytes, done_mask: int) -> tuple:
    """Walk slots 1..8 the way the in-game objectives list does."""
    total = done = 0
    for n in range(1, MAX_OBJECTIVES + 1):
        if ids[n] in (0, 255):
            break
        total += 1
        if done_mask & (1 << n):
            done += 1
    return done, total


def ips_by_name(slots) -> dict:
    """name -> ip for every slot that has both (the host has neither)."""
    return {s.name: s.ip for s in slots if s.name and s.ip}


def positions_by_name(slots) -> dict:
    """name -> (x, y, z) for every slot with a readable entity."""
    return {s.name: s.pos for s in slots if s.name and s.pos}
