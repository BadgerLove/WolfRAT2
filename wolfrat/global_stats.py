"""Global TAC MMR, stats and ranks: this WolfRAT's link to the hub (Dale 2026-12-13: "Don't leave
anything out. Let's build it fully first, and then we can work out the kinks as we go along").

Two owner tick boxes (global_panel.py), TAC mod servers only, and a key from the hub:

* **Use global TAC MMR**: the player rating, the balance, join placement, !mmr, the Players tab
  box, the Ratings table and the web admin read the hub's numbers (one rating for every server
  using the hub, worked out with the same code as WolfRAT's own: mmr_rating / mmr_teamplay /
  mmr_alts).  The hub's rules count: maps left out, team play, deathmatch, linked names.
* **Use global TAC stats and ranks**: !stats, !rank, !kd, rank-up announcements and the web
  admin's rank / XP read the hub's totals and the hub's rank ladder.

Unticked = exactly the local behaviour of before.  The match records and career totals are kept
on this PC whatever the boxes say, so unticking falls back cleanly.

**What goes to the hub.**  Rounds, as WolfRAT's own match records hold them (only the columns
the rating and the totals read): each round that ends, and a player's part of the open round as
soon as he leaves (so his numbers are current if he joins another server; the round's final
upload replaces that part, never adds to it).  Sessions (who was on when: the rating's 'never
link two names on at the same time' rule).  A player's address, ONCE per session, over HTTPS,
for linked names across servers: never written to disk here, never logged; the hub keeps only
its own scramble of it.  Only rounds that START after the box was ticked are ever sent (Dale);
our own server's history went to the hub once, through the hub's import script.

**How.**  A round that ends goes into a queue on disk (wolfrat_global.db) first; a background
thread sends the queue over HTTPS, with a growing wait between tries (up to 5 minutes) while the
hub is not answering.  The queue survives restarts; the collector and the window never wait for
the hub.  Every upload is keyed by (this server, the local round number): sending one twice
changes nothing.  The hub's table (ratings + totals + rules) is fetched after a change and every
30 s (only when it changed), and kept on disk, so a restart with the hub down still has numbers.

No Qt here (global_panel.py is the box).
"""

from __future__ import annotations

import bisect
import http.client
import json
import os
import queue
import random
import re
import socket
import sqlite3
import ssl
import threading
import time
import urllib.parse
from typing import Callable, Optional

try:
    import certifi
except ImportError:                       # pragma: no cover - always bundled in the exe
    certifi = None

from wolfrat import career, mmr_alts, mmr_core, safe_store
from wolfrat.mmr_rating import Ratings

SETTINGS_FILE = "wolfrat_global.json"
DATABASE_FILE = "wolfrat_global.db"
HUB_URL = "https://stats.fmj-squad.com"
CLIENT = "WolfRAT-global/1"
TICK = 1.0                      # the thread's turn
PULL_EVERY = 30.0               # the table, when nothing says it changed
HELLO_EVERY = 600.0
SCAN_EVERY = 5.0                # the match records, for rounds that ended and sessions
BATCH_ITEMS = 20
BATCH_BYTES = 2_000_000
BACKOFF_FIRST, BACKOFF_CAP = 5.0, 300.0
KEY_BAD_RETRY = 300.0           # a key the hub refused: ask again this often (it may have been fixed)
LOOKUP_TIMEOUT = 1.0            # a joining player's quick lookup
REQUEST_TIMEOUT = 15.0
IP_TRIES = 5                    # (kept for old imports; addresses now wait until the hub takes them)
IP_KEEP = 6 * 3600.0            # an address the hub never took is forgotten after this (memory only)
IP_HELD_MAX = 500
TAC_RECHECK = 60.0              # a server whose mod could not be read is asked again this often
MAX_ANSWER_BYTES = 64_000_000   # a bigger answer from the hub is refused (the table is ~100 kB today)
MAX_RANKS = 200                 # a hub ladder with more ranks than this is refused
MAX_LOOKUPS = 500
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
KEY_SHAPE = re.compile(r"[A-Za-z0-9_\-]{1,200}")
TAC_MOD = re.compile(r"revx\d+")
SPAN_SQL = ("SELECT name_lower, name, team, seconds, at_end, xp, kills, deaths, headshots, knife_kills, multi_kills,"
            " revives, heals, zones, friendly_kills, suicides, shots, hits, counters_json FROM round_spans"
            " WHERE round_id = ? ORDER BY name_lower, team")
SPAN_KEYS = ("seconds", "at_end", "xp", "kills", "deaths", "headshots", "knife_kills", "multi_kills", "revives",
             "heals", "zones", "friendly_kills", "suicides", "shots", "hits")
ROUND_SQL = ("SELECT started, ended, mission, game_type, mode, seconds, winner, end_reason, players_seen FROM rounds"
             " WHERE id = ?")
ROUND_KEYS = ("started", "ended", "mission", "game_type", "mode", "seconds", "winner", "end_reason", "players_seen")
KILL_SQL = "SELECT id, t, how, killer_lower, victim_lower FROM kills WHERE round_id = ? ORDER BY id"

NO_KEY = "No key yet: the boxes do nothing until the hub owner gives this server a key (FMJ Discord)."
NOT_TAC = "This server is not running the TAC mod: the global numbers are for TAC servers only, so the boxes do nothing."
BAD_KEY_SHAPE = ("That does not look like a server key: a key is one word of letters, digits, '_' and '-'. "
                 "Copy only the key itself from the hub owner's message and paste it again.")
QUIET = ("Manual mode: nothing is sent to the hub and nothing is asked of it until Manual mode ends. "
         "Rounds played meanwhile wait in the queue and go then; nothing is lost.")
MOD_UNKNOWN = ("WolfRAT could not read which mod the server runs, so nothing is sent to the hub until it can "
               "(the rounds wait in the queue).")


def address_problem(url: str) -> Optional[str]:
    """None for a hub address WolfRAT will use: https, or plain http to this PC only (a test hub)."""
    try:
        parts = urllib.parse.urlsplit(str(url or ""))
        host = parts.hostname
    except ValueError:
        parts, host = None, None
    if parts is not None and host and parts.scheme == "https":
        return None
    if parts is not None and parts.scheme == "http" and host in LOCAL_HOSTS:
        return None
    return ("The hub address in %s is not a secure https address, so WolfRAT will not send the key or "
            "players' addresses to it. Delete the \"hub\" line from that file to use the FMJ hub." % SETTINGS_FILE)


def key_ok(key: str) -> bool:
    return bool(KEY_SHAPE.fullmatch(str(key or "")))


def plain_error(exc: BaseException) -> str:
    """A network failure in plain words.  Never the exception's own text: it can hold a header value
    (the key) or a Windows error message."""
    if isinstance(exc, HubError):
        return exc.text
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "no answer in time"
    if isinstance(exc, ConnectionRefusedError):
        return "nothing answers at the hub's address"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "the hub's certificate could not be checked"
    if isinstance(exc, ssl.SSLError):
        return "a problem with the secure connection"
    if isinstance(exc, socket.gaierror):
        return "the hub's name could not be looked up (is this PC online?)"
    if isinstance(exc, (ConnectionError, OSError, http.client.HTTPException)):
        return "the connection dropped"
    return "an unexpected problem (%s)" % type(exc).__name__


# ---- the settings file --------------------------------------------------------------------------

SETTINGS_LABEL = "Global TAC stats settings and server key (wolfrat_global.json)"


def load_settings(folder: str) -> dict:
    # safe_store (review-1215 17-core pattern 1): a damaged file is kept aside
    # (the server key can be read back from it) and the owner told, never
    # saved over with a blank key.
    data = safe_store.load_data(os.path.join(folder, SETTINGS_FILE), label=SETTINGS_LABEL)
    if not isinstance(data.get("key"), (str, type(None))):
        data["key"] = None
    if not isinstance(data.get("hub"), (str, type(None))):
        data["hub"] = None
    return {"use_mmr": data.get("use_mmr") is True, "use_stats": data.get("use_stats") is True,
            "key": str(data.get("key") or "").strip(), "hub": str(data.get("hub") or HUB_URL).rstrip("/")}


def save_settings(folder: str, settings: dict) -> None:
    path = os.path.join(folder, SETTINGS_FILE)
    if not safe_store.save(path, {k: settings.get(k) for k in ("use_mmr", "use_stats", "key", "hub")},
                           label=SETTINGS_LABEL):
        raise OSError("not written (the log says why)")


# ---- the queue on disk --------------------------------------------------------------------------

