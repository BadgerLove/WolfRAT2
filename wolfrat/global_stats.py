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
IP_TRIES = 5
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
    """

    def __init__(self, path: str, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(self.SCHEMA)
        self.db.commit()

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
        """Take sent items out - only if they were not replaced while being sent."""
        with self._lock:
            for item_id, payload in ids_payloads:
                self.db.execute("DELETE FROM outbox WHERE id = ? AND payload = ?", (item_id, payload))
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
    """True for the TAC mod (revx02 and later revx packs), False for anything else, None unknown."""
    if mod is None:
        return None
    return mod.startswith("revx")


# ---- the hub's numbers, as WolfRAT reads them ---------------------------------------------------

class GlobalView:
    """One table from the hub, ready for every feature.  Never changed after it is made."""

    def __init__(self, table: dict, server_id: Optional[int] = None, extra: Optional[dict] = None) -> None:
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
            key = entry.get("key") or name
            if entry.get("main") and entry["main"] != key:
                main.setdefault(key, entry["main"])
            m = entry.get("main") or key
            if entry.get("strength") is not None and m not in strength:
                strength[m] = float(entry["strength"])
                duels[m] = int(entry.get("duels") or 0)
                if entry.get("team") is not None:
                    team[m] = float(entry["team"])
            if entry.get("career") and key not in careers:
                careers[key] = entry["career"]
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
    def __init__(self, status: int, text: str, retry_after: Optional[float] = None) -> None:
        super().__init__("%s %s" % (status, text))
        self.status, self.text, self.retry_after = status, text, retry_after


class HubClient:
    """One keep-alive connection; the key goes in a header, over HTTPS."""

    def __init__(self, base_url: str, key: str, timeout: float = REQUEST_TIMEOUT) -> None:
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.timeout = timeout
        self.extra_headers: dict = {}
        self._conn = None
        self._lock = threading.Lock()

    def _connect(self, timeout: float):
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

    def request(self, method: str, path: str, body: Optional[bytes] = None, headers: Optional[dict] = None,
                timeout: Optional[float] = None) -> tuple:
        """(status, headers dict, raw body).  Network trouble raises HubError(0, ...)."""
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
                conn = self._connect(timeout) if one_off else (self._conn or self._connect(self.timeout))
                if not one_off:
                    self._conn = conn
                try:
                    conn.request(method, prefix + path, body=body, headers=hdrs)
                    resp = conn.getresponse()
                    raw = resp.read()
                    got = {k.lower(): v for k, v in resp.getheaders()}
                    if got.get("content-encoding") == "gzip" and raw:
                        import gzip
                        raw = gzip.decompress(raw)
                    if one_off:
                        conn.close()
                    return resp.status, got, raw
                except Exception as exc:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    if not one_off:
                        self._conn = None
                    if attempt == 1 or one_off:
                        raise HubError(0, "%s: %s" % (type(exc).__name__, exc))
        raise HubError(0, "no answer")                     # pragma: no cover

    def json(self, method: str, path: str, obj=None, timeout: Optional[float] = None) -> tuple:
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8") if obj is not None else None
        status, headers, raw = self.request(method, path, body, timeout=timeout)
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            data = {}
        return status, headers, data


# ---- the thread ---------------------------------------------------------------------------------

class GlobalLink:
    """The link to the hub: one background thread.  ``status`` always says, in plain words, what
    it is doing or why the boxes do nothing; the window reads ``view_mmr()`` / ``view_stats()``."""

    def __init__(self, folder: str, matches_path: str, log: Callable[[str], None] = lambda _t: None,
                 server_pid: Callable[[], Optional[int]] = lambda: None, clock: Callable[[], float] = time.time,
                 client_factory=None, mod_of_pid: Optional[Callable[[int], Optional[str]]] = None) -> None:
        self.folder = folder
        self.matches_path = matches_path
        self.log = log
        self.server_pid = server_pid
        self.clock = clock
        self.settings = load_settings(folder)
        self.outbox = Outbox(os.path.join(folder, DATABASE_FILE), clock=clock)
        self._client_factory = client_factory or (lambda url, key: HubClient(url, key))
        self._mod_of_pid = mod_of_pid or (lambda pid: mod_of(server_command_line(pid)))
        self._client: Optional[HubClient] = None
        self._client_for = None
        self._events: "queue.Queue" = queue.Queue()      # partial rounds and addresses from the collector
        self._ips: list = []                              # [name, ip, local hash, tries] - memory only, never disk
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._matches = None
        self._lock = threading.Lock()
        self.tac: Optional[bool] = None
        self._tac_pid = None
        self.hello: Optional[dict] = None
        self._hello_at = 0.0
        self._key_bad: Optional[str] = None
        self._key_bad_at = 0.0
        self.answering: Optional[bool] = None
        self._fails = 0
        self._next_send = 0.0
        self._next_pull = 0.0
        self._next_scan = 0.0
        self._remote_version = 0
        self._lookups: dict = {}                          # name_lower -> entry from a quick lookup
        self._view: Optional[GlobalView] = None
        self.last_error = ""
        self.status = "Not started."
        self.outbox.retry_now()                           # a restart sends the waiting queue at once
        self._load_cache()

    # ---- settings (the window calls these) -------------------------------------------------------
    def configure(self, use_mmr: Optional[bool] = None, use_stats: Optional[bool] = None,
                  key: Optional[str] = None) -> None:
        with self._lock:
            if use_mmr is not None:
                self.settings["use_mmr"] = bool(use_mmr)
            if use_stats is not None:
                self.settings["use_stats"] = bool(use_stats)
            if key is not None and key.strip() != self.settings["key"]:
                self.settings["key"] = key.strip()
                self.hello, self._hello_at, self._key_bad = None, 0.0, None
                self._view = None
                self.outbox.put_state(hello=None)
            try:
                save_settings(self.folder, self.settings)
            except OSError as exc:
                self.log("could not save %s: %s" % (SETTINGS_FILE, exc))
        self._wake.set()

    def boxes(self) -> dict:
        return {"mmr": bool(self.settings["use_mmr"]), "stats": bool(self.settings["use_stats"])}

    # ---- what the features read ------------------------------------------------------------------
    def usable(self) -> bool:
        """A key the hub has accepted, and a TAC server (or none seen yet but accepted before)."""
        return bool(self.settings["key"]) and self.hello is not None and self._key_bad is None and self.tac is not False

    def view_mmr(self) -> Optional[GlobalView]:
        return self._view if self.settings["use_mmr"] and self.usable() and self._view_on() else None

    def view_stats(self) -> Optional[GlobalView]:
        return self._view if self.settings["use_stats"] and self.usable() and self._view_on() else None

    def _view_on(self) -> bool:
        return self.hello is not None and self.hello.get("on", True)

    # ---- the collector's hooks (called on the collector's thread: never wait here) ---------------
    def on_leave(self, open_round: dict, db) -> None:
        """A player left in the middle of a round: queue his part so far (the whole round so far)."""
        if not self._sending():
            return
        try:
            item = partial_item(db, open_round, self.boxes())
        except Exception as exc:                   # never let a hook hurt the collector
            self.log("could not take the open round for the hub: %r" % (exc,))
            return
        self._events.put(("partial", item))
        self._wake.set()

    def on_address(self, name: str, raw_ip, local_hash: str) -> None:
        """A new session's address (sent once, over HTTPS; never written down here)."""
        if not (self.settings["use_mmr"] and self.usable()):
            return
        ip = ip_text(raw_ip)
        if ip:
            self._events.put(("ip", [str(name), ip, str(local_hash or ""), 0]))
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
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        self._thread = None
        if self._client is not None:
            self._client.close()
        if self._matches is not None:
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
                self.status = "Trouble with the global numbers, trying again: %r" % (exc,)
                self._stop.wait(10.0)
            self._wake.wait(TICK)
            self._wake.clear()

    # ---- one turn (tests drive this) -----------------------------------------------------------
    def step(self) -> None:
        now = self.clock()
        s = self.settings
        self._check_tac()
        if not s["key"]:
            self.status = NO_KEY
            return
        if not (s["use_mmr"] or s["use_stats"]):
            self.status = "Both boxes are off: this server uses its own numbers. Nothing is sent to the hub."
            return
        if self.tac is False:
            self.status = NOT_TAC
            return
        client = self._client_now()
        if self.hello is None or now - self._hello_at >= HELLO_EVERY:
            if self._key_bad is None or now - self._key_bad_at >= KEY_BAD_RETRY:
                self._say_hello(client, now)
        if self.hello is None:
            if self._key_bad is None and self.answering is False:
                self.status = "The hub is not answering yet; this server uses its own numbers until it does."
            return
        self._ensure_mark()
        self._drain_events()
        if now >= self._next_scan:
            self._next_scan = now + SCAN_EVERY
            self._scan()
        self._send_ips(client)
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
        self._client.extra_headers = {"X-TAC-Boxes": ",".join(k for k, v in self.boxes().items() if v),
                                      "X-TAC-Client": CLIENT, "X-TAC-Queue": str(self.outbox.length())}
        return self._client

    def _check_tac(self) -> None:
        pid = None
        try:
            pid = self.server_pid()
        except Exception:
            pid = None
        if pid is None:
            return                                          # no server seen: keep what was known
        if pid != self._tac_pid:
            try:
                self.tac = is_tac(self._mod_of_pid(pid))
            except Exception:
                self.tac = None
            self._tac_pid = pid

    def _say_hello(self, client: HubClient, now: float) -> None:
        self._hello_at = now
        try:
            status, _h, data = client.json("GET", "/api/v1/hello")
        except HubError as exc:
            self._trouble(str(exc))
            return
        if status == 200:
            self._answer_back()
            self.hello = data
            self._key_bad = None
            self.outbox.put_state(hello=json.dumps(data), hello_key=_key_tag(self.settings["key"]))
            if self._view is not None and self._view.server_id != data.get("server_id"):
                self._view = GlobalView(self._view.table, data.get("server_id"), self._lookups)
        elif status in (401, 403):
            self._answer_back()
            self._key_bad = data.get("error") or ("The hub refused this key (%d)." % status)
            self._key_bad_at = now
            self.hello = None
            self.log("the hub refused the key: %s" % self._key_bad)
        else:
            self._trouble("%d %s" % (status, data.get("error", "")))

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
        sid = self.hello.get("server_id")
        if self.outbox.get("mark:%s" % sid) is not None:
            return
        db = self._db()
        if db is None:
            return
        seeded = self.hello.get("seeded_through")
        if seeded is not None:
            mark = int(seeded)
            sess = int(self.hello.get("seeded_sessions") or 0)
            kill = int(self.hello.get("seeded_kills") or 0)
        else:
            mark = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM rounds").fetchone()[0])
            sess = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM sessions").fetchone()[0])
            kill = int(db.execute("SELECT COALESCE(MAX(id), 0) FROM kills").fetchone()[0])
        self.outbox.put_state(**{"mark:%s" % sid: mark, "sent:%s" % sid: mark, "sess:%s" % sid: sess,
                                 "kill:%s" % sid: kill, "open:%s" % sid: "[]"})
        self.log("sending to the hub from round %d on (server %s)" % (mark + 1, sid))

    def _db(self):
        if self._matches is None:
            if not os.path.exists(self.matches_path):
                return None
            try:
                self._matches = sqlite3.connect("file:%s?mode=ro" % self.matches_path.replace("\\", "/"), uri=True,
                                                timeout=10, check_same_thread=False)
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
                if len(self._ips) < 500:
                    self._ips.append(item)
            elif kind == "partial" and mark is not None and item["local_id"] > mark:
                self.outbox.enqueue("round:%d" % item["local_id"], item, final=False)

    def _scan(self) -> None:
        """Rounds that have ended since the last look, new and finished sessions, stray kills."""
        db = self._db()
        sid = (self.hello or {}).get("server_id")
        if db is None or sid is None:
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

    def _send_ips(self, client: HubClient) -> None:
        keep = []
        for entry in self._ips:
            name, ip, local_hash, tries = entry
            try:
                status, _h, data = client.json("POST", "/api/v1/ip", {"name": name, "ip": ip, "local_hash": local_hash},
                                               timeout=LOOKUP_TIMEOUT if tries == 0 else None)
            except HubError:
                status, data = 0, {}
            if status == 200:
                got = data.get("entry") or {}
                if got.get("key"):
                    self._lookups[str(name).lower()] = got
                    self._refresh_view()
            elif tries + 1 < IP_TRIES and status not in (400, 401, 403):
                keep.append([name, ip, local_hash, tries + 1])
        self._ips = keep

    def lookup(self, name: str) -> None:
        """A joining player not in the table: one quick lookup (LOOKUP_TIMEOUT) on a short thread,
        so the join placement has his number if the hub answers in time.  Never waits."""
        view = self._view
        if view is None or view.has(name) or not self.usable():
            return

        def go():
            try:
                client = HubClient(self.settings["hub"], self.settings["key"], timeout=LOOKUP_TIMEOUT)
                status, _h, data = client.json("GET", "/api/v1/player?name=%s" % urllib.parse.quote(str(name)))
                client.close()
            except HubError:
                return
            if status == 200 and data.get("key"):
                self._lookups[str(name).lower()] = data
                self._refresh_view()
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
            self._trouble(str(exc))
            self._delay(batch)
            return
        if status == 200:
            self._answer_back()
            self._fails = 0
            self.outbox.done([(r[0], r[2]) for r in batch])
            try:
                self._remote_version = int(json.loads(raw.decode("utf-8")).get("version") or 0)
            except (ValueError, UnicodeDecodeError):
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
                    self._trouble(str(exc))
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
            self._key_bad = "The hub refused this key."
            self._key_bad_at = now
            self.hello = None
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
            self._trouble("%d" % status)
        self._delay(batch, retry)

    def _delay(self, batch, wait: Optional[float] = None) -> None:
        self._fails += 1
        wait = backoff(self._fails - 1) if wait is None else wait
        self._next_send = self.clock() + wait
        self.outbox.retry_later([r[0] for r in batch], wait)

    def _pull(self, client: HubClient, now: float) -> None:
        self._next_pull = now + PULL_EVERY
        etag = self.outbox.get("etag") if self._view is not None else None
        try:
            status, headers, raw = client.request("GET", "/api/v1/table", headers={"If-None-Match": etag} if etag else {})
        except HubError as exc:
            self._trouble(str(exc))
            return
        if status == 304:
            self._answer_back()
            self._remote_version = self._view.version if self._view else 0
            return
        if status == 200:
            self._answer_back()
            try:
                table = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return
            self.outbox.put_cache("table", raw)
            self.outbox.put_state(etag=headers.get("etag") or "")
            self._lookups = {k: v for k, v in self._lookups.items() if not GlobalView(table).has(k)}
            self._view = GlobalView(table, (self.hello or {}).get("server_id"), self._lookups)
            self._remote_version = self._view.version
        elif status == 403:
            self._answer_back()
            if self.hello is not None:
                self.hello = dict(self.hello, on=False)
        else:
            self._trouble("%d" % status)

    def _refresh_view(self) -> None:
        view = self._view
        if view is not None:
            self._view = GlobalView(view.table, view.server_id, dict(self._lookups))

    def _load_cache(self) -> None:
        """A restart with the hub down still has the last numbers (and the last hello for this key)."""
        try:
            hello = self.outbox.get("hello")
            if hello and self.outbox.get("hello_key") == _key_tag(self.settings["key"]):
                self.hello = json.loads(hello)
            raw = self.outbox.cached("table")
            if raw:
                self._view = GlobalView(json.loads(raw.decode("utf-8")), (self.hello or {}).get("server_id"))
        except (ValueError, UnicodeDecodeError, sqlite3.Error):
            self._view = None

    # ---- saying what is going on ---------------------------------------------------------------
    def _trouble(self, why: str) -> None:
        self.last_error = why
        if self.answering is not False:
            self.log("the hub is not answering (%s); the queue waits and is sent when it answers again" % why)
        self.answering = False

    def _answer_back(self) -> None:
        if self.answering is False:
            self.log("the hub is answering again")
            self._fails = 0
            self._next_send = 0.0
            self.outbox.retry_now()                       # the queue goes now, not after its last wait
            self._wake.set()
        self.answering = True

    def _describe(self) -> None:
        h = self.hello or {}
        parts = []
        name = h.get("name") or "?"
        if self.answering is False:
            parts.append("The hub is not answering (%s): using the last numbers it sent; the queue waits." % (
                self.last_error or "no answer"))
        else:
            parts.append("Hub: answering. This server: %s." % name)
        if not h.get("on", True):
            parts.append("The hub owner has switched this server off: its rounds count for nothing and this server "
                         "uses its own numbers.")
        if h.get("held"):
            parts.append("The hub is holding this server's new rounds (the key was used from two places?).")
        view = self._view
        if view is not None:
            if self.settings["use_mmr"]:
                parts.append("Global MMR: %d players rated." % view.ratings.known())
            if self.settings["use_stats"]:
                parts.append("Global stats: %d players, %d ranks." % (view.count(), len(view.ranks)))
        else:
            parts.append("Waiting for the hub's numbers.")
        waiting = self.outbox.length()
        parts.append("%d upload%s waiting." % (waiting, "" if waiting == 1 else "s"))
        self.status = " ".join(parts)

    def describe_now(self) -> str:
        """The status line for the box (also when the thread has not run a turn yet)."""
        if not self.settings["key"]:
            return NO_KEY
        if self._key_bad:
            return "The hub refused this key: %s The boxes do nothing until it is sorted." % self._key_bad
        if self.tac is False:
            return NOT_TAC
        return self.status


def _key_tag(key: str) -> str:
    import hashlib
    return hashlib.sha256(("tag:" + (key or "")).encode("utf-8")).hexdigest()[:16]


__all__ = ["GlobalLink", "GlobalView", "Outbox", "HubClient", "HubError", "round_item", "partial_item", "backoff",
           "load_settings", "save_settings", "mod_of", "is_tac", "ip_text", "SETTINGS_FILE", "DATABASE_FILE",
           "HUB_URL"]
