"""Match records for the player rating (MMR): every round on the server WolfRAT is connected
to goes into wolfrat_matches.db (Dale 2026-12-11: "Collector was made for WR compatibility so
it needs to start running as part of it").

This is the collector that has run beside our own server since 2026-11-29
(Jointops_64Hz/mmr/mmr_collector.py + mmr_core.py), moved into WolfRAT.  ``mmr_core.py`` here is
that file unchanged, so the database is the same one, table for table.  It only collects: no
rating is worked out here.

Read-only on the server: the process comes from ``jo_players.LocalServerPlayers`` (the server
WolfRAT's own admin connection goes to, opened with read rights only), so nothing here can
change the game.  It runs on its own thread with its own database connection, so a slow disk
never holds up the window.  It needs WolfRAT on the server's PC, like every memory feature.

Before anything is read the server exe is checked the way memory_feed.py checks it
(``chat_code_matches``): another build is never read.

Where each address comes from (Jointops.exe.kong.c = the WolfRAT vault's decompile):
- Player slots, the name, counters, team, join tick, hill seconds, IP: keep_stats.py /
  jo_players.py and the WolfRAT vault 'Memory Map'.
- Alive byte, ping, mission name, weapon names, the killer at entity+0x178: the live map recorder
  (vault 'Spectator Viewer'), which has run on these since 2026-11-03.
- Round-over latch 0x24C1928 (map_weapons.ROUND_OVER_FLAG), winner 0x24C1924 g_RoundWinningTeam,
  the end board's copy 0x24C1970 g_EndRoundWinnerTeam, draw flag 0x24CFDB0 g_EndRoundDrawFlag:
  Server_ProcessRoundEnd, kong.c line 265976.
- Round time left 0x24C1958, score limit 0x24D2134, kill limit 0x24D2138: Server_CheckWinConditions,
  kong.c line 269931 (the names are Kong's; the units of the time are not checked).
- Team records 0xC87B10 + 0x154 x team, score block at +0x44, hill at +0x14C / +0x150, AAS zones
  from the chain at 0x24D1EBC, zone team at entity+0x162: WolfRAT vault 'Memory Map'.
"""

from __future__ import annotations

import math
import os
import struct
import threading
import time
from typing import Callable, Optional

from wolfrat import jo_players, mmr_alts, mmr_core, mmr_rating, mmr_teamplay, server_process
from wolfrat.mmr_rating import Ratings
from wolfrat.memory_feed import chat_code_matches
from wolfrat.mmr_core import COUNTERS, Frame, Player

DATABASE_FILE = "wolfrat_matches.db"
SALT_FILE = "wolfrat_matches_salt.bin"      # scrambles the IPs; never leaves this folder

FAST_EVERY, FULL_EVERY = 0.2, 1.0  # deaths 5x a second, everything else once a second
IDLE_EVERY = 1.0                   # no server to read
KILL_WAIT = 1.0                    # seconds to wait for the killer pointer after a death (as the recorder)
OPEN_RETRY = 60.0                  # the database could not be opened / another WolfRAT has it
ERROR_RETRY = 30.0
ERRORS_BEFORE_REOPEN = 5
ZONES_EVERY = 5.0                  # how often the zones held are read for the team balance
JOIN_KEEP = 60.0                   # how long a player counts as having just joined (joining())
JOIN_GAP = 5.0                     # no look at the server for this long: who is on then did not just join
COUNT_EVERY = 30.0                 # how often the "rounds kept" number in the status is counted again

SLOT_HEAD = 0x1A4                  # up to and including the team byte
ACTIVE, LOCAL, NETPLAYER, STATE, NAME, NAME_LEN = 4, 5, 28, 32, 40, 32
STATS = 72 + 4                     # dword 1 of the stats record
TEAM = 416
HILL = 94380                       # then the join tick at 94384
PING = 0x170C0
ALIVE = 0x178E0
SPECTATOR = 0x188D7                # Game_CountAlivePlayersPerTeam @0x5001C0 skips a slot with this set (Memory
                                   # Map, KOTH section); not seen live yet, so it is only recorded, never acted on