class Outbox:
    """wolfrat_global.db: the items waiting to go, a few marks, and the hub's table (the cache)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS outbox (id INTEGER PRIMARY KEY, item_key TEXT UNIQUE NOT NULL, final INTEGER DEFAULT 1,
      payload TEXT NOT NULL, created REAL, tries INTEGER DEFAULT 0, next_try REAL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value BLOB);
    CREATE TABLE IF NOT EXISTS sent (kind TEXT NOT NULL, local_id INTEGER NOT NULL, at REAL,
      PRIMARY KEY (kind, local_id));
    """
    # ``sent``: what the hub CONFIRMED it took (an accepted upload): a round's final upload
    # ('round'), a finished session ('session').  The daily tidy of the match records
    # (match_trim.py) removes only these, never anything still waiting or refused (Dale 2026-12-16).

    def __init__(self, path: str, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False)
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.executescript(self.SCHEMA)
            self.db.commit()
        except sqlite3.Error:
            self.db.close()                  # let go of a damaged file, so it can be moved aside
            raise

    def close(self) -> None:
        with self._lock:
            self.db.close()

    # marks and cache
    def get(self, key: str, default=None):
        with self._lock:
            row = self.db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def put_state(self, **values) -> None:
        with self._lock:
            for k, v in values.items():
                if v is None:
                    self.db.execute("DELETE FROM state WHERE key = ?", (k,))
                else:
                    self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (k, str(v)))
            self.db.commit()

    def cached(self, key: str) -> Optional[bytes]:
        with self._lock:
            row = self.db.execute("SELECT value FROM cache WHERE key = ?", (key,)).fetchone()
        return bytes(row[0]) if row else None

    def drop_cache(self, key: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM cache WHERE key = ?", (key,))
            self.db.commit()

    def put_cache(self, key: str, value: bytes) -> None:
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES (?, ?)", (key, sqlite3.Binary(value)))
            self.db.commit()

    # the queue
    def enqueue(self, item_key: str, item: dict, final: bool = True, **marks) -> bool:
        """Put an item in the queue (and move marks in the same transaction, so a crash never loses
        or repeats anything).  A newer upload of the same thing replaces the waiting one; a partial
        never replaces a waiting final.  True when queued."""
        payload = json.dumps(item, separators=(",", ":"))
        with self._lock:
            try:
                row = self.db.execute("SELECT final FROM outbox WHERE item_key = ?", (item_key,)).fetchone()
                queued = True
                if row is not None and row[0] and not final:
                    queued = False
                elif row is not None:
                    self.db.execute("UPDATE outbox SET payload = ?, final = ?, tries = 0, next_try = 0 WHERE item_key = ?",
                                    (payload, 1 if final else 0, item_key))
                else:
                    self.db.execute("INSERT INTO outbox (item_key, final, payload, created) VALUES (?,?,?,?)",
                                    (item_key, 1 if final else 0, payload, self.clock()))
                for k, v in marks.items():
                    self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (k, str(v)))
                self.db.commit()
                return queued
            except Exception:
                self.db.rollback()
                raise

    def due(self, now: float, limit: int = BATCH_ITEMS) -> list:
        """The oldest waiting items.  The wait between tries is the link's own (GlobalLink._next_send,
        one for the whole queue); next_try is only kept for the record."""
        with self._lock:
            return self.db.execute("SELECT id, item_key, payload, tries FROM outbox ORDER BY id LIMIT ?",
                                   (limit,)).fetchall()

    def done(self, ids_payloads) -> None:
        """Take sent items out - only if they were not replaced while being sent - and write down
        what the hub now holds for good (``sent``)."""
        with self._lock:
            now = self.clock()
            for item_id, payload in ids_payloads:
                row = self.db.execute("SELECT final FROM outbox WHERE id = ? AND payload = ?",
                                      (item_id, payload)).fetchone()
                if row is None:
                    continue                     # replaced meanwhile: the new one goes later
                self.db.execute("DELETE FROM outbox WHERE id = ? AND payload = ?", (item_id, payload))
                for kind, local_id in self._confirmed(payload, bool(row[0])):
                    self.db.execute("INSERT OR REPLACE INTO sent VALUES (?, ?, ?)", (kind, local_id, now))
            self.db.commit()

    @staticmethod
    def _confirmed(payload: str, final: bool):
        """(kind, local id) pairs an accepted upload settles for good."""
        try:
            item = json.loads(payload)
        except ValueError:
            return []
        if not isinstance(item, dict):
            return []
        if item.get("kind") == "round" and final and item.get("final"):
            try:
                return [("round", int(item["local_id"]))]
            except (KeyError, TypeError, ValueError):
                return []
        if item.get("kind") == "sessions":
            out = []
            for r in item.get("rows") or ():
                # a session still open when sent goes again when it ends: only a finished one counts
                if isinstance(r, list) and len(r) >= 5 and r[4] is not None:
                    try:
                        out.append(("session", int(r[0])))
                    except (TypeError, ValueError):
                        pass
            return out
        return []

    def queued_ids(self) -> tuple:
        """(round ids, session ids, loose kill ids) waiting in the queue: the daily tidy never
        removes these (round 3b)."""
        rounds, sessions, kills = set(), set(), set()
        with self._lock:
            rows = self.db.execute("SELECT item_key, payload FROM outbox").fetchall()
        for key, payload in rows:
            key = str(key or "")
            if key.startswith("round:"):
                try:
                    rounds.add(int(key.split(":")[1]))
                except (IndexError, ValueError):
                    pass
                continue
            if not (key.startswith("sessions:") or key.startswith("loose:")):
                continue
            try:
                item = json.loads(payload)
            except ValueError:
                continue
            into = sessions if key.startswith("sessions:") else kills
            for r in (item.get("rows") or ()) if isinstance(item, dict) else ():
                if isinstance(r, list) and r:
                    try:
                        into.add(int(r[0]))
                    except (TypeError, ValueError):
                        pass
        return rounds, sessions, kills

    def sent_ids(self, kind: str) -> set:
        with self._lock:
            return {r[0] for r in self.db.execute("SELECT local_id FROM sent WHERE kind = ?", (kind,))}

    def clear_sent(self) -> None:
        """The match records file was replaced: its numbers are not the ones the hub confirmed."""
        with self._lock:
            self.db.execute("DELETE FROM sent")
            self.db.commit()

    def retry_later(self, ids, wait: float) -> None:
        with self._lock:
            for item_id in ids:
                self.db.execute("UPDATE outbox SET tries = tries + 1, next_try = ? WHERE id = ?",
                                (self.clock() + wait, item_id))
            self.db.commit()

    def retry_now(self) -> None:
        """Every waiting item may go at once (the hub answers again, or WolfRAT has just started)."""
        with self._lock:
            self.db.execute("UPDATE outbox SET next_try = 0 WHERE next_try > 0")
            self.db.commit()

    def drop(self, ids) -> None:
        with self._lock:
            for item_id in ids:
                self.db.execute("DELETE FROM outbox WHERE id = ?", (item_id,))
            self.db.commit()

    def length(self) -> int:
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]


def backoff(tries: int, rand: Callable[[], float] = random.random) -> float:
    """Seconds to wait after ``tries`` failed sends in a row: 5, 10, 20 ... up to 5 minutes, with
    a little spread so twenty servers do not all knock at once."""
    wait = min(BACKOFF_CAP, BACKOFF_FIRST * (2 ** max(0, tries)))
    return wait * (0.85 + 0.3 * rand())


# ---- what an upload holds -----------------------------------------------------------------------

def round_item(db, round_id: int, final: bool, counts: dict) -> Optional[dict]:
    """The upload for one round from the match records, or None when there is no such round."""
    row = db.execute(ROUND_SQL, (round_id,)).fetchone()
    if row is None:
        return None
    spans = [list(r) for r in db.execute(SPAN_SQL, (round_id,))]
    kills = [list(r) for r in db.execute(KILL_SQL, (round_id,))]
    return {"kind": "round", "local_id": int(round_id), "final": bool(final), "counts": dict(counts),
            "round": dict(zip(ROUND_KEYS, row)), "spans": spans, "kills": kills}


def partial_item(db, open_round: dict, counts: dict) -> dict:
    """The open round so far (a player has just left), from the collector's own state - the same
    columns the round's final upload will hold, so the hub's replace is exact."""
    spans = []
    for key in sorted(open_round["spans"]):
        span = open_round["spans"][key]
        name_lower, team = key.rsplit("|", 1)
        spans.append([name_lower, span["name"], int(team)] + [span[k] for k in SPAN_KEYS]
                     + [json.dumps(span["counters"])])
    kills = [list(r) for r in db.execute(KILL_SQL, (open_round["id"],))]
    game = open_round.get("game")
    rnd = {"started": open_round["started"], "ended": None, "mission": open_round.get("mission"), "game_type": game,
           "mode": mmr_core.MODES.get(game, hex(game) if isinstance(game, int) else None),
           "seconds": open_round.get("seconds"), "winner": None, "end_reason": None,
           "players_seen": len({k.rsplit("|", 1)[0] for k in open_round["spans"]})}
    return {"kind": "round", "local_id": int(open_round["id"]), "final": False, "counts": dict(counts),
            "round": rnd, "spans": spans, "kills": kills}


def ip_text(raw) -> str:
    """The address bytes the collector read (network order) as text."""
    raw = bytes(raw or b"")
    if len(raw) != 4 or raw == b"\0\0\0\0":
        return ""
    return ".".join(str(b) for b in raw)


# ---- the TAC check ------------------------------------------------------------------------------

