"""MMR data collector - the logic and the database (no Windows calls here, so it can be tested).

What it keeps, for every round on the server: the result, every player's stats for each team they
were on, how long they were on it, every kill, and the state of the round once a minute.
It only collects. No rating is worked out here.

Players are keyed by `name_lower`, the same key WolfRAT's wolfrat_career.db and wolfrat_stats.db
use, so WolfRAT can read this database straight away.

Where the numbers come from (Jointops.exe.kong.c unless said otherwise):
- A player's counters are dwords 1-42 of the stats record at slot+72 (CPlayerStats_AccumulateFields
  @0x52C390; WolfRAT keep_stats.py). Which dword is what: WolfRAT vault 'Stats XP and Ranks'.
- Server_ChangeEntityTeam @0x518D70 zeroes the record, so a counter that goes down means a team
  change, an admin's Zero Score or a new round: count again from zero.
- WolfRAT's Keep stats writes a player's old numbers back after a side change, a rejoin or a hung
  copy (keep_stats.py). They are not earned again: it leaves a note of every write (put_back.py)
  and what had already been counted is taken off (see _put_back).
- Round end: Server_ProcessRoundEnd (line 265976) stores the winner, pays the winners scoring
  event 21 and then raises the round-over latch 0x24C1928, all in one call. So the first look
  with the latch up already holds the win bonus.
"""
import hashlib
import json
import sqlite3
import time

VERSION = 1
COUNTERS = 42
# column -> the record's dword (the counters tuple holds dword n at n - 1)
NAMED = {'shots': 2, 'hits': 3, 'friendly_kills': 4, 'kills': 5, 'suicides': 6, 'deaths': 7, 'heals': 8,
         'revives': 9, 'zones': 16, 'multi_kills': 17, 'headshots': 18, 'knife_kills': 19, 'xp': 29}
ONLY_UP = tuple(d for c, d in NAMED.items() if c != 'xp')      # XP can be taken away
NOT_A_COUNT = 35                                               # set to 1 at join (keep_stats.py)
IN_MATCH, ON_BOARD = 6, 7                                      # slot state: playing / end board
LONGEST_GAP = 5.0             # seconds; a longer hole between looks is not counted as play
KEEPER_LAG = 3.0              # Keep stats looks once a second: it may still hold a board from this long ago
GONE_SECONDS = 30.0           # no server for this long closes the round
RESUME_SECONDS = 120.0
TICK_EVERY, SNAP_EVERY, SAVE_EVERY = 30.0, 60.0, 15.0


def max_deaths(gap_seconds):
    """The most deaths a real player can take between two looks ``gap_seconds`` apart: one
    every two seconds, plus one.  Generous on purpose: the spawn death loop of 2026-12-13 ran
    the server's death counter up at about 46 a second (Jointops_64Hz vault 'Spawn Death
    Loop'; review-1215 04-players fault 1).  career.py uses the same numbers."""
    return 1 + int(max(gap_seconds, 0.0) / 2.0)