IP = 196                           # in the CNetPlayer
ENT_TEAM, ENT_HP, ENT_ATTACKER, ENT_WEAPON, ENT_NAME = 354, 0x11E, 0x178, 0x2B0, 0xF4
MISSION_VA = 0x24D1F3E
ADM_DEFS_VA, ADM_STRIDE, ADM_NAME = 0x24E7FE0, 1120, 20
AMMO_NAME = 144
ROUND_OVER_VA, WINNER_VA, END_WINNER_VA, DRAW_VA = 0x24C1928, 0x24C1924, 0x24C1970, 0x24CFDB0
TIME_LEFT_VA, SCORE_LIMIT_VA, KILL_LIMIT_VA = 0x24C1958, 0x24D2134, 0x24D2138
TEAM_RECORDS_VA, TEAM_RECORD_SIZE, TEAM_SCORE, TEAM_HILL = 0xC87B10, 0x154, 0x44, 0x14C
ZONE_CHAIN_VA, ZONES_MAX, ZONE_TEAM = 0x24D1EBC, 64, 0x162

NOT_THIS_BUILD = ("the server exe is not the build WolfRAT's memory reads were checked against, "
                  "so no match records are kept for it")


def cstr(b):
    return bytes(b).split(b'\0', 1)[0].decode('latin-1', 'replace')


def mission_name(b):
    """Cut at the file ending: a 32-character name has no 0 after it (recorder.py, 11-18)."""
    s = cstr(b)
    low = s.lower()
    ends = [low.find(e) + 4 for e in ('.bms', '.npj', '.npz') if e in low]
    return s[:min(ends)] if ends else s


def metres(v):
    return round(v / 65536.0, 2)


class _Mem:
    """The server's read-only handle with every failed read as OSError: what the reads below
    and mmr_core expect (weather.ProcessMemory raises its own WeatherError)."""

    def __init__(self, memory):
        self._memory = memory

    def read(self, address, size):
        try:
            return bytes(self._memory.read(address, size))
        except OSError:
            raise
        except Exception as exc:
            raise OSError(str(exc)) from None

    def u32(self, address):
        return struct.unpack('<I', self.read(address, 4))[0]