def server_command_line(pid: int) -> Optional[str]:
    """A process's command line (NtQueryInformationProcess class 60), None when not readable."""
    try:
        import ctypes
    except ImportError:                    # pragma: no cover
        return None
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = (ctypes.c_void_p,)
        h = k.OpenProcess(0x1000, False, int(pid))
    except (OSError, AttributeError):
        return None
    if not h:
        return None
    try:
        class UnicodeString(ctypes.Structure):
            _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort), ("Buffer", ctypes.c_void_p)]
        q = ctypes.WinDLL("ntdll").NtQueryInformationProcess
        q.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))
        q.restype = ctypes.c_long
        buf = ctypes.create_string_buffer(65536)
        got = ctypes.c_ulong(0)
        if q(h, 60, buf, len(buf), ctypes.byref(got)) < 0:
            return None
        us = UnicodeString.from_buffer(buf)
        if not us.Buffer:
            return None
        return ctypes.wstring_at(us.Buffer, us.Length // 2)
    except (OSError, AttributeError, ValueError):
        return None
    finally:
        k.CloseHandle(h)


def mod_of(command_line: Optional[str]) -> Optional[str]:
    """The mod from a JO server's "/exp <mod>" switch: lower case, "" for none, None when unknown."""
    if command_line is None:
        return None
    parts = command_line.split()
    for i, p in enumerate(parts[:-1]):
        if p.lower() in ("/exp", "-exp"):
            return parts[i + 1].strip('"').lower()
    return ""


def is_tac(mod: Optional[str]) -> Optional[bool]:
    """True for the TAC mod (revx02 and later revx packs: 'revx' and digits, nothing else), False for
    anything else, None unknown."""
    if mod is None:
        return None
    return bool(TAC_MOD.fullmatch(mod))


# ---- the hub's numbers, as WolfRAT reads them ---------------------------------------------------

CAREER_INTS = ("xp", "kills", "deaths", "headshots", "knife_kills", "revives", "heals", "zones", "multi_kills",
               "shots", "hits", "best_streak")


def _number(value, kind=float):
    """A finite number from the table, or ValueError (True / False / text / None are not numbers)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        raise ValueError("not a finite number")
    return kind(value)


def _mapping(value, what: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("%s is not a table" % what)
    return value


def _pairs(value, what: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("%s is not a list" % what)
    return [tuple(str(x) for x in p) for p in value
            if isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p)]


def clean_table(table) -> dict:
    """The hub's table with every part checked: a part of the wrong shape (a list where a table
    belongs, the ladder too long) raises ValueError, so the table is refused whole and the last good
    one stays in use; one bad player entry is left out.  (Review 2026-12-15, 04-players 2: one
    wrong-shaped answer was saved and then stopped every WolfRAT with a box ticked from starting.)"""
    if not isinstance(table, dict):
        raise ValueError("the answer is not a table")
    out = dict(table)
    try:
        out["version"] = int(_number(table.get("version") or 0))
        out["min_duels"] = int(_number(table.get("min_duels") or 100))
    except ValueError:
        raise ValueError("the version or min_duels is not a number")
    r = _mapping(table.get("ratings"), "ratings")
    strength, duels, team, main = {}, {}, {}, {}
    raw_duels = _mapping(r.get("duels"), "duels")
    for name, value in _mapping(r.get("strength"), "strength").items():
        try:
            strength[str(name)] = _number(value)
            duels[str(name)] = int(_number(raw_duels.get(name, 0)))
        except ValueError:
            strength.pop(str(name), None)
    for name, value in _mapping(r.get("team"), "team").items():
        try:
            team[str(name)] = _number(value)
        except ValueError:
            pass
    for name, value in _mapping(r.get("main"), "main").items():
        if isinstance(value, str):
            main[str(name)] = value
    out["ratings"] = {"strength": strength, "duels": duels, "team": team, "main": main}
    careers = {}
    for name, entry in _mapping(table.get("career"), "career").items():
        if not isinstance(entry, dict):
            continue
        try:
            fixed = dict(entry)
            for k in CAREER_INTS:
                fixed[k] = int(_number(entry.get(k) or 0))
            fixed["seconds"] = _number(entry.get("seconds") or 0.0)
            careers[str(name)] = fixed
        except ValueError:
            continue
    out["career"] = careers
    out["names"] = {str(k): str(v) for k, v in _mapping(table.get("names"), "names").items()}
    out["splits"] = {str(sid): {str(k): str(v) for k, v in split.items()}
                     for sid, split in _mapping(table.get("splits"), "splits").items() if isinstance(split, dict)}
    out["team_stats"] = {str(k): v for k, v in _mapping(table.get("team_stats"), "team_stats").items()
                         if isinstance(v, list)}
    out["map_kills"] = _mapping(table.get("map_kills"), "map_kills")
    lk = _mapping(table.get("links"), "links")
    groups = []
    for g in lk.get("groups") or ():
        if isinstance(g, list) and len(g) == 2 and isinstance(g[0], str) and isinstance(g[1], list):
            groups.append([g[0], [list(p) for p in _pairs(g[1], "a group")]])
    out["links"] = {"groups": groups, "apart": [list(p) for p in _pairs(lk.get("apart"), "apart")],
                    "together_seen": [list(p) for p in _pairs(lk.get("together_seen"), "together_seen")]}
    history = table.get("link_history") or []
    if not isinstance(history, list):
        raise ValueError("link_history is not a list")
    out["link_history"] = [h for h in history if isinstance(h, list)]
    rules = dict(_mapping(table.get("rules"), "rules"))
    ladder = rules.get("ladder")
    if ladder is not None:
        if not isinstance(ladder, list):
            raise ValueError("the rank ladder is not a list")
        if len(ladder) > MAX_RANKS:
            raise ValueError("the rank ladder has %d ranks (at most %d)" % (len(ladder), MAX_RANKS))
    out["rules"] = rules
    return out


class GlobalView:
    """One table from the hub, ready for every feature.  Never changed after it is made.  The table
    is checked first (clean_table): a table of the wrong shape raises ValueError here."""

    def __init__(self, table: dict, server_id: Optional[int] = None, extra: Optional[dict] = None) -> None:
        table = table if isinstance(table, dict) and table.get("_clean") is True \
            else dict(clean_table(table), _clean=True)
        self.table = table
        self.version = int(table.get("version") or 0)
        self.server_id = server_id
        r = table.get("ratings") or {}
        strength = dict(r.get("strength") or {})
        duels = dict(r.get("duels") or {})
        team = dict(r.get("team") or {})
        main = dict(r.get("main") or {})
        self.split = dict((table.get("splits") or {}).get(str(server_id), {})) if server_id is not None else {}
        careers = dict(table.get("career") or {})
        for name, entry in (extra or {}).items():          # quick lookups for players not in this table yet
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key") or name)
            if isinstance(entry.get("main"), str) and entry["main"] and entry["main"] != key:
                main.setdefault(key, entry["main"])
            m = entry["main"] if isinstance(entry.get("main"), str) and entry["main"] else key
            try:
                if entry.get("strength") is not None and m not in strength:
                    s, d = _number(entry["strength"]), int(_number(entry.get("duels") or 0))
                    strength[m], duels[m] = s, d
                    if entry.get("team") is not None:
                        team[m] = _number(entry["team"])
                if isinstance(entry.get("career"), dict) and key not in careers:
                    careers[key] = clean_table({"career": {key: entry["career"]}})["career"].get(key) or {}
            except (ValueError, TypeError):
                continue
        for name, as_name in self.split.items():           # a name the hub owner separated on this server
            main[name] = main.get(as_name, as_name)
        self.ratings = Ratings(strength, duels, min_duels=int(table.get("min_duels") or 100), main=main,
                               team=team or None)
        names = dict(table.get("names") or {})
        self.names = names
        self.team_stats = {k: list(v) for k, v in (table.get("team_stats") or {}).items()}
        self.map_kills = dict(table.get("map_kills") or {})
        lk = table.get("links") or {}
        self.links = mmr_alts.Links(
            main=dict(r.get("main") or {}),
            groups=tuple((m, tuple((n, w) for n, w in ns)) for m, ns in lk.get("groups") or ()),
            apart=tuple(tuple(p) for p in lk.get("apart") or ()),
            together_seen=tuple(tuple(p) for p in lk.get("together_seen") or ()))
        self.link_history = [tuple(h) for h in table.get("link_history") or ()]
        rules = table.get("rules") or {}
        self.rules = rules
        self.ranks = career.build_ranks(rules.get("ladder") or career.DEFAULT_RANKS)
        self._careers = careers
        self._xps = sorted(int(c.get("xp") or 0) for c in careers.values())

    def has(self, name: str) -> bool:
        lower = str(name).lower()
        key = self.split.get(lower, lower)
        return key in self._careers or self.ratings.key(lower) in self.ratings._duels

    # ---- stats and ranks
    def _key(self, name: str) -> str:
        lower = str(name).strip().lower()
        return self.split.get(lower, lower)

    def career(self, name: str) -> Optional[career.Career]:
        entry = self._careers.get(self._key(name))
        if not entry:
            return None
        return career.Career(
            name=str(entry.get("name") or name), xp=int(entry.get("xp") or 0), kills=int(entry.get("kills") or 0),
            deaths=int(entry.get("deaths") or 0), headshots=int(entry.get("headshots") or 0),
            knife_kills=int(entry.get("knife_kills") or 0), revives=int(entry.get("revives") or 0),
            heals=int(entry.get("heals") or 0), zones=int(entry.get("zones") or 0),
            multi_kills=int(entry.get("multi_kills") or 0), shots=int(entry.get("shots") or 0),
            hits=int(entry.get("hits") or 0), best_streak=int(entry.get("best_streak") or 0),
            seconds=float(entry.get("seconds") or 0.0), first_seen=str(entry.get("first_seen") or ""),
            last_seen=str(entry.get("last_seen") or ""))

    def find(self, name: str) -> Optional[career.Career]:
        """Exact name first (any case), then the one player whose name holds the text (CareerStore.find)."""
        found = self.career(name)
        if found is not None:
            return found
        key = str(name).strip().lower()
        if not key:
            return None
        hits = [k for k in self._careers if key in k]
        return self.career(hits[0]) if len(hits) == 1 else None

    def position(self, xp: int) -> tuple:
        above = len(self._xps) - bisect.bisect_right(self._xps, int(xp))
        return above + 1, len(self._xps)

    def count(self) -> int:
        return len(self._xps)

    def xp(self, name: str) -> Optional[int]:
        entry = self._careers.get(self._key(name))
        return int(entry.get("xp") or 0) if entry else None


# ---- the HTTPS client ---------------------------------------------------------------------------

class HubError(Exception):
    def __init__(self, status: int, text: str) -> None:
        super().__init__("%s %s" % (status, text))
        self.status, self.text = status, text


class HubClient:
    """One keep-alive connection; the key goes in a header, over HTTPS (plain http only to this PC)."""

    def __init__(self, base_url: str, key: str, timeout: float = REQUEST_TIMEOUT) -> None:
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.timeout = timeout
        self.extra_headers: dict = {}
        self._conn = None
        self._lock = threading.Lock()
        self._aborted = False

    def _connect(self, timeout: float):
        if address_problem(self.base_url):
            raise HubError(0, "the hub address is not a secure https address")
        parsed = urllib.parse.urlsplit(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        if parsed.scheme == "https":
            context = ssl.create_default_context()
            if certifi is not None:
                context.load_verify_locations(certifi.where())
            return http.client.HTTPSConnection(host, parsed.port or 443, timeout=timeout, context=context)
        return http.client.HTTPConnection(host, parsed.port or 80, timeout=timeout)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def abort(self) -> None:
        """Closing WolfRAT: cut a request in flight WITHOUT waiting for it (review 04-players 40: closing
        waited up to ~30 s for a hub that took the connection and never answered)."""
        self._aborted = True
        conn = self._conn
        sock = getattr(conn, "sock", None) if conn is not None else None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    @staticmethod
    def _read(resp) -> bytes:
        raw = resp.read(MAX_ANSWER_BYTES + 1)
        if len(raw) > MAX_ANSWER_BYTES:
            raise _TooBig()
        return raw

    def request(self, method: str, path: str, body: Optional[bytes] = None, headers: Optional[dict] = None,
                timeout: Optional[float] = None) -> tuple:
        """(status, headers dict, raw body).  Network trouble raises HubError(0, plain words)."""
        prefix = urllib.parse.urlsplit(self.base_url).path.rstrip("/")
        hdrs = {"X-TAC-Key": self.key, "User-Agent": CLIENT, "Accept-Encoding": "gzip", "Connection": "keep-alive"}
        hdrs.update(self.extra_headers)
        hdrs.update(headers or {})
        if body is not None:
            hdrs["Content-Type"] = "application/json"
            hdrs["Content-Length"] = str(len(body))
        one_off = timeout is not None and timeout != self.timeout
        with self._lock:
            for attempt in range(2):
                if self._aborted:
                    raise HubError(0, "WolfRAT is closing")
                conn = self._connect(timeout) if one_off else (self._conn or self._connect(self.timeout))
                if not one_off:
                    self._conn = conn
                try:
                    conn.request(method, prefix + path, body=body, headers=hdrs)
                    resp = conn.getresponse()
                    raw = self._read(resp)
                    got = {k.lower(): v for k, v in resp.getheaders()}
                    if got.get("content-encoding") == "gzip" and raw:
                        import zlib
                        unzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
                        raw = unzip.decompress(raw, MAX_ANSWER_BYTES + 1)
                        if len(raw) > MAX_ANSWER_BYTES or unzip.unconsumed_tail:
                            raise _TooBig()
                    if one_off:
                        conn.close()
                    return resp.status, got, raw
                except _TooBig:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    if not one_off:
                        self._conn = None
                    raise HubError(0, "the hub's answer was far too big")
                except Exception as exc:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    if not one_off:
                        self._conn = None
                    if attempt == 1 or one_off or self._aborted:
                        raise HubError(0, plain_error(exc))
        raise HubError(0, "no answer")                     # pragma: no cover

    def json(self, method: str, path: str, obj=None, timeout: Optional[float] = None) -> tuple:
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8") if obj is not None else None
        status, headers, raw = self.request(method, path, body, timeout=timeout)
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            data = {}
        return status, headers, data


class _TooBig(Exception):
    pass


def _holds_numbers(entry) -> bool:
    """A quick lookup's answer worth keeping: it has a rating or a career (the hub answers every name)."""
    return isinstance(entry, dict) and bool(entry.get("key")) and (
        entry.get("strength") is not None or isinstance(entry.get("career"), dict) or bool(entry.get("main")))