# wolfrat coop_guard.GAME_TYPES
MODES = {0x0: 'DM', 0x1: 'KOTH', 0x8: 'FM', 0x10000: 'TDM', 0x10001: 'TKOTH', 0x10002: 'AD', 0x10004: 'CTF',
         0x10008: 'FB', 0x10010: 'AAS', 0x50010: 'CAC'}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS rounds (
  id INTEGER PRIMARY KEY, source TEXT NOT NULL DEFAULT 'live', server TEXT NOT NULL DEFAULT '',
  started REAL NOT NULL, ended REAL, started_iso TEXT, mission TEXT, game_type INTEGER, mode TEXT,
  seconds REAL DEFAULT 0, partial_start INTEGER DEFAULT 0, end_seen INTEGER DEFAULT 0, end_reason TEXT,
  winner INTEGER, winner_source TEXT, draw_flag INTEGER, end_winner INTEGER, time_remaining INTEGER,
  score_limit INTEGER, kill_limit INTEGER, zones_1 INTEGER, zones_2 INTEGER, zones_total INTEGER,
  team1_json TEXT, team2_json TEXT, players_1 INTEGER, players_2 INTEGER, players_seen INTEGER,
  collector_version INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS round_spans (
  round_id INTEGER NOT NULL, name_lower TEXT NOT NULL, name TEXT NOT NULL, team INTEGER NOT NULL,
  first_s REAL, last_s REAL, seconds REAL DEFAULT 0, spectator_s REAL DEFAULT 0, at_end INTEGER DEFAULT 0,
  xp INTEGER DEFAULT 0, xp_end INTEGER DEFAULT 0, kills INTEGER DEFAULT 0, deaths INTEGER DEFAULT 0,
  headshots INTEGER DEFAULT 0, knife_kills INTEGER DEFAULT 0, multi_kills INTEGER DEFAULT 0,
  revives INTEGER DEFAULT 0, heals INTEGER DEFAULT 0, zones INTEGER DEFAULT 0, friendly_kills INTEGER DEFAULT 0,
  suicides INTEGER DEFAULT 0, shots INTEGER DEFAULT 0, hits INTEGER DEFAULT 0, hill_seconds INTEGER DEFAULT 0,
  ping_sum INTEGER DEFAULT 0, ping_n INTEGER DEFAULT 0, ping_max INTEGER DEFAULT 0, restored INTEGER DEFAULT 0,
  counters_json TEXT, PRIMARY KEY (round_id, name_lower, team));
CREATE TABLE IF NOT EXISTS kills (
  id INTEGER PRIMARY KEY, round_id INTEGER, t REAL NOT NULL, round_s REAL, how TEXT NOT NULL,
  killer_lower TEXT, killer TEXT, killer_team INTEGER, victim_lower TEXT, victim TEXT, victim_team INTEGER,
  ammo TEXT, weapon TEXT, victim_weapon TEXT, distance_m REAL, kx REAL, ky REAL, kz REAL, vx REAL, vy REAL, vz REAL,
  killer_hp INTEGER, killer_ping INTEGER, victim_ping INTEGER, killer_alive_s REAL, victim_alive_s REAL,
  killer_kills_raw INTEGER, killer_headshots_raw INTEGER, killer_multi_raw INTEGER, killer_knife_raw INTEGER);
CREATE INDEX IF NOT EXISTS kills_round ON kills (round_id);
CREATE INDEX IF NOT EXISTS kills_killer ON kills (killer_lower);
CREATE INDEX IF NOT EXISTS kills_victim ON kills (victim_lower);
CREATE TABLE IF NOT EXISTS round_ticks (
  round_id INTEGER NOT NULL, round_s REAL NOT NULL, players_1 INTEGER, players_2 INTEGER, zones_1 INTEGER,
  zones_2 INTEGER, time_remaining INTEGER, team1_json TEXT, team2_json TEXT, PRIMARY KEY (round_id, round_s));
CREATE TABLE IF NOT EXISTS snapshots (
  round_id INTEGER NOT NULL, round_s REAL NOT NULL, name_lower TEXT NOT NULL, team INTEGER, xp INTEGER,
  kills INTEGER, deaths INTEGER, zones INTEGER, revives INTEGER, heals INTEGER, ping INTEGER,
  PRIMARY KEY (round_id, round_s, name_lower));
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY, name_lower TEXT NOT NULL, name TEXT NOT NULL, slot INTEGER, join_tick INTEGER,
  joined REAL NOT NULL, left REAL, ip_hash TEXT);
CREATE INDEX IF NOT EXISTS sessions_name ON sessions (name_lower);
CREATE TABLE IF NOT EXISTS players (
  name_lower TEXT PRIMARY KEY, name TEXT NOT NULL, first_seen REAL, last_seen REAL);
CREATE TABLE IF NOT EXISTS player_ips (
  name_lower TEXT NOT NULL, ip_hash TEXT NOT NULL, first_seen REAL, last_seen REAL, times INTEGER DEFAULT 0,
  PRIMARY KEY (name_lower, ip_hash));