class Reader:
    """Looks at the server: ``frame()`` once a second, ``deaths()`` five times a second."""

    def __init__(self, salt, players=None, port: Optional[Callable[[], int]] = None, log=lambda _text: None):
        self.salt = salt
        # Global TAC numbers (global_stats.py): told a new session's name, raw address and scrambled
        # address once, when the slot is first read.  The raw address is never kept here.
        self.on_address: Optional[Callable] = None
        self._players = players if players is not None else jo_players.LocalServerPlayers()
        self._port = port if port is not None else _admin_port
        self._log = log
        self.mem, self.pid = None, None
        self._checked_pid = None     # the process whose exe has been checked
        self.why = "Not looked yet."
        self._forget()

    def _forget(self):
        self.weapons = {}
        self.ips = {}              # player key -> hash
        self.info = {}             # slot index -> (name, key, ping) from the last full look
        self.bodies = {}           # player key -> True when the slot has a body (its first dword)
        self.alive, self.pending, self.spawned = {}, {}, {}

    def attach(self):
        handle = self._players.handle()
        if handle is None:
            self._gone(self._players.status or "No server process on this PC.")
            return False
        pid = self._players.pid
        if pid != self.pid:
            self._forget()
        if self._checked_pid != pid:
            if not chat_code_matches(handle):
                self._players.release("not the Joint Ops build these addresses are for")
                self._gone(NOT_THIS_BUILD)
                return False
            self._checked_pid = pid
            self._log('watching the server, process %s' % pid)
        self.mem, self.pid = _Mem(handle), pid
        self.why = ""
        return True

    def _gone(self, why):
        if self.mem is not None:
            self._log('lost the server (process %s)' % self.pid)
        self.mem, self.pid = None, None
        self.why = why

    def detach(self, why="Lost the server process."):
        """A read failed, or records are not wanted now: let go of the process."""
        if self.mem is not None or self._players.pid is not None:
            self._players.release(why)
        self._checked_pid = None
        self._gone(why)

    def weapon(self, index):
        if index not in self.weapons:
            try:
                self.weapons[index] = cstr(self.mem.read(ADM_DEFS_VA + index * ADM_STRIDE + ADM_NAME, 32))
            except OSError:
                self.weapons[index] = ''
        return self.weapons[index]

    def slots(self):
        m = self.mem
        capacity, base = m.u32(jo_players.CAPACITY_VA), m.u32(jo_players.SLOTPTR_VA)
        if not base or not capacity or capacity > jo_players.MAX_CAPACITY:
            return 0, 0
        return capacity, base

    # ---- once a second ---------------------------------------------------------------------------

    def frame(self, now):
        """Everything the tracker needs, or None when there is no server."""
        if not self.attach():
            return None
        m = self.mem
        try:
            capacity, base = self.slots()
            mission = mission_name(m.read(MISSION_VA, 64))
            game = m.u32(jo_players.GAME_TYPE_VA)
            over, winner, end_winner = m.u32(ROUND_OVER_VA), m.u32(WINNER_VA), m.u32(END_WINNER_VA)
            draw = m.read(DRAW_VA, 1)[0]
            remaining = struct.unpack('<i', m.read(TIME_LEFT_VA, 4))[0]
            score_limit, kill_limit = m.u32(SCORE_LIMIT_VA), m.u32(KILL_LIMIT_VA)
        except OSError:
            self.detach()
            return None
        players, info, bodies = [], {}, {}
        for index in range(1, capacity):            # slot 0 is the host itself
            slot = base + index * jo_players.SLOT_STRIDE
            try:
                head = m.read(slot, SLOT_HEAD)
                if not head[ACTIVE] or head[LOCAL]:
                    continue
                # The slot's body (entity) pointer: its first dword (Server_PlayerAdd, kong.c
                # 271777-271778), from the bytes already read.  For the team balance: nobody is
                # placed before it is there (review 2026-12-15 04-players 5 / B14).
                body = struct.unpack_from('<I', head, 0)[0] != 0
                netplayer = struct.unpack_from('<I', head, NETPLAYER)[0]
                if not netplayer:                   # bots have no network player (keep_stats.py)
                    continue
                name = cstr(head[NAME:NAME + NAME_LEN])
                if not name:
                    continue
                hill, joined = struct.unpack('<iI', m.read(slot + HILL, 8))
                ping = m.u32(slot + PING)
                spectator = m.read(slot + SPECTATOR, 1)[0]
            except OSError:
                continue
            key = '%d:%d' % (index, joined)
            if key not in self.ips:
                try:
                    raw_ip = m.read(netplayer + IP, 4)
                    self.ips[key] = mmr_core.ip_hash(raw_ip, self.salt)
                except OSError:
                    raw_ip = None
                    self.ips[key] = ''
                if raw_ip is not None and self.on_address is not None and self.ips[key]:
                    try:
                        self.on_address(name, bytes(raw_ip), self.ips[key])
                    except Exception:
                        pass
                raw_ip = None
            players.append(Player(index, name, struct.unpack_from('<i', head, STATE)[0], head[TEAM], joined,
                                  struct.unpack_from('<%di' % COUNTERS, head, STATS), hill, ping, self.ips[key],
                                  1 if spectator else 0))
            info[index] = (name, key, ping)
            bodies[key] = body
        self.info, self.bodies = info, bodies
        if len(self.ips) > 512:
            self.ips = {p.key: p.ip for p in players}
        return Frame(now, '%d:%d' % (self._port(), self.pid), mission, game, 1 if over else 0, players, winner,
                     end_winner, draw, remaining, score_limit, kill_limit, self.extra)

    def extra(self):
        """Zones held by each team and both teams' score records: read when the tracker asks (ticks, round end)."""
        m = self.mem
        if m is None:
            raise OSError('no server')
        zones, total = {}, 0
        begin, end = m.u32(ZONE_CHAIN_VA + 44), m.u32(ZONE_CHAIN_VA + 48)
        if begin and begin <= end and end - begin <= 4 * ZONES_MAX:
            for p in range(begin, end, 4):
                try:
                    entry = m.u32(p)
                    entity = m.u32(entry) if entry else 0
                    if not entity:
                        continue
                    team = m.read(entity + ZONE_TEAM, 1)[0]
                except OSError:
                    continue
                total += 1
                zones[team] = zones.get(team, 0) + 1
        out = {'zones': zones, 'zones_total': total}
        for team in (1, 2):
            record = TEAM_RECORDS_VA + TEAM_RECORD_SIZE * team
            score = struct.unpack('<44i', m.read(record + TEAM_SCORE, 176))
            on_hill, hill_seconds = struct.unpack('<ii', m.read(record + TEAM_HILL, 8))
            out['team%d' % team] = {'score': list(score), 'on_hill': on_hill, 'hill_seconds': hill_seconds}
        return out

    # ---- five times a second: who has just died, and who did it -----------------------------------

    def deaths(self, now, game):
        """Kill rows for the deaths that have a killer by now (the recorder's way: victim entity+0x178)."""
        m = self.mem
        if not m:
            return []
        try:
            capacity, base = self.slots()
        except OSError:
            return []
        bodies = {}                                # entity -> slot index
        for index in self.info:
            if index >= capacity:
                continue
            slot = base + index * jo_players.SLOT_STRIDE
            try:
                head = m.read(slot, 0x24)
                entity, state = struct.unpack_from('<I', head, 0)[0], struct.unpack_from('<I', head, STATE)[0]
                if not head[ACTIVE] or not entity or state != mmr_core.IN_MATCH:
                    self.alive.pop(index, None)
                    self.pending.pop(index, None)
                    continue
                alive = m.read(slot + ALIVE, 1)[0]
            except OSError:
                continue
            bodies[entity] = index
            was = self.alive.get(index)
            self.alive[index] = alive
            if was and not alive:
                self.pending[index] = now
            elif alive and not was:
                self.spawned[index] = now
        out = []
        for index, when in list(self.pending.items()):
            if index not in self.info:
                self.pending.pop(index, None)
                continue
            slot = base + index * jo_players.SLOT_STRIDE
            try:
                entity = m.u32(slot)
                e = m.read(entity, 0x2B4)
            except OSError:
                self.pending.pop(index, None)
                continue
            attacker, ammo = struct.unpack_from('<II', e, ENT_ATTACKER)
            if not attacker and now - when < KILL_WAIT:
                continue
            self.pending.pop(index, None)
            name, _, ping = self.info[index]
            vx, vy, vz = struct.unpack_from('<iii', e, 4)
            row = {'t': when, 'how': 'died', 'victim_lower': name.lower(), 'victim': name, 'victim_team': e[ENT_TEAM],
                   'victim_ping': ping, 'vx': metres(vx), 'vy': metres(vy), 'vz': metres(vz),
                   'victim_weapon': self.weapon(struct.unpack_from('<I', e, ENT_WEAPON)[0] & 0xFF),
                   'victim_alive_s': round(when - self.spawned[index], 1) if index in self.spawned else None}
            if ammo:
                try:
                    row['ammo'] = cstr(m.read(ammo + AMMO_NAME, 32))
                except OSError:
                    pass
            if attacker == entity:
                row['how'] = 'suicide'
            elif attacker in bodies:
                killer = bodies[attacker]
                kname, _, kping = self.info[killer]
                row.update(killer_lower=kname.lower(), killer=kname, killer_ping=kping,
                           killer_alive_s=round(when - self.spawned[killer], 1) if killer in self.spawned else None)
                try:
                    k = m.read(attacker, 0x2B4)
                    kx, ky, kz = struct.unpack_from('<iii', k, 4)
                    row.update(killer_team=k[ENT_TEAM], kx=metres(kx), ky=metres(ky), kz=metres(kz),
                               killer_hp=struct.unpack_from('<h', k, ENT_HP)[0],
                               weapon=self.weapon(struct.unpack_from('<I', k, ENT_WEAPON)[0] & 0xFF),
                               distance_m=round(math.dist((kx, ky, kz), (vx, vy, vz)) / 65536.0, 1))
                    raw = struct.unpack('<%di' % COUNTERS,
                                        m.read(base + killer * jo_players.SLOT_STRIDE + STATS, 4 * COUNTERS))
                    named = mmr_core.NAMED
                    row.update(killer_kills_raw=raw[named['kills'] - 1], killer_headshots_raw=raw[named['headshots'] - 1],
                               killer_multi_raw=raw[named['multi_kills'] - 1], killer_knife_raw=raw[named['knife_kills'] - 1])
                except OSError:
                    pass
                # DM, KOTH and Flag Me put everybody on team 1: only game types with 0x10000 have teams (recorder.py)
                same = game & 0x10000 and row['victim_team'] and row.get('killer_team') == row['victim_team']
                row['how'] = 'teamkill' if same else 'kill'
            elif attacker:                          # not a player: AI, or something else with a name
                try:
                    row['killer'] = cstr(m.read(attacker + ENT_NAME, 32)) or 'AI'
                except OSError:
                    row['killer'] = 'AI'
                row['how'] = 'ai'
            out.append(row)
        return out