def _hub_words(data) -> str:
    """The hub's own reason (a short plain sentence), or ''."""
    text = data.get("error") if isinstance(data, dict) else None
    if not isinstance(text, str):
        return ""
    text = " ".join(text.split())
    return text if 0 < len(text) <= 200 and text.isprintable() else ""


# ---- the thread ---------------------------------------------------------------------------------

class GlobalLink:
    """The link to the hub: one background thread.  ``status`` always says, in plain words, what
    it is doing or why the boxes do nothing; the window reads ``view_mmr()`` / ``view_stats()``.

    ``quiet`` is Manual mode (manual_mode.quiet): while it is on, nothing is sent to the hub and
    nothing is asked of it; the rounds wait in the queue (review 04-players 41).  ``open_round``
    gives the match records' open round (for 'will the hub count this round?', career_panel)."""

    def __init__(self, folder: str, matches_path: str, log: Callable[[str], None] = lambda _t: None,
                 server_pid: Callable[[], Optional[int]] = lambda: None, clock: Callable[[], float] = time.time,
                 client_factory=None, mod_of_pid: Optional[Callable[[int], Optional[str]]] = None,
                 quiet: Optional[Callable[[], bool]] = None, wait_clock: Optional[Callable[[], float]] = None,
                 open_round: Optional[Callable[[], Optional[dict]]] = None) -> None:
        self.folder = folder
        self.matches_path = matches_path
        self.log = log
        self.server_pid = server_pid
        self.clock = clock                                # wall clock: times written down, round times
        # every 'is it time yet' wait: a clock that never goes back (review 04-players 50)
        self.wait_clock = wait_clock or (time.monotonic if clock is time.time else clock)
        self.quiet = quiet or (lambda: False)
        self.open_round = open_round or (lambda: None)
        self.settings = load_settings(folder)
        self.notice = ""                                  # a one-off problem the box should show
        self.outbox = self._open_outbox()
        self._client_factory = client_factory or (lambda url, key: HubClient(url, key))
        self._mod_of_pid = mod_of_pid or (lambda pid: mod_of(server_command_line(pid)))
        self._client: Optional[HubClient] = None
        self._client_for = None
        self._events: "queue.Queue" = queue.Queue()      # partial rounds and addresses from the collector
        self._ips: list = []                              # [name, ip, local hash, tries, next try, first seen] - memory only
        self._seen_ips: dict = {}                         # name_lower -> the same, while the MMR box is off - memory only
        self._ips_on = False
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._matches = None
        self._lock = threading.Lock()
        self._view_lock = threading.Lock()               # the view, the lookups and the hello swap (04-players 51)
        self.tac: Optional[bool] = None
        self._tac_pid = None
        self._tac_at = 0.0
        self._mod = None
        self.hello: Optional[dict] = None
        self._hello_at = -HELLO_EVERY
        self._hello_fails = 0
        self._next_hello = 0.0
        self._key_bad: Optional[str] = None
        self._key_bad_at = 0.0
        self.answering: Optional[bool] = None
        self._upload_trouble: Optional[str] = None       # None | "net" | "http": the last upload's failure
        self._fails = 0
        self._next_send = 0.0
        self._next_pull = 0.0
        self._next_scan = 0.0
        self._remote_version = 0
        self._lookups: dict = {}                          # name_lower -> entry from a quick lookup
        self._view: Optional[GlobalView] = None
        self._bad_table = ""
        self._records_note = ""
        self._last_crash = ""
        self.last_error = ""
        self.status = "Starting the link to the hub."
        self._ran = False
        self.outbox.retry_now()                           # a restart sends the waiting queue at once
        self._load_cache()

    # ---- the queue file ------------------------------------------------------------------------
    def _open_outbox(self) -> "Outbox":
        """wolfrat_global.db, or - when it is damaged - a fresh one with the damaged file kept beside it
        (review 04-players 2: a damaged file stopped WolfRAT starting)."""
        path = os.path.join(self.folder, DATABASE_FILE)
        try:
            box = Outbox(path, clock=self.clock)
            box.length()
            box.get("etag")
            return box
        except sqlite3.Error as exc:
            why = type(exc).__name__
        stamp = time.strftime("%Y%m%d-%H%M%S")
        moved = False
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                try:
                    os.replace(path + suffix, "%s%s.damaged-%s" % (path, suffix, stamp))
                    moved = moved or suffix == ""
                except OSError:
                    pass
        if moved:
            try:
                box = Outbox(path, clock=self.clock)
                self.notice = ("%s was damaged (%s), so WolfRAT started a new one and kept the old file as "
                               "%s.damaged-%s. Rounds that were waiting in it are not sent." % (DATABASE_FILE, why,
                                                                                           DATABASE_FILE, stamp))
                self.log(self.notice)
                return box
            except sqlite3.Error:
                pass
        self.notice = ("%s is damaged or locked and could not be replaced, so the queue is kept in memory only "
                       "this time (rounds that end while WolfRAT runs are still sent)." % DATABASE_FILE)
        self.log(self.notice)
        return Outbox(":memory:", clock=self.clock)

    # ---- settings (the window calls these) -------------------------------------------------------
    def configure(self, use_mmr: Optional[bool] = None, use_stats: Optional[bool] = None,
                  key: Optional[str] = None) -> bool:
        """False when the key was refused for its shape (nothing changed then; see BAD_KEY_SHAPE)."""
        if key is not None:
            key = key.strip()
            if key and not key_ok(key):
                return False
        with self._lock:
            was_on = bool(self.settings["use_mmr"] or self.settings["use_stats"])
            if use_mmr is not None:
                self.settings["use_mmr"] = bool(use_mmr)
            if use_stats is not None:
                self.settings["use_stats"] = bool(use_stats)
            now_on = bool(self.settings["use_mmr"] or self.settings["use_stats"])
            try:
                if was_on and not now_on:
                    self.outbox.put_state(off_since=self.clock(), retick_at=None)
                elif now_on and not was_on:
                    # The moment of the tick: rounds that started before it are never sent.
                    self.outbox.put_state(retick_at=self.clock(),
                                          off_since=self.outbox.get("off_since") or self.clock())
            except Exception as exc:                   # the box still works; the thread notes it too
                self.log("could not note the box change (%s)" % type(exc).__name__)
            if key is not None and key != self.settings["key"]:
                self.settings["key"] = key
                with self._view_lock:
                    self.hello, self._hello_at, self._key_bad = None, -HELLO_EVERY, None
                    self._hello_fails, self._next_hello = 0, 0.0
                    self._view = None
                self.outbox.put_state(hello=None)
            # The hub address is written only when it is not the default, so a later WolfRAT with a new
            # default reaches the new hub (review 04-players 48).
            to_save = dict(self.settings)
            if to_save.get("hub") == HUB_URL:
                to_save["hub"] = None
            try:
                save_settings(self.folder, to_save)
            except OSError as exc:
                self.log("could not save %s: %s" % (SETTINGS_FILE, plain_error(exc)))
        self._wake.set()
        return True

    def boxes(self) -> dict:
        return {"mmr": bool(self.settings["use_mmr"]), "stats": bool(self.settings["use_stats"])}

    def _quiet(self) -> bool:
        try:
            return bool(self.quiet())
        except Exception:
            return False

    # ---- what the features read ------------------------------------------------------------------
    def usable(self) -> bool:
        """A key the hub has accepted, and a TAC server (or none seen yet but accepted before)."""
        return bool(self.settings["key"]) and self.hello is not None and self._key_bad is None and self.tac is not False

    def view_mmr(self) -> Optional[GlobalView]:
        return self._view if self.settings["use_mmr"] and self.usable() and self._view_on() else None

    def view_stats(self) -> Optional[GlobalView]:
        return self._view if self.settings["use_stats"] and self.usable() and self._view_on() else None

    def _view_on(self) -> bool:
        hello = self.hello
        return hello is not None and hello.get("on", True)

    def _upload_ok(self) -> bool:
        """Rounds and addresses may go: a TAC server, or no server seen yet this run.  A server whose mod
        could not be read holds them (review 04-players 42: 'not sure' counted as yes)."""
        return self.tac is True or (self.tac is None and self._tac_pid is None)

    def round_counts(self) -> Optional[bool]:
        """Will the hub count the open round for XP (hub: 4 real players, never co-op)?  None = not known.
        Read on the window's thread from the collector's open round (a plain dict, replaced whole)."""
        try:
            rnd = self.open_round()
        except Exception:
            return None
        if not isinstance(rnd, dict):
            return None
        try:
            from wolfrat import coop_guard
            game = rnd.get("game")
            if isinstance(game, int) and coop_guard.is_coop(game):
                return False
            players = {str(k).rsplit("|", 1)[0] for k in list((rnd.get("spans") or {}).keys())}
        except Exception:
            return None
        view = self._view
        need = 4
        if view is not None:
            try:
                need = int(view.rules.get("min_players") or 4)
            except (TypeError, ValueError):
                need = 4
        return len(players) >= need

    def settled(self) -> bool:
        """Everything this server played has reached the hub: the queue is empty and the hub answers."""
        try:
            return self.answering is True and self._upload_trouble is None and self.outbox.length() == 0
        except Exception:
            return False

    # ---- the collector's hooks (called on the collector's thread: never wait here) ---------------
    def on_leave(self, open_round: dict, db) -> None:
        """A player left in the middle of a round: queue his part so far (the whole round so far)."""
        if not self._sending():
            return
        try:
            item = partial_item(db, open_round, self.boxes())
        except Exception as exc:                   # never let a hook hurt the collector
            self.log("could not take the open round for the hub: %s" % type(exc).__name__)
            return
        self._events.put(("partial", item))
        self._wake.set()

    def on_address(self, name: str, raw_ip, local_hash: str) -> None:
        """A new session's address (sent once, over HTTPS; never written down here).  Kept in memory
        until the hub has it (review 04-players 43)."""
        if not self.settings["key"]:
            return
        ip = ip_text(raw_ip)
        if ip:
            now = self.wait_clock()
            self._events.put(("ip", [str(name), ip, str(local_hash or ""), 0, 0.0, now]))
            self._wake.set()

    def _sending(self) -> bool:
        return (self.settings["use_mmr"] or self.settings["use_stats"]) and self.usable() and self.mark() is not None

    # ---- life --------------------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wolfrat-global-stats", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        client = self._client
        if client is not None and self._thread is not None and self._thread.is_alive():
            client.abort()                                # never wait for a request in flight
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            alive = self._thread.is_alive()
        else:
            alive = False
        self._thread = None
        if client is not None and not alive:
            client.close()
        if self._matches is not None and not alive:
            try:
                self._matches.close()
            except Exception:
                pass
            self._matches = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception as exc:                      # never let the thread die
                self.last_error = repr(exc)
                if self.last_error != self._last_crash:
                    self._last_crash = self.last_error
                    self.log("trouble in the global numbers' thread: %s" % type(exc).__name__)
                self.status = ("Something went wrong with the global numbers; trying again in 10 seconds "
                               "(the log has the details).")
                self._stop.wait(10.0)
            self._wake.wait(TICK)
            self._wake.clear()

    # ---- one turn (tests drive this) -----------------------------------------------------------
    def step(self) -> None:
        now = self.wait_clock()
        s = self.settings
        self._ran = True
        self._check_tac(now)
        if not s["key"]:
            self.status = NO_KEY
            return
        if not key_ok(s["key"]):
            self.status = BAD_KEY_SHAPE
            return
        if not (s["use_mmr"] or s["use_stats"]):
            self.status = "Both boxes are off: this server uses its own numbers, and nothing is sent to the hub."
            if self.outbox.get("off_since") is None:
                self.outbox.put_state(off_since=self.clock())
            if self.mark() is not None:
                # Dale 2026-12-16 (review 04-players 39): ticking a box again sends only rounds that
                # START after the tick, never the ones played while both were off.
                self.status += (" If a box is ticked again, only rounds that start after that are sent; "
                                "the rounds played while both are off stay on this PC.")
            return
        if self.tac is False:
            self.status = NOT_TAC
            return
        problem = address_problem(s["hub"])
        if problem:
            self.status = problem
            return
        if self._quiet():
            if self.hello is not None:                    # the rounds still go into the queue
                self._ensure_mark()
                self._drain_events()
                if now >= self._next_scan and self._upload_ok():
                    self._next_scan = now + SCAN_EVERY
                    self._scan()
            self.status = QUIET
            return
        client = self._client_now()
        if self.hello is None or now - self._hello_at >= HELLO_EVERY:
            if (self._key_bad is None and now >= self._next_hello) or (
                    self._key_bad is not None and now - self._key_bad_at >= KEY_BAD_RETRY):
                self._say_hello(client, now)
        if self.hello is None:
            if self._key_bad is None and self.answering is False:
                self.status = ("The hub is not answering yet (%s); this server uses its own numbers until it "
                               "does." % (self.last_error or "no answer"))
            return
        self._ensure_mark()
        self._drain_events()
        if self._upload_ok():
            if now >= self._next_scan:
                self._next_scan = now + SCAN_EVERY
                self._scan()
            self._offer_open_sessions()
            self._send_ips(client, now)
            if now >= self._next_send:
                self._send(client, now)
        if now >= self._next_pull or self._remote_version > (self._view.version if self._view else 0):
            self._pull(client, now)
        self._describe()

    def _client_now(self) -> HubClient:
        want = (self.settings["hub"], self.settings["key"])
        if self._client is None or self._client_for != want:
            if self._client is not None:
                self._client.close()
            self._client = self._client_factory(*want)
            self._client_for = want
        headers = {"X-TAC-Boxes": ",".join(k for k, v in self.boxes().items() if v),
                   "X-TAC-Client": CLIENT, "X-TAC-Queue": str(self.outbox.length())}
        if self._mod is not None:
            headers["X-TAC-Mod"] = self._mod[:40]       # so the hub can see the mod too (04-players 42)
        self._client.extra_headers = headers
        return self._client

    def _check_tac(self, now: float) -> None:
        pid = None
        try:
            pid = self.server_pid()
        except Exception:
            pid = None
        if pid is None:
            return                                          # no server seen: keep what was known
        if pid != self._tac_pid or (self.tac is None and now - self._tac_at >= TAC_RECHECK):
            try:
                mod = self._mod_of_pid(pid)
            except Exception:
                mod = None
            self._mod = mod
            self.tac = is_tac(mod)
            self._tac_pid = pid
            self._tac_at = now

    def _say_hello(self, client: HubClient, now: float) -> None:
        self._hello_at = now
        try:
            status, _h, data = client.json("GET", "/api/v1/hello")
        except HubError as exc:
            self._hello_failed(now, exc.text)
            return
        if status == 200:
            if not isinstance(data, dict) or isinstance(data.get("server_id"), bool) \
                    or not isinstance(data.get("server_id"), int):
                # a web page or another service answering at the hub's address (04-players 67)
                self._hello_failed(now, "something answers at the hub's address, but it is not the FMJ hub")
                return
            self._answer_back()
            self._hello_fails, self._next_hello = 0, 0.0
            with self._view_lock:
                self.hello = data
                self._key_bad = None
                if self._view is not None and self._view.server_id != data.get("server_id"):
                    self._view = GlobalView(self._view.table, data.get("server_id"), dict(self._lookups))
            self.outbox.put_state(hello=json.dumps(data), hello_key=_key_tag(self.settings["key"]))
        elif status in (401, 403):
            self._answer_back()
            self._key_bad = _hub_words(data) or "no reason given"
            self._key_bad_at = now
            with self._view_lock:
                self.hello = None
            self.outbox.put_state(hello=None)             # not trusted again after a restart (04-players 68)
            self.log("the hub refused the key: %s" % self._key_bad)
        else:
            self._hello_failed(now, "the hub answered with an error (HTTP %d)" % status)

    def _hello_failed(self, now: float, why: str) -> None:
        """A hello that failed waits longer each time, like the uploads (review 04-players 45)."""
        self._trouble(why)
        self._next_hello = now + backoff(self._hello_fails)
        self._hello_fails += 1

    def mark(self) -> Optional[int]:
        """The last local round NOT to send (rounds after it are sent), for this key's server."""
        sid = (self.hello or {}).get("server_id")
        if sid is None:
            return None
        value = self.outbox.get("mark:%s" % sid)
        return int(value) if value is not None else None

    def _ensure_mark(self) -> None:
        """First time this server's box is on: only rounds that START from now on are sent (Dale).
        Our own server's history went in through the hub's import: everything after the last
        imported round is sent."""
        hello = self.hello or {}
        sid = hello.get("server_id")
        if sid is None:
            return
        if self.outbox.get("mark:%s" % sid) is not None:
            self._after_off(sid)
            return
        db = self._db()
        if db is None:
            return
        self.outbox.put_state(off_since=None, retick_at=None)      # the first tick: the rule below
        seeded = hello.get("seeded_through")
        if seeded is not None:
            mark = int(seeded)
            sess = int(hello.get("seeded_sessions") or 0)
            kill = int(hello.get("seeded_kills") or 0)
        else:
            # The newest round that has ended or has players: an EMPTY open round's number is given again
            # to the next round when the collector deletes it, and that next round must go (04-players 66).
            mark = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM rounds WHERE ended IS NOT NULL"
                                  " OR id IN (SELECT round_id FROM round_spans)").fetchone()[0])
            sess = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM sessions").fetchone()[0])
            kill = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM kills").fetchone()[0])
        self.outbox.put_state(**{"mark:%s" % sid: mark, "sent:%s" % sid: mark, "sess:%s" % sid: sess,
                                 "kill:%s" % sid: kill, "open:%s" % sid: "[]"})
        self.log("sending to the hub from round %d on (server %s)" % (mark + 1, sid))

    def _after_off(self, sid) -> None:
        """A box ticked again after both were off (Dale 2026-12-16): move the marks past every round,
        session and kill that STARTED before the tick, so only what starts after it is sent.  Never
        moves a mark back.  Rounds queued before the boxes went off still go (they were played
        while a box was on)."""
        if self.outbox.get("off_since") is None:
            return
        db = self._db()
        if db is None:
            return                                   # tried again next turn, before anything is scanned
        try:
            tick = float(self.outbox.get("retick_at") or self.clock())
        except (TypeError, ValueError):
            tick = self.clock()

        def mark_of(key):
            try:
                return int(self.outbox.get("%s:%s" % (key, sid)) or 0)
            except (TypeError, ValueError):
                return 0

        # An empty open round's number is given again to the next round when the collector deletes
        # it (04-players 66): only rounds that ended or have players count as 'started before'.
        top = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM rounds WHERE started < ? AND (ended IS NOT NULL"
                             " OR id IN (SELECT round_id FROM round_spans))", (tick,)).fetchone()[0])
        sess = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM sessions WHERE joined < ?", (tick,)).fetchone()[0])
        kill = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM kills WHERE t < ?", (tick,)).fetchone()[0])
        mark = max(mark_of("mark"), top)
        sent = max(mark_of("sent"), mark)
        above = {r for r in json.loads(self.outbox.get("above:%s" % sid) or "[]") if r > sent}
        self.outbox.put_state(**{"mark:%s" % sid: mark, "sent:%s" % sid: sent,
                                 "sess:%s" % sid: max(mark_of("sess"), sess),
                                 "kill:%s" % sid: max(mark_of("kill"), kill),
                                 "above:%s" % sid: json.dumps(sorted(above)),
                                 "off_since": None, "retick_at": None})
        self.log("a box was ticked again: only rounds that start from now on are sent (from round %d on); "
                 "the rounds played while both boxes were off stay on this PC" % (mark + 1))

    def trim_plan(self):
        """For the daily tidy of the match records (match_trim.py; Dale 2026-12-16, round 3b)."""
        return trim_plan_for(self.outbox, self.settings, (self.hello or {}).get("server_id"))

    def _db(self):
        if self._matches is None:
            if not os.path.exists(self.matches_path):
                return None
            try:
                # the path is put in a file: address, so '#', '?' and '%' in a folder name are encoded
                # (04-players 49: 'Server #2' opened the wrong file and nothing was ever sent)
                where = urllib.parse.quote(os.path.abspath(self.matches_path).replace("\\", "/"), safe="/:")
                self._matches = sqlite3.connect("file:%s?mode=ro" % where, uri=True, timeout=10,
                                                check_same_thread=False)
            except sqlite3.Error:
                return None
        return self._matches

    def _drain_events(self) -> None:
        mark = self.mark()
        while True:
            try:
                kind, item = self._events.get_nowait()
            except queue.Empty:
                return
            if kind == "ip":
                self._hold_ip(item)
                if self.settings["use_mmr"] and self.usable() and self._upload_ok() and len(self._ips) < IP_HELD_MAX:
                    self._ips.append(list(item))
            elif kind == "partial" and mark is not None and item["local_id"] > mark:
                self.outbox.enqueue("round:%d" % item["local_id"], item, final=False)

    def _hold_ip(self, item: list) -> None:
        """The last address of each name seen this run, in memory only, so that ticking the MMR box while
        players are on still sends theirs (review 04-players 43)."""
        self._seen_ips[str(item[0]).lower()] = list(item)
        if len(self._seen_ips) > IP_HELD_MAX:
            oldest = sorted(self._seen_ips, key=lambda k: self._seen_ips[k][5])[:len(self._seen_ips) - IP_HELD_MAX]
            for k in oldest:
                del self._seen_ips[k]

    def _offer_open_sessions(self) -> None:
        """When the MMR box becomes usable: the addresses of everyone still on the server (an open session
        in the match records), once."""
        want = bool(self.settings["use_mmr"]) and self.usable()
        if want and not self._ips_on and self._seen_ips:
            db = self._db()
            on_now = set()
            if db is not None:
                try:
                    on_now = {r[0] for r in db.execute('SELECT name_lower FROM sessions WHERE "left" IS NULL')}
                except sqlite3.Error:
                    on_now = set()
            queued = {str(e[0]).lower() for e in self._ips}
            for key, item in self._seen_ips.items():
                if key in on_now and key not in queued and len(self._ips) < IP_HELD_MAX:
                    self._ips.append([item[0], item[1], item[2], 0, 0.0, item[5]])
        self._ips_on = want

    def _check_records(self, db, sid) -> bool:
        """The match records file was replaced (deleted, restored from an older copy, a new PC): its newest
        round is below what was already sent.  Say so and start a fresh place (review 04-players 4: nothing
        was sent, silently, until the new numbers passed the old ones).  True when a fresh place was made."""
        sent = int(self.outbox.get("sent:%s" % sid) or 0)
        sess_mark = int(self.outbox.get("sess:%s" % sid) or 0)
        top = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM rounds").fetchone()[0])
        top_sess = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM sessions").fetchone()[0])
        if top >= sent and top_sess >= sess_mark:
            return False
        top_kill = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM kills").fetchone()[0])
        self.outbox.put_state(**{"mark:%s" % sid: top, "sent:%s" % sid: top, "above:%s" % sid: "[]",
                                 "sess:%s" % sid: top_sess, "kill:%s" % sid: top_kill, "open:%s" % sid: "[]"})
        # The confirmations were for the old file's numbers: the daily tidy must not use them here.
        self.outbox.clear_sent()
        self._records_note = ("The match records file holds fewer rounds than were already sent to the hub (it was "
                              "replaced or restored from an older copy), so WolfRAT sends from round %d of the new "
                              "file on. The hub may hold new rounds whose numbers it has seen before until the hub "
                              "owner looks at them." % (top + 1))
        self.log(self._records_note)
        return True

    def _scan(self) -> None:
        """Rounds that have ended since the last look, new and finished sessions, stray kills."""
        db = self._db()
        sid = (self.hello or {}).get("server_id")
        if db is None or sid is None:
            return
        if self._check_records(db, sid):
            return
        counts = self.boxes()
        # 'sent' = every round up to it has been queued; 'above' = rounds queued past a round that
        # is still open (the open one is sent when it ends)
        sent = int(self.outbox.get("sent:%s" % sid) or 0)
        above = set(json.loads(self.outbox.get("above:%s" % sid) or "[]"))
        for round_id, ended in db.execute("SELECT id, ended FROM rounds WHERE id > ? ORDER BY id", (sent,)).fetchall():
            if ended is None or round_id in above:
                continue
            item = round_item(db, round_id, True, counts)
            if item is None:
                continue
            above.add(round_id)
            marks = {"above:%s" % sid: json.dumps(sorted(above))}
            if not item["spans"]:           # an empty round (nobody played) gives nothing
                self.outbox.put_state(**marks)
            else:
                self.outbox.enqueue("round:%d" % round_id, item, final=True, **marks)
        # (a round left open for six hours is a leftover of a crash, not a round being played)
        still_open = db.execute("SELECT MIN(id) FROM rounds WHERE id > ? AND ended IS NULL AND started > ?",
                                (sent, self.clock() - 21600.0)).fetchone()[0]
        top = db.execute("SELECT COALESCE(MAX(id), 0) FROM rounds").fetchone()[0]
        new_sent = (still_open - 1) if still_open is not None else max([sent] + sorted(above))
        new_sent = max(sent, min(new_sent, top))
        if new_sent != sent or any(r <= new_sent for r in above):
            above = {r for r in above if r > new_sent}
            self.outbox.put_state(**{"sent:%s" % sid: new_sent, "above:%s" % sid: json.dumps(sorted(above))})
        # sessions: new ones, and the ones sent while still open that have ended since
        sess_mark = int(self.outbox.get("sess:%s" % sid) or 0)
        open_ids = set(json.loads(self.outbox.get("open:%s" % sid) or "[]"))
        rows = db.execute('SELECT id, name_lower, name, joined, "left" FROM sessions WHERE id > ? ORDER BY id LIMIT 500',
                          (sess_mark,)).fetchall()
        if open_ids:
            marks = ",".join("?" * len(open_ids))
            rows += db.execute('SELECT id, name_lower, name, joined, "left" FROM sessions WHERE id IN (%s)'
                               ' AND "left" IS NOT NULL' % marks, tuple(open_ids)).fetchall()
        if rows:
            new_mark = max([sess_mark] + [r[0] for r in rows if r[0] > sess_mark])
            for r in rows:
                if r[4] is None:
                    open_ids.add(r[0])
                else:
                    open_ids.discard(r[0])
            self.outbox.enqueue("sessions:%d:%d" % (new_mark, len(rows)) + (":%d" % int(self.clock())),
                                {"kind": "sessions", "rows": [list(r) for r in rows]}, final=True,
                                **{"sess:%s" % sid: new_mark, "open:%s" % sid: json.dumps(sorted(open_ids))})
        # kills made between rounds (rare)
        kill_mark = int(self.outbox.get("kill:%s" % sid) or 0)
        loose = db.execute("SELECT id, t, how, killer_lower, victim_lower FROM kills WHERE id > ? AND round_id IS NULL"
                           " ORDER BY id LIMIT 500", (kill_mark,)).fetchall()
        top = db.execute("SELECT COALESCE(MAX(id), 0) FROM kills").fetchone()[0]
        if loose:
            self.outbox.enqueue("loose:%d" % loose[-1][0], {"kind": "loose_kills", "counts": counts,
                                                            "rows": [list(r) for r in loose]},
                                final=True, **{"kill:%s" % sid: loose[-1][0]})
        elif top > kill_mark:
            # move past kills that belong to rounds; never past a kill a round may still claim (2 s)
            safe = db.execute("SELECT COALESCE(MAX(id), ?) FROM kills WHERE id > ? AND t < ?",
                              (kill_mark, kill_mark, self.clock() - 10.0)).fetchone()[0]
            if safe > kill_mark:
                self.outbox.put_state(**{"kill:%s" % sid: safe})

    def _send_ips(self, client: HubClient, now: float) -> None:
        """Each address waits (growing wait) until the hub takes it; forgotten after IP_KEEP (memory only)."""
        if not (self.settings["use_mmr"] and self.usable()):
            self._ips = []
            return
        keep = []
        for entry in self._ips:
            name, ip, local_hash, tries, next_try, first = entry
            if now - first > IP_KEEP:
                continue
            if now < next_try:
                keep.append(entry)
                continue
            try:
                status, _h, data = client.json("POST", "/api/v1/ip", {"name": name, "ip": ip, "local_hash": local_hash},
                                               timeout=LOOKUP_TIMEOUT if tries == 0 else None)
            except HubError:
                status, data = 0, {}
            if status == 200:
                got = data.get("entry") if isinstance(data, dict) else None
                if _holds_numbers(got):
                    self._add_lookup(name, got)
            elif status not in (400, 401, 403):
                keep.append([name, ip, local_hash, tries + 1, now + backoff(tries), first])
        self._ips = keep

    def _add_lookup(self, name: str, entry: dict) -> None:
        with self._view_lock:
            if len(self._lookups) >= MAX_LOOKUPS and str(name).lower() not in self._lookups:
                return
            self._lookups[str(name).lower()] = entry
            view = self._view
            if view is not None:
                try:
                    self._view = GlobalView(view.table, view.server_id, dict(self._lookups))
                except (ValueError, TypeError, AttributeError):
                    self._lookups.pop(str(name).lower(), None)

    def lookup(self, name: str) -> None:
        """A joining player not in the table: one quick lookup (LOOKUP_TIMEOUT) on a short thread,
        so the join placement has his number if the hub answers in time.  Never waits.  Nothing is
        asked with both boxes off or in Manual mode (review 04-players 38)."""
        s = self.settings
        if not (s["use_mmr"] or s["use_stats"]) or self._quiet() or address_problem(s["hub"]):
            return
        view = self._view
        if view is None or view.has(name) or not self.usable():
            return
        url, key = s["hub"], s["key"]

        def go():
            try:
                client = HubClient(url, key, timeout=LOOKUP_TIMEOUT)
                status, _h, data = client.json("GET", "/api/v1/player?name=%s" % urllib.parse.quote(str(name)))
                client.close()
            except HubError:
                return
            if status == 200 and _holds_numbers(data):
                self._add_lookup(name, data)
        threading.Thread(target=go, name="wolfrat-global-lookup", daemon=True).start()

    def _send(self, client: HubClient, now: float) -> None:
        rows = self.outbox.due(now)
        if not rows:
            return
        batch, size = [], 0
        for row in rows:
            if batch and size + len(row[2]) > BATCH_BYTES:
                break
            batch.append(row)
            size += len(row[2])
        body = ('{"items":[' + ",".join(r[2] for r in batch) + "]}").encode("utf-8")
        try:
            status, headers, raw = client.request("POST", "/api/v1/upload", body)
        except HubError as exc:
            self._trouble(exc.text)
            self._upload_trouble = "net"
            self._delay(batch)
            return
        if status == 200:
            self._uploads_back()
            self._fails = 0
            self.outbox.done([(r[0], r[2]) for r in batch])
            try:
                self._remote_version = int(json.loads(raw.decode("utf-8")).get("version") or 0)
            except (ValueError, UnicodeDecodeError, AttributeError, TypeError):
                pass
            if len(rows) == len(batch) and len(rows) == BATCH_ITEMS:
                self._wake.set()                            # more waiting: go again at once
            return
        if status == 400 and len(batch) > 1:
            for row in batch:                               # find the one the hub will not take
                one = ('{"items":[' + row[2] + "]}").encode("utf-8")
                try:
                    st, _h, _raw = client.request("POST", "/api/v1/upload", one)
                except HubError as exc:
                    self._trouble(exc.text)
                    self._upload_trouble = "net"
                    self._delay([row])
                    return
                if st == 200:
                    self.outbox.done([(row[0], row[2])])
                elif st == 400:
                    self.log("the hub would not take %s: dropped" % row[1])
                    self.outbox.drop([row[0]])
                else:
                    self._delay([row])
            return
        if status == 400:
            self.log("the hub would not take %s: dropped" % batch[0][1])
            self.outbox.drop([batch[0][0]])
            return
        if status in (401, 403):
            self._answer_back()
            self._key_bad = "it was refused while sending rounds"
            self._key_bad_at = now
            with self._view_lock:
                self.hello = None
            self.outbox.put_state(hello=None)
            self._delay(batch, KEY_BAD_RETRY)
            return
        retry = None
        if status == 429:
            try:
                retry = float(headers.get("retry-after") or 30)
            except ValueError:
                retry = 30.0
            self._answer_back()
        else:
            self._upload_refused(status)
        self._delay(batch, retry)

    def _uploads_back(self) -> None:
        if self._upload_trouble == "http":
            self.log("the hub takes uploads again")
        self._upload_trouble = None
        self._answer_back(upload=True)

    def _upload_refused(self, status: int) -> None:
        """The hub answers but did not take an upload (5xx): logged once until an upload goes again; the
        table pulls that do work no longer reset the uploads' wait (review 04-players 45)."""
        if self._upload_trouble != "http":
            self.log("the hub did not take the uploads (HTTP %d); the queue waits and is tried again" % status)
        self._upload_trouble = "http"
        self.last_error = "HTTP %d" % status

    def _delay(self, batch, wait: Optional[float] = None) -> None:
        self._fails += 1
        wait = backoff(self._fails - 1) if wait is None else wait
        self._next_send = self.wait_clock() + wait
        self.outbox.retry_later([r[0] for r in batch], wait)

    def _pull(self, client: HubClient, now: float) -> None:
        self._next_pull = now + PULL_EVERY
        etag = self.outbox.get("etag") if self._view is not None else None
        try:
            status, headers, raw = client.request("GET", "/api/v1/table", headers={"If-None-Match": etag} if etag else {})
        except HubError as exc:
            self._trouble(exc.text)
            return
        if status == 304:
            self._answer_back()
            self._remote_version = self._view.version if self._view else 0
            return
        if status == 200:
            self._answer_back()
            sid = (self.hello or {}).get("server_id")
            # Check the table FIRST and keep it only when it can be read (review 04-players 2).
            try:
                table = json.loads(raw.decode("utf-8"))
                fresh = GlobalView(table, sid)
            except Exception as exc:
                why = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) \
                    else "it could not be read"
                if self._bad_table != why:
                    self.log("the hub sent numbers WolfRAT cannot use (%s); the last good numbers stay in use" % why)
                self._bad_table = why
                self._remote_version = self._view.version if self._view else 0
                return
            self._bad_table = ""
            with self._view_lock:
                # unknown players' lookups that the new table holds are not needed any more (04-players 65)
                self._lookups = {k: v for k, v in self._lookups.items() if not fresh.has(k)}
                self._view = GlobalView(fresh.table, sid, dict(self._lookups)) if self._lookups else fresh
                self._remote_version = self._view.version
            self.outbox.put_cache("table", raw)
            self.outbox.put_state(etag=headers.get("etag") or "")
        elif status == 403:
            self._answer_back()
            with self._view_lock:
                if self.hello is not None:
                    self.hello = dict(self.hello, on=False)
        else:
            self._trouble("the hub answered with an error (HTTP %d)" % status)

    def _refresh_view(self) -> None:
        with self._view_lock:
            view = self._view
            if view is not None:
                self._view = GlobalView(view.table, view.server_id, dict(self._lookups))

    def _load_cache(self) -> None:
        """A restart with the hub down still has the last numbers (and the last hello for this key).
        Anything wrong with the saved numbers = no saved numbers, never a failed start (04-players 2)."""
        try:
            hello = self.outbox.get("hello")
            if hello and self.outbox.get("hello_key") == _key_tag(self.settings["key"]):
                saved = json.loads(hello)
                if isinstance(saved, dict) and isinstance(saved.get("server_id"), int):
                    self.hello = saved
        except Exception:
            self.hello = None
        try:
            raw = self.outbox.cached("table")
            if raw:
                self._view = GlobalView(json.loads(raw.decode("utf-8")), (self.hello or {}).get("server_id"))
        except Exception as exc:
            self._view = None
            try:
                self.outbox.drop_cache("table")
                self.outbox.put_state(etag=None)
            except Exception:
                pass
            self.log("the saved global numbers could not be read (%s); waiting for new ones from the hub"
                     % type(exc).__name__)

    # ---- saying what is going on ---------------------------------------------------------------
    def _trouble(self, why: str) -> None:
        self.last_error = why
        if self.answering is not False:
            self.log("the hub is not answering (%s); the queue waits and is sent when it answers again" % why)
        self.answering = False

    def _answer_back(self, upload: bool = False) -> None:
        if self.answering is False:
            self.log("the hub is answering again")
            if upload or self._upload_trouble != "http":
                self._fails = 0
                self._next_send = 0.0
                self.outbox.retry_now()                   # the queue goes now, not after its last wait
                self._wake.set()
        self.answering = True

    def _describe(self) -> None:
        h = self.hello or {}
        parts = []
        name = h.get("name") if isinstance(h.get("name"), str) and h.get("name") else "(no name yet)"
        if self.answering is False:
            parts.append("The hub is not answering (%s): using the last numbers it sent; the queue waits." % (
                self.last_error or "no answer"))
        else:
            parts.append("Hub: answering. This server: %s." % name)
        if self._upload_trouble == "http":
            parts.append("The hub did not take the last upload (%s); the queue waits and is tried again."
                         % (self.last_error or "an error"))
        off = not h.get("on", True)
        if off:
            parts.append("The hub owner has switched this server off: its rounds count for nothing and this server "
                         "uses its own numbers.")
        if h.get("held"):
            parts.append("The hub is holding this server's new rounds (the key was used from two places?).")
        if self.tac is None and self._tac_pid is not None:
            parts.append(MOD_UNKNOWN)
        if self._bad_table:
            parts.append("The hub's latest numbers could not be used (%s); the last good ones stay in use."
                         % self._bad_table)
        view = self._view
        if view is not None and not off:
            if self.settings["use_mmr"]:
                parts.append("Global MMR: %d players rated. Players with fewer than %d duels on the hub show as "
                             "NEW, even if this server rated them before." % (view.ratings.known(), view.ratings._min))
            if self.settings["use_stats"]:
                parts.append("Global stats: %d players, %d ranks." % (view.count(), len(view.ranks)))
        elif view is None:
            parts.append("Waiting for the hub's numbers.")
        if self._records_note:
            parts.append(self._records_note)
        waiting = self.outbox.length()
        parts.append("%d upload%s waiting." % (waiting, "" if waiting == 1 else "s"))
        if self.settings["hub"] != HUB_URL:
            parts.append("Hub address: %s." % self.settings["hub"])
        self.status = " ".join(parts)

    def describe_now(self) -> str:
        """The status line for the box (also when the thread has not run a turn yet)."""
        if not self.settings["key"]:
            return NO_KEY
        if not key_ok(self.settings["key"]):
            return BAD_KEY_SHAPE
        if self._key_bad:
            return ("The hub refused this key (%s). Check the key with the hub owner on the FMJ Discord and paste "
                    "it again; the boxes do nothing until then." % self._key_bad.rstrip("."))
        if self.tac is False:
            return NOT_TAC
        text = self.status
        if self.notice:
            text = self.notice + " " + text
        return text