CREATE VIEW IF NOT EXISTS round_players AS
  SELECT s.round_id, s.name_lower, MAX(s.name) AS name, SUM(s.seconds) AS seconds,
         SUM(CASE WHEN s.team = 1 THEN s.seconds ELSE 0 END) AS seconds_1,
         SUM(CASE WHEN s.team = 2 THEN s.seconds ELSE 0 END) AS seconds_2, SUM(s.spectator_s) AS spectator_s,
         SUM(s.xp) AS xp, SUM(s.xp_end) AS xp_end, SUM(s.kills) AS kills, SUM(s.deaths) AS deaths,
         SUM(s.headshots) AS headshots, SUM(s.knife_kills) AS knife_kills, SUM(s.multi_kills) AS multi_kills,
         SUM(s.revives) AS revives, SUM(s.heals) AS heals, SUM(s.zones) AS zones,
         SUM(s.friendly_kills) AS friendly_kills, SUM(s.suicides) AS suicides, SUM(s.shots) AS shots,
         SUM(s.hits) AS hits, SUM(s.hill_seconds) AS hill_seconds, MAX(s.at_end) AS at_end,
         MAX(CASE WHEN s.at_end THEN s.team ELSE 0 END) AS team_at_end
  FROM round_spans s GROUP BY s.round_id, s.name_lower;