def _admin_port() -> int:
    """The admin port of the server WolfRAT is connected to (0 = not known)."""
    ends = server_process.endpoint()
    return int(ends[3]) if ends else 0


def load_salt(folder):
    path = os.path.join(folder, SALT_FILE)
    if not os.path.exists(path):
        # Written whole or not at all (temp file + swap): a crash at the first
        # start can no longer leave an empty salt (review-1215 17-core pattern 1).
        tmp = path + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(os.urandom(32))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    with open(path, 'rb') as f:
        return f.read()


def only_one(db_path):
    """Two collectors on one database would count every round twice: hold a lock file, or None."""
    lock = open(db_path + '.lock', 'a+')
    try:
        import msvcrt
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except ImportError:                    # not Windows (tests): nothing to share the folder with
        return lock
    except OSError:
        lock.close()
        return None
    return lock


class MatchCollector:
    """The collector thread.  ``status`` always says, in plain words, what it is doing or why it
    is not doing it (the Players tab shows it)."""

    def __init__(self, folder: str, log: Callable[[str], None] = lambda _text: None,
                 quiet: Callable[[], bool] = lambda: False, players=None,
                 clock: Callable[[], float] = time.time) -> None:
        self._folder = folder
        self._db_path = os.path.join(folder, DATABASE_FILE)
        self._log = log
        self._quiet = quiet
        self._players = players
        self._clock = clock
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._db = self._tracker = self._reader = self._lock = None
        self._rounds_kept: Optional[int] = None
        self._counted_at = 0.0
        self._rated_round = None      # tracker.closed at the last fit
        self.ratings: Optional[Ratings] = None     # the last fit, None until the records are open
        # Linked names (mmr_alts.py): the owner's word, and the grouping of the last fit.
        self.alts = mmr_alts.AltBook(os.path.join(folder, mmr_alts.SETTINGS_FILE))
        self.links: Optional[mmr_alts.Links] = None
        self.names: dict = {}         # name_lower -> the name as the player writes it (last fit)
        self._alts_version = -1
        self._ip_rows = -1
        # What goes into the rating (the Match records box sets these through configure()).
        self.team_play = True         # revives and zone captures count (mmr_teamplay.py)
        self.maps_out: frozenset = frozenset()     # map file names (lower case) left out of the rating
        self._settings_version = 0
        # How the round being kept stands, for the team balance: (round id, kills by side, zones by side).
        self._live: Optional[tuple] = None
        self._zones, self._zones_at, self._zones_round = (0, 0), 0.0, None
        self._arrived: dict = {}      # name_lower -> when first seen on the server (this WolfRAT run)
        # Players who took a slot in the last JOIN_KEEP seconds, for the team balance (joining()).
        self._joins: dict = {}        # name_lower -> (when the slot was first seen, slot key, slot state)
        self._join_keys: set = set()  # every slot key seen on this server process
        self._join_server, self._join_looked = None, 0.0
        self._rated_settings = -1
        self.team_stats: dict = {}    # main name -> [seconds, revives, captures] (last fit)
        self.map_kills: dict = {}     # map file name -> kills kept on it (last fit; for the Maps window)
        self.enabled = True
        self.status = "Not started."
        # Global TAC numbers (global_stats.GlobalLink): with 'Use global TAC MMR' ticked, ratings,
        # links, names, team_stats and map_kills read the hub's numbers; the local ones are still
        # worked out (local_ratings ...) so unticking falls back at once.
        self.global_link = None
        self._playing_keys: dict = {}       # slot key -> name (lower case) at the last look

    # ---- the numbers the features read (the hub's with global MMR on, else this PC's) ----------
    def _global_view(self):
        link = getattr(self, "global_link", None)
        if link is None:
            return None
        try:
            return link.view_mmr()
        except Exception:
            return None

    @property
    def ratings(self) -> Optional[Ratings]:
        view = self._global_view()
        return view.ratings if view is not None else self.local_ratings

    @ratings.setter
    def ratings(self, value) -> None:
        self.local_ratings = value

    @property
    def links(self):
        view = self._global_view()
        return view.links if view is not None else self.local_links

    @links.setter
    def links(self, value) -> None:
        self.local_links = value

    @property
    def names(self) -> dict:
        view = self._global_view()
        return view.names if view is not None else self.local_names

    @names.setter
    def names(self, value) -> None:
        self.local_names = value

    @property
    def team_stats(self) -> dict:
        view = self._global_view()
        return view.team_stats if view is not None else self.local_team_stats

    @team_stats.setter
    def team_stats(self, value) -> None:
        self.local_team_stats = value

    @property
    def map_kills(self) -> dict:
        view = self._global_view()
        return view.map_kills if view is not None else self.local_map_kills

    @map_kills.setter
    def map_kills(self, value) -> None:
        self.local_map_kills = value

    @property
    def links_managed_centrally(self) -> bool:
        """True while the Linked names window shows the hub's links (read-only)."""
        return self._global_view() is not None

    def link_history(self) -> list:
        """[(when, what, name, other name)], newest first: the hub's with global MMR on."""
        view = self._global_view()
        return list(view.link_history) if view is not None else self.alts.history()

    @property
    def database_path(self) -> str:
        return self._db_path

    # ---- life --------------------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wolfrat-match-records", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=3.0)
        self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            wait = ERROR_RETRY
            try:
                if self._open():
                    self._loop()
                else:
                    wait = OPEN_RETRY
            except Exception as exc:                     # never let the thread die
                self._say('match records stopped by an error, trying again in %d s: %r' % (ERROR_RETRY, exc))
            finally:
                self._close()
            self._stop.wait(wait)

    def _say(self, text: str) -> None:
        self.status = text[:1].upper() + text[1:]
        try:
            self._log(text)
        except Exception:
            pass

    def _open(self) -> bool:
        self._lock = only_one(self._db_path)
        if self._lock is None:
            self.status = "Another WolfRAT is already keeping the match records in this folder."
            return False
        self._db = mmr_core.open_db(self._db_path)
        self._tracker = mmr_core.Tracker(self._db, self._log)
        self._reader = Reader(load_salt(self._folder), players=self._players, log=self._log)
        self._reader.on_address = self._address
        self._rounds_kept, self._counted_at = None, 0.0
        self._rate()
        return True

    def _rate(self) -> None:
        """Work the ratings out again from every duel kept (mmr_rating.py).  Done when the
        records open and after each round that closes; a failure keeps the last ones."""
        self._rated_round = self._tracker.closed
        self._alts_version = self.alts.version
        self._rated_settings = self._settings_version
        team_play, maps_out = self.team_play, self.maps_out
        try:
            self._ip_rows = self._count_ip_rows()
            duels = mmr_rating.load_duels(self._db, maps_out)
            links = mmr_alts.from_db(self._db, self.alts, mmr_rating.duel_counts(duels), self._clock())
            stats = mmr_teamplay.load(self._db, links.main, maps_out)
            team = mmr_teamplay.points(stats) if team_play else None
            ratings = Ratings.from_duels(duels, before=self.local_ratings, main=links.main, team=team)
            names = dict(self._db.execute('SELECT name_lower, name FROM players'))
            map_kills = dict(self._db.execute(
                "SELECT r.mission, COUNT(*) FROM kills k JOIN rounds r ON r.id = k.round_id"
                " WHERE k.how = 'kill' AND r.mission <> '' GROUP BY r.mission"))
            self.names, self.links, self.team_stats, self.map_kills = names, links, stats, map_kills
            self.ratings = ratings
            self.alts.note(links)
        except Exception as exc:
            self._say('match records: the ratings could not be worked out (%r)' % (exc,))

    def _address(self, name: str, raw_ip: bytes, local_hash: str) -> None:
        """A new session's address, from the reader (collector thread): to the hub, once."""
        link = self.global_link
        if link is not None:
            link.on_address(name, raw_ip, local_hash)

    def _leavers(self, frame) -> None:
        """A player who has played in the open round and is gone now: the round so far goes to the
        hub at once (global_stats.GlobalLink.on_leave), so his numbers are current if he joins
        another server.  The round's final upload replaces it."""
        tracker = self._tracker
        current = tracker.round if tracker is not None else None
        now_keys = {p.key: p.name.lower() for p in frame.players} if frame is not None else {}
        gone = {name for key, name in self._playing_keys.items() if key not in now_keys}
        self._playing_keys = now_keys
        link = self.global_link
        if not gone or link is None or current is None or frame is None:
            return
        played = {k.rsplit('|', 1)[0] for k in current['spans']}
        if gone & played:
            link.on_leave(current, self._db)

    def configure(self, team_play: Optional[bool] = None, maps_out=None) -> None:
        """What goes into the rating; the ratings are worked out again within a second or two."""
        if team_play is not None:
            self.team_play = bool(team_play)
        if maps_out is not None:
            self.maps_out = frozenset(str(name).lower() for name in maps_out if str(name).strip())
        self._settings_version += 1

    def _count_ip_rows(self) -> int:
        return self._db.execute('SELECT COUNT(*) FROM player_ips').fetchone()[0]

    def _rating_is_stale(self) -> bool:
        """A round has just been kept, the owner has changed a link, or a name has joined from a
        network not seen with it before (a new account, perhaps: it gets its player's rating now)."""
        if (self._tracker.closed is not self._rated_round or self.alts.version != self._alts_version
                or self._settings_version != self._rated_settings):
            return True
        try:
            return self._count_ip_rows() != self._ip_rows
        except Exception:
            return False

    def rating_text(self, name: str) -> Optional[str]:
        """What to show beside a player's name: the number, "NEW", or None when there are no
        ratings at all (no records on this PC)."""
        ratings = self.ratings
        return ratings.text(name) if ratings is not None else None

    def balance_rating(self, name: str) -> Optional[float]:
        """The player's rating for the team balance (auto_balance.py), None with no ratings."""
        ratings = self.ratings
        return ratings.balance(name) if ratings is not None else None

    def _publish_live(self, frame, now: float) -> None:
        """Kills made by each side in the round so far (from the tracker's own spans) and the
        zones each side holds (read every ZONES_EVERY seconds)."""
        if frame is not None:                       # who is on, and since when (a new dict each look)
            present = {p.name.lower() for p in frame.players}
            arrived = {name: when for name, when in self._arrived.items() if name in present}
            for name in present:
                arrived.setdefault(name, now)
            self._arrived = arrived
            self._note_joins(frame, now)
        current = self._tracker.round if frame is not None else None
        if current is None:
            self._live = None
            return
        if current['id'] != self._zones_round:
            self._zones_round, self._zones, self._zones_at = current['id'], (0, 0), 0.0
        if now - self._zones_at >= ZONES_EVERY:
            self._zones_at = now
            try:
                zones = (frame.extra() or {}).get('zones') or {}
                self._zones = (int(zones.get(1, 0)), int(zones.get(2, 0)))
            except Exception:                       # a failed read: keep what was read last
                pass
        kills = [0, 0]
        for key, span in current['spans'].items():
            team = key.rsplit('|', 1)[-1]
            if team in ('1', '2'):
                kills[int(team) - 1] += span['kills']
        self._live = (current['id'], (kills[0], kills[1]), self._zones)

    def _note_joins(self, frame, now: float) -> None:
        """Who has taken a slot since the last look.  A slot's key is its number and the tick the
        server stamped on it in Server_PlayerAdd (keep_stats.JOINED_OFFSET: a new value = a new
        player), so a slot that drops out of one look, or a map loading, is not a join.  The
        players on when WolfRAT starts looking at a server process, or comes back to it after
        a gap, did not just join either: they are only written down."""
        keys = {p.key for p in frame.players}
        if frame.server != self._join_server or now - self._join_looked > JOIN_GAP:
            self._join_server, self._join_keys, self._joins = frame.server, keys, {}
            self._join_looked = now
            return
        self._join_looked = now
        reader = self._reader
        bodies = getattr(reader, 'bodies', None) or {}
        joins = {}
        for p in frame.players:
            lower = p.name.lower()
            body = bodies.get(p.key)                    # None = not known
            if p.key not in self._join_keys:
                joins[lower] = (now, p.key, p.state, body)
                link = self.global_link
                if link is not None:            # not in the hub's table yet: one quick lookup, never waited for
                    try:
                        link.lookup(p.name)
                    except Exception:
                        pass
                continue
            was = self._joins.get(lower)
            if was is not None and was[1] == p.key and now - was[0] <= JOIN_KEEP:
                joins[lower] = (was[0], p.key, p.state, body)
        self._join_keys |= keys
        if len(self._join_keys) > 4096:
            self._join_keys = keys
        self._joins = joins                             # a new dict each look: safe to read from the window's thread

    def joining(self, name: str) -> Optional[tuple]:
        """(seconds since the player took their slot, True once they are playing, the slot's
        key, the slot's state, True once the slot has a body / None when not known) for a
        player who joined in the last JOIN_KEEP seconds, else None.  Playing = the slot state the server itself counts as in the match (6, or 7 on
        the end board: Game_CountAlivePlayersPerTeam @0x5001C0, vault Memory Map); anything
        else is a player still loading in.  For the team balance (auto_balance.join_side)."""
        seen = self._joins.get(str(name).lower())
        if seen is None:
            return None
        when, key, state = seen[:3]
        body = seen[3] if len(seen) > 3 else None
        return (max(0.0, self._clock() - when), state in (mmr_core.IN_MATCH, mmr_core.ON_BOARD), key, state,
                body)

    def arrived(self, name: str) -> Optional[float]:
        """When the player was first seen on the server by this WolfRAT (a rejoin counts as
        arriving again), or None.  For the team balance: of two equal picks the later arrival
        is moved."""
        return self._arrived.get(str(name).lower())

    def round_state(self) -> Optional[tuple]:
        """((kills by Joint Ops, by Rebels), (zones held by Joint Ops, by Rebels)) for the round
        being kept, or None.  One immutable look: safe to read from the window's thread."""
        live = self._live
        return (live[1], live[2]) if live is not None else None

    def round_now(self) -> Optional[tuple]:
        """(round id, seconds since it started) for the round being kept now, or None (between
        rounds, not collecting).  Read from the window's thread: one look at the tracker."""
        tracker = self._tracker
        current = tracker.round if tracker is not None else None
        if current is None:
            return None
        try:
            return current['id'], self._clock() - current['started']
        except (KeyError, TypeError):
            return None

    def _close(self) -> None:
        tracker = self._tracker
        if tracker is not None and tracker.round is not None and tracker.last_t is not None:
            try:
                if tracker.round['spans']:               # a restart within two minutes carries the round on
                    tracker._save(tracker.last_t)
                else:                                    # nobody played: leave no empty round behind
                    tracker._close(tracker.last_t, 'collector_stopped')
            except Exception:
                pass
        if self._reader is not None:
            try:
                self._reader.detach("WolfRAT is closing.")
            except Exception:
                pass
        if self._db is not None:
            try:
                self._db.commit()
                self._db.close()
            except Exception:
                pass
        if self._lock is not None:
            try:
                self._lock.close()
            except Exception:
                pass
        self._db = self._tracker = self._reader = self._lock = None

    # ---- the loop (tests drive step() directly) -------------------------------------------------
    def _loop(self) -> None:
        state = {'next_full': 0.0, 'game': 0}
        errors = 0
        while not self._stop.is_set():
            began = self._clock()
            try:
                self.step(began, state)
                errors = 0
            except OSError:
                self._reader.detach()
            except Exception as exc:
                errors += 1
                if errors >= ERRORS_BEFORE_REOPEN:
                    raise
                self._say('match records: a look at the server failed (%r), carrying on' % (exc,))
                self._stop.wait(2.0)
            every = FAST_EVERY if self._reader.mem is not None else IDLE_EVERY
            self._stop.wait(max(0.0, every - (self._clock() - began)))

    def step(self, now: float, state: dict) -> None:
        """One turn of the loop: the full look when it is due, then the deaths."""
        wanted = self.enabled and not self._quiet()
        reader, tracker = self._reader, self._tracker
        if now >= state['next_full']:
            state['next_full'] = now + FULL_EVERY
            if wanted:
                frame = reader.frame(now)
            else:
                frame = None
                if reader.mem is not None:
                    reader.detach("Match records are off.")
            state['game'] = frame.game if frame else 0
            tracker.step(frame, now)
            self._leavers(frame)
            if self._rating_is_stale():
                self._rate()
            self._publish_live(frame, now)
            self._describe(frame, now)
        if wanted:
            rows = reader.deaths(now, state['game'])
            for row in rows:
                tracker.kill(row)
            if rows:
                self._db.commit()

    def _describe(self, frame, now: float) -> None:
        if not self.enabled:
            self.status = "Off: no match records are being kept."
            return
        if self._quiet():
            self.status = "Not collecting: this WolfRAT is in Manual mode (or waiting for your answer)."
            return
        if frame is None:
            self.status = "Not collecting: " + (self._reader.why or "no server to read.")
            return
        if self._rounds_kept is None or now - self._counted_at >= COUNT_EVERY:
            self._counted_at = now
            self._rounds_kept = self._db.execute(
                'SELECT COUNT(*) FROM rounds WHERE ended IS NOT NULL'
                ' AND EXISTS (SELECT 1 FROM round_spans s WHERE s.round_id = rounds.id)').fetchone()[0]
        current = self._tracker.round
        playing = sum(1 for p in frame.players if p.state == mmr_core.IN_MATCH)
        if current is not None:
            doing = "round on %s, %d playing" % (frame.mission or "?", playing)
        elif frame.over:
            doing = "between rounds"
        else:
            doing = "waiting for a round"
        self.status = "Collecting: %s. %d round%s kept so far." % (
            doing, self._rounds_kept, "" if self._rounds_kept == 1 else "s")


__all__ = ["MatchCollector", "Reader", "DATABASE_FILE", "SALT_FILE", "load_salt", "only_one",
           "mission_name", "metres"]