def trim_plan_for(outbox: "Outbox", settings: dict, server_id):
    """The daily tidy's rule for this server (match_trim.py), from the queue on disk.

    On the hub (a box ticked and a key): confirmed rows go from before today; every other row
    goes after 90 days only at or below the 'sent' / session / kill marks (the link never
    sends anything at or below them again: ``_scan`` only reads above them, and a box ticked
    again moves them past everything that started before the tick).  Rows in the queue, and
    sessions sent while open, never go.  No hello yet this run (no server id): no marks, so
    only confirmed rows go.  Off the hub: the 90-day rule, the queue never touched."""
    from wolfrat import match_trim
    queued_rounds, queued_sessions, queued_kills = outbox.queued_ids()
    if not (settings.get("use_mmr") or settings.get("use_stats")) or not settings.get("key"):
        return match_trim.local_plan(queued_rounds, queued_sessions, queued_kills)

    def mark(name):
        if server_id is None:
            return None
        value = outbox.get("%s:%s" % (name, server_id))
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    sent, sess, kill = mark("sent"), mark("sess"), mark("kill")
    if mark("mark") is None:
        sent = sess = kill = None                 # the first tick has not been settled yet
    try:
        open_ids = json.loads(outbox.get("open:%s" % server_id) or "[]") if server_id is not None else []
    except ValueError:
        open_ids = []
        sess = None                               # can't tell which sessions go again: keep them
    return match_trim.global_plan(outbox.sent_ids("round"), outbox.sent_ids("session"),
                                  use_mmr=bool(settings.get("use_mmr")), never_sent_round=sent,
                                  never_sent_session=sess, never_sent_kill=kill,
                                  queued_rounds=queued_rounds, queued_sessions=queued_sessions,
                                  queued_kills=queued_kills, open_sessions=open_ids)


def _key_tag(key: str) -> str:
    import hashlib
    return hashlib.sha256(("tag:" + (key or "")).encode("utf-8")).hexdigest()[:16]


__all__ = ["GlobalLink", "GlobalView", "Outbox", "HubClient", "HubError", "round_item", "partial_item", "backoff",
           "load_settings", "save_settings", "mod_of", "is_tac", "ip_text", "clean_table", "address_problem",
           "key_ok", "plain_error", "SETTINGS_FILE", "DATABASE_FILE", "HUB_URL"]