"""

SPAN_COLUMNS = ('first_s', 'last_s', 'seconds', 'spectator_s', 'at_end', 'xp', 'xp_end', 'kills', 'deaths', 'headshots', 'knife_kills',
                'multi_kills', 'revives', 'heals', 'zones', 'friendly_kills', 'suicides', 'shots', 'hits', 'hill_seconds',
                'ping_sum', 'ping_n', 'ping_max', 'restored')


def open_db(path):
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=NORMAL')
        db.executescript(SCHEMA)
        db.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (str(VERSION),))
        db.commit()
    except Exception:
        db.close()              # a damaged file is let go of, so it can be moved aside
        raise
    return db


def ip_hash(ip_bytes, salt):
    """An IP is never stored: only this, and the salt stays in a file beside the database."""
    if not ip_bytes or ip_bytes == b'\0\0\0\0':
        return ''
    return hashlib.sha256(salt + bytes(ip_bytes)).hexdigest()[:16]


class Player:
    """One look at one slot."""
    __slots__ = ('slot', 'name', 'state', 'team', 'joined', 'counters', 'hill', 'ping', 'ip', 'spectator')

    def __init__(self, slot, name, state, team, joined, counters, hill=0, ping=0, ip='', spectator=0):
        self.slot, self.name, self.state, self.team, self.joined = slot, name, state, team, joined
        self.counters, self.hill, self.ping, self.ip, self.spectator = tuple(counters), hill, ping, ip, spectator

    @property
    def key(self):
        return '%d:%d' % (self.slot, self.joined)


class Frame:
    """One look at the server."""
    __slots__ = ('t', 'server', 'mission', 'game', 'over', 'winner', 'end_winner', 'draw', 'remaining', 'score_limit',
                 'kill_limit', 'players', 'extra')

    def __init__(self, t, server, mission, game, over, players, winner=0, end_winner=0, draw=0, remaining=0,
                 score_limit=0, kill_limit=0, extra=None):
        self.t, self.server, self.mission, self.game, self.over, self.players = t, server, mission, game, over, players
        self.winner, self.end_winner, self.draw, self.remaining = winner, end_winner, draw, remaining
        self.score_limit, self.kill_limit = score_limit, kill_limit
        self.extra = extra        # a function -> {'zones': {team: n}, 'zones_total': n, 'team1': [...], 'team2': [...]}


def _new_span(name, t):
    span = dict.fromkeys(SPAN_COLUMNS, 0)
    span.update(name=name, first_s=t, last_s=t, counters=[0] * COUNTERS)
    return span


class Tracker:
    """Turns looks at the server into rounds. Give it every Frame (or None when there is no server)."""

    def __init__(self, db, log=print):
        self.db, self.log = db, log
        self.round = None          # the open round's state, a plain dict so it can be saved as JSON
        self.sessions = {}         # player key -> sessions row id
        self.last_t = None
        self.no_server_since = None
        self._resume_checked = False
        self.prev_final = {}       # player key -> the counters they ended the last round with
        self.seen_between = False  # an end board or a map load has been seen, so the next round is seen from its start
        self.heartbeat = 0.0
        self.closed = None         # (id, started, ended) of the round that has just ended
        # (server, mission, game, last counters, last look times) of a round closed while it was
        # still running (WolfRAT closed over RESUME_SECONDS, or the server unreadable for
        # GONE_SECONDS): when the same round is found under way again, only what was gained
        # since is counted, never the whole board a second time (04-players fault 22).
        self.carry = None
        self.dropped = {}          # name_lower -> [deaths left out, time of the last log line] (death loop)

    # ---- rounds ----------------------------------------------------------------------------------

    def _open(self, frame, partial):
        cur = self.db.execute(
            'INSERT INTO rounds (source, server, started, started_iso, mission, game_type, mode, partial_start,'
            ' score_limit, kill_limit, collector_version) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            ('live', frame.server, frame.t, time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(frame.t)), frame.mission,
             frame.game, MODES.get(frame.game, hex(frame.game)), 1 if partial else 0, frame.score_limit,
             frame.kill_limit, VERSION))
        self.round = {'id': cur.lastrowid, 'server': frame.server, 'mission': frame.mission, 'game': frame.game,
                      'started': frame.t, 'seconds': 0.0, 'last': {}, 'spans': {}, 'saved': {}, 'wiped': {},
                      'names': {},                                 # not used; 2.10.49 and before need it to resume
                      'next_tick': frame.t, 'next_snap': frame.t + SNAP_EVERY, 'saved_at': frame.t, 'seen': {}}
        carry, self.carry = self.carry, None
        if carry is not None and not frame.over and carry[:3] == (frame.server, frame.mission, frame.game):
            self.round['last'] = dict(carry[3])                   # the same round goes on: count from where it stopped
            self.round['seen'] = dict(carry[4])
            self.log('round %d goes on from round closed earlier: only what was gained since is counted'
                     % self.round['id'])
        self.db.commit()
        if frame.players:
            self.log('round %d opened: %s (%s)%s' % (self.round['id'], frame.mission, MODES.get(frame.game, hex(frame.game)),
                                                      ', already under way' if partial else ''))

    def _close(self, t, reason, frame=None):
        r = self.round
        if r is None:
            return
        row = {'ended': t, 'seconds': r['seconds'], 'end_reason': reason, 'end_seen': 0,
               'players_seen': len({k.rsplit('|', 1)[0] for k in r['spans']})}
        at_end = {}
        if frame is not None and reason == 'round_end':
            for p in frame.players:
                if p.state in (IN_MATCH, ON_BOARD) and p.team and not p.spectator:
                    at_end[p.name.lower()] = p.team
            row.update(end_seen=1, winner=frame.winner, winner_source='server', draw_flag=frame.draw,
                       end_winner=frame.end_winner, time_remaining=frame.remaining,
                       players_1=sum(1 for v in at_end.values() if v == 1),
                       players_2=sum(1 for v in at_end.values() if v == 2))
            row.update(self._extra(frame))
        self.prev_final = dict(r['last'])
        self.seen_between = True
        self.carry = None
        if reason == 'server_stopped':
            self.carry = (r['server'], r['mission'], r['game'], dict(r['last']), dict(r.get('seen') or {}))
        if not r['spans']:                                         # nobody played (an empty server cycling maps)
            for table in ('round_ticks', 'snapshots', 'round_spans'):
                self.db.execute('DELETE FROM %s WHERE round_id = ?' % table, (r['id'],))
            self.db.execute('DELETE FROM rounds WHERE id = ?', (r['id'],))
            self.db.execute("DELETE FROM meta WHERE key = 'open_round'")
            self.db.commit()
            self.round = None
            return
        for key, span in r['spans'].items():
            name_lower, team = key.rsplit('|', 1)                  # a name may have a | in it
            span['at_end'] = 1 if at_end.get(name_lower) == int(team) else 0
        self._write_spans()
        self.db.execute('UPDATE rounds SET %s WHERE id = ?' % ', '.join(k + ' = ?' for k in row),
                        list(row.values()) + [r['id']])
        self.db.execute("DELETE FROM meta WHERE key = 'open_round'")
        self.db.commit()
        self.log('round %d closed (%s): winner %s, %d players, %.0f s' % (
            r['id'], reason, row.get('winner'), row['players_seen'], r['seconds']))
        self.closed = (r['id'], r['started'], t)
        self.round = None

    @staticmethod
    def _extra(frame):
        if frame.extra is None:
            return {}
        try:
            extra = frame.extra() or {}
        except OSError:
            return {}
        zones = extra.get('zones') or {}
        out = {}
        if 'zones_total' in extra:
            out.update(zones_1=zones.get(1, 0), zones_2=zones.get(2, 0), zones_total=extra['zones_total'])
        for team in (1, 2):
            if extra.get('team%d' % team) is not None:
                out['team%d_json' % team] = json.dumps(extra['team%d' % team])
        return out

    def _write_spans(self):
        r = self.round
        for key, span in r['spans'].items():
            name_lower, team = key.rsplit('|', 1)
            self.db.execute(
                'INSERT OR REPLACE INTO round_spans (round_id, name_lower, name, team, %s, counters_json) VALUES (%s)'
                % (', '.join(SPAN_COLUMNS), ','.join('?' * (len(SPAN_COLUMNS) + 5))),
                [r['id'], name_lower, span['name'], int(team)] + [span[c] for c in SPAN_COLUMNS]
                + [json.dumps(span['counters'])])

    def _save(self, t):
        """Spans go to the database as the round runs, and the whole state too, so a restart can carry on."""
        self._write_spans()
        self.round['saved_at'] = t
        self.db.execute('UPDATE rounds SET seconds = ? WHERE id = ?', (self.round['seconds'], self.round['id']))
        self.db.execute("INSERT OR REPLACE INTO meta VALUES ('open_round', ?)", (json.dumps(self.round),))
        self.db.commit()

    def _resume(self, frame):
        """After a restart: carry on with the round that was open, if it is plainly the same one."""
        self._resume_checked = True
        beat = self.db.execute("SELECT value FROM meta WHERE key = 'heartbeat'").fetchone()
        beat = float(beat[0]) if beat else frame.t
        here = {p.key for p in frame.players}
        for sid, slot, tick in self.db.execute('SELECT id, slot, join_tick FROM sessions WHERE left IS NULL').fetchall():
            key = '%s:%s' % (slot, tick)
            if key in here and frame.t - beat <= RESUME_SECONDS:
                self.sessions[key] = sid                           # still here: the same visit
            else:
                self.db.execute('UPDATE sessions SET left = ? WHERE id = ?', (beat, sid))
        self.db.commit()
        row = self.db.execute("SELECT value FROM meta WHERE key = 'open_round'").fetchone()
        if not row:
            return
        saved = json.loads(row[0])
        same = (saved['server'] == frame.server and saved['mission'] == frame.mission and saved['game'] == frame.game
                and not frame.over and 0 <= frame.t - saved['saved_at'] <= RESUME_SECONDS)
        if same:
            saved.setdefault('seen', {})
            saved.setdefault('wiped', {})
            self.round = saved
            self.log('round %d carried on after a restart' % saved['id'])
        else:
            if (saved['server'] == frame.server and saved['mission'] == frame.mission and saved['game'] == frame.game
                    and not frame.over):
                self.carry = (saved['server'], saved['mission'], saved['game'], dict(saved.get('last') or {}),
                              dict(saved.get('seen') or {}))
            self.db.execute('UPDATE rounds SET ended = ?, seconds = ?, end_reason = ? WHERE id = ? AND ended IS NULL',
                            (saved['saved_at'], saved['seconds'], 'collector_stopped', saved['id']))
            self.db.execute("DELETE FROM meta WHERE key = 'open_round'")
            self.db.commit()

    # ---- one look --------------------------------------------------------------------------------

    def step(self, frame, now=None, notes=()):
        """``notes``: what Keep stats has written back since the last look (put_back.PutBack);
        this look has seen all of it."""
        if frame is None:
            now = time.time() if now is None else now
            if self.no_server_since is None:
                self.no_server_since = now
            if self.round is not None and now - self.no_server_since >= GONE_SECONDS:
                self._close(self.round['saved_at'], 'server_stopped')
                self._end_sessions(now)
            return
        self.no_server_since = None
        if not self._resume_checked:
            self._resume(frame)
        gap = 0.0 if self.last_t is None else min(max(frame.t - self.last_t, 0.0), LONGEST_GAP)
        self.last_t = frame.t
        self._sessions(frame)
        if frame.t - self.heartbeat >= SAVE_EVERY:
            self.heartbeat = frame.t
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('heartbeat', ?)", (str(frame.t),))
            self.db.commit()
        r = self.round
        if r is not None and (r['server'] != frame.server or r['mission'] != frame.mission or r['game'] != frame.game):
            self._close(r['saved_at'], 'map_changed_unseen')       # the end of the round was missed
            r = None
        restored = self.put_back(notes)                            # with no round open they are of an old one: dropped
        if r is None:
            if frame.over:
                self.seen_between = True
                return                                             # between rounds: the end board or a map load
            # found under way (the collector has just started) = somebody already has stats on the board
            partial = not self.seen_between and any(any(p.counters[d - 1] for d in ONLY_UP) for p in frame.players)
            self.seen_between = False
            self._open(frame, partial)
            r = self.round
            gap = 0.0                                              # the time before this look was not this round
        ending = bool(frame.over)
        if not ending:
            r['seconds'] += gap
        self._players(frame, gap, ending, restored)
        if ending:
            self._close(frame.t, 'round_end', frame)
            return
        if frame.t >= r['next_tick']:
            r['next_tick'] = frame.t + TICK_EVERY
            self._tick(frame)
        if frame.t >= r['next_snap']:
            r['next_snap'] = frame.t + SNAP_EVERY
            self._snapshot(frame)
        if frame.t - r['saved_at'] >= SAVE_EVERY:
            self._save(frame.t)

    def _players(self, frame, gap, ending, restored):
        r = self.round
        t = frame.t - r['started']
        live = set()
        seen = r.setdefault('seen', {})
        for p in frame.players:
            if p.state not in (IN_MATCH, ON_BOARD):
                continue
            live.add(p.key)
            name_lower = p.name.lower()
            now = list(p.counters) + [p.hill]
            last = r['last'].get(p.key)
            r['last'][p.key] = now
            looked = seen.get(p.key)                               # this slot's last look, when there was one
            seen[p.key] = frame.t
            if last is None and self.prev_final.get(p.key) == now:
                last = now                                         # last round's board, not wiped yet: nothing gained
            elif last is None or any(now[d - 1] < last[d - 1] for d in ONLY_UP):
                # a join, a team change or a Zero Score.  A team change leaves the hill score alone
                # (Server_ChangeEntityTeam, kong.c 268277-268333): it only starts again when it fell.
                hill = 0
                if last is not None:
                    r['wiped'][p.key] = {'raw': last, 't': frame.t}
                    hill = last[COUNTERS] if now[COUNTERS] >= last[COUNTERS] else 0
                last = [0] * COUNTERS + [hill]
            gained = [a - b for a, b in zip(now, last)]
            if looked is not None:
                self._cap_deaths(p.name, gained, frame.t - looked, frame.t)
            if not p.team or p.spectator:
                # team 0 = a spectator (kong.c 243877); the spectator flag the server's own alive
                # count skips (Game_CountAlivePlayersPerTeam @0x5001C0) is taken the same way, so
                # a spectator with a team byte left set is on no team either (04-players fault 60)
                continue
            key = '%s|%d' % (name_lower, p.team)
            span = r['spans'].get(key)
            if span is None:
                span = r['spans'][key] = _new_span(p.name, t)
            span['name'] = p.name
            span['last_s'] = t
            span['restored'] += restored.get(p.key, 0)
            for column, dword in NAMED.items():
                amount = gained[dword - 1]
                if column != 'xp' and amount < 0:
                    amount = 0
                span[column] += amount
                if column == 'xp' and ending:
                    span['xp_end'] += amount
            span['hill_seconds'] += max(gained[COUNTERS], 0)
            for i in range(COUNTERS):
                if i + 1 != NOT_A_COUNT:
                    span['counters'][i] += gained[i]
            if p.state == IN_MATCH and not ending:
                span['seconds'] += gap
                if p.spectator:                                    # kept apart until the flag is proven live
                    span['spectator_s'] += gap
                if p.ping and 0 < p.ping < 5000:
                    span['ping_sum'] += p.ping
                    span['ping_n'] += 1
                    span['ping_max'] = max(span['ping_max'], p.ping)
        for key in [k for k in r['last'] if k not in live]:        # gone: remember what was counted, for a rejoin
            seen.pop(key, None)
            raw, wiped = r['last'].pop(key), r['wiped'].pop(key, None)
            if wiped is not None and frame.t - wiped['t'] <= KEEPER_LAG:
                raw = wiped['raw']                                 # changed side and left at once: Keep stats has that board
            if any(raw):
                r['saved'][key] = raw

    def _cap_deaths(self, name, gained, gap, t):
        """Never credit a jump of the death counter that no real player can make in ``gap``
        seconds (the spawn death loop, 2026-12-13: +414 and +636 in minutes).  The jump is
        not counted at all; the baseline still moves on to the new value (the caller has set
        it), so the next look starts clean.  The log names it, one line a minute per player
        with the total left out so far (as career.py)."""
        index = NAMED['deaths'] - 1
        jump = gained[index]
        if jump > max_deaths(gap):
            gained[index] = 0
            dropped = self.dropped.setdefault(name.lower(), [0, None])
            dropped[0] += jump
            if dropped[1] is None or t - dropped[1] >= 60.0:
                dropped[1] = t
                self.log('deaths of %s jumped by %d in %.1f s: not counted (no player can die that often; '
                         'a spawn death loop?) - %d left out so far' % (name, jump, gap, dropped[0]))

    def put_back(self, notes):
        """Keep stats has written old numbers back: move each slot's baseline up by what had been
        counted of them, so only what is new counts.  Good at any time between the last look and
        the first one that sees the numbers.  -> {slot key: how many times} for the 'restored' column."""
        restored = {}
        if self.round is not None:
            for note in notes:
                self._put_back(note)
                restored[note.target] = restored.get(note.target, 0) + 1
        return restored

    def _put_back(self, note):
        r = self.round
        nothing = [0] * (COUNTERS + 1)
        base = r['last'].get(note.target)
        # Is the last look at this slot from after the wipe?  Then nothing has gone down since.
        after_wipe = base is not None and all(base[d - 1] <= note.before[d - 1] for d in ONLY_UP)
        same_slot = note.source == note.target
        if not same_slot:                                          # a rejoin, or a hung copy
            counted = r['last'].get(note.source) or r['saved'].pop(note.source, None)
            if note.source in r['last']:
                r['last'][note.source] = nothing                   # moved off it: never counted from there again
            r['wiped'].pop(note.source, None)
        elif after_wipe:                                           # the wipe was seen: the board from before it
            counted = (r['wiped'].pop(note.target, None) or {}).get('raw')
        else:                                                      # the wipe was not seen: still the last look
            counted = base
        kept = list(note.kept) + [note.kept_hill]
        if counted is None:                                        # never counted: it counts now
            counted = nothing
        elif any(kept[d - 1] < counted[d - 1] for d in ONLY_UP):   # Keep stats' copy is the older one
            counted = kept
        start = base if after_wipe else nothing
        new = [a + b for a, b in zip(start, counted)]
        hill = base[COUNTERS] if base is not None else 0
        new[COUNTERS] = hill if same_slot else hill + counted[COUNTERS]
        r['last'][note.target] = new

    def _tick(self, frame):
        r = self.round
        teams = [p.team for p in frame.players if p.state == IN_MATCH]
        extra = self._extra(frame)
        self.db.execute('INSERT OR REPLACE INTO round_ticks VALUES (?,?,?,?,?,?,?,?,?)',
                        (r['id'], round(frame.t - r['started'], 1), teams.count(1), teams.count(2), extra.get('zones_1'),
                         extra.get('zones_2'), frame.remaining, extra.get('team1_json'), extra.get('team2_json')))

    def _snapshot(self, frame):
        r = self.round
        t = round(frame.t - r['started'], 1)
        totals = {}
        for key, span in r['spans'].items():
            name_lower = key.rsplit('|', 1)[0]
            total = totals.setdefault(name_lower, dict.fromkeys(('xp', 'kills', 'deaths', 'zones', 'revives', 'heals'), 0))
            for column in total:
                total[column] += span[column]
        for p in frame.players:
            total = totals.get(p.name.lower())
            if p.state == IN_MATCH and p.team and total:
                self.db.execute('INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                                (r['id'], t, p.name.lower(), p.team, total['xp'], total['kills'], total['deaths'],
                                 total['zones'], total['revives'], total['heals'], p.ping))

    # ---- who is on the server --------------------------------------------------------------------

    def _sessions(self, frame):
        live = {}
        for p in frame.players:
            live[p.key] = p
            if p.key in self.sessions:
                continue
            name_lower = p.name.lower()
            cur = self.db.execute('INSERT INTO sessions (name_lower, name, slot, join_tick, joined, ip_hash) VALUES (?,?,?,?,?,?)',
                                  (name_lower, p.name, p.slot, p.joined, frame.t, p.ip))
            self.sessions[p.key] = cur.lastrowid
            self.db.execute('INSERT INTO players VALUES (?,?,?,?) ON CONFLICT(name_lower) DO UPDATE SET name = excluded.name,'
                            ' last_seen = excluded.last_seen', (name_lower, p.name, frame.t, frame.t))
            if p.ip:
                self.db.execute('INSERT INTO player_ips VALUES (?,?,?,?,1) ON CONFLICT(name_lower, ip_hash) DO UPDATE SET'
                                ' last_seen = excluded.last_seen, times = times + 1', (name_lower, p.ip, frame.t, frame.t))
        gone = [k for k in self.sessions if k not in live]
        for key in gone:
            self.db.execute('UPDATE sessions SET left = ? WHERE id = ?', (frame.t, self.sessions.pop(key)))
        if gone:
            self.db.commit()

    def _end_sessions(self, t):
        for key in list(self.sessions):
            self.db.execute('UPDATE sessions SET left = ? WHERE id = ?', (t, self.sessions.pop(key)))
        self.db.commit()

    # ---- kills -----------------------------------------------------------------------------------

    def kill(self, row):
        """row: a dict of kills columns (no id / round_id / round_s). Kills between rounds are kept with no round."""
        r = self.round
        row = dict(row)
        if r and row['t'] >= r['started']:
            row['round_id'], row['round_s'] = r['id'], round(row['t'] - r['started'], 2)
        elif self.closed and self.closed[1] <= row['t'] <= self.closed[2] + 2.0:    # the round's last kill, found late
            row['round_id'], row['round_s'] = self.closed[0], round(row['t'] - self.closed[1], 2)
        else:
            row['round_id'], row['round_s'] = None, None
        columns = list(row)
        self.db.execute('INSERT INTO kills (%s) VALUES (%s)' % (', '.join(columns), ','.join('?' * len(columns))),
                        [row[c] for c in columns])
