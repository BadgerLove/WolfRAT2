"""WolfRAT's own ban list - the rules, no Qt.

Why this exists (2026-09-22): Joint Ops' built-in ban writes the player's
NovaWorld account ID (PCID) to ``banlist.txt``.  On a LAN server (TAC, ours)
nobody has one, so that ban bans nobody there, and the admin port cannot even
show the list.  (On a real NovaWorld server it works; WolfRAT adds it to a
new ban when it is safe: game_ban.py, Dale 2026-12-16.)  Every other admin tool for these
games (Babstats, HawkSync, Anaconda's) does the same thing instead: keep its
own list of NAMES and IPs and punt a match the moment they appear.  This
module is that list.

Entries match a player by name (case-insensitive, optional trailing ``*``)
or by IP (exact, ``198.51.*`` wildcards the Babstats way, ``198.51.0.0/16``,
or ``198.51.100.1-198.51.100.99``).  A whitelist entry beats everything.
"""

from __future__ import annotations

import ipaddress
import re
import time
from dataclasses import dataclass, field, asdict
from typing import Iterable, Optional

KIND_NAME = "name"
KIND_IP = "ip"
PUNT_COOLDOWN_SECONDS = 30       # never hammer the same player with punts
RULE_PREFIX = "WolfRAT ban "     # firewall rule DisplayName prefix

_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
_WILD = re.compile(r"^\d{1,3}(\.\d{1,3}){0,2}\.\*$")
_CIDR = re.compile(r"^\d{1,3}(\.\d{1,3}){3}/\d{1,2}$")
_RANGE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}\s*-\s*\d{1,3}(\.\d{1,3}){3}$")


@dataclass
class BanEntry:
    kind: str                      # KIND_NAME | KIND_IP
    value: str                     # the name, or the IP / wildcard / CIDR / range
    reason: str = ""
    added_by: str = ""
    added_at: float = 0.0
    expires_at: Optional[float] = None
    hits: int = 0                  # times this entry removed somebody
    last_hit_at: Optional[float] = None
    last_hit_name: str = ""
    last_hit_ip: str = ""
    linked: str = ""               # the IP this name was banned with, or the name this IP belonged to
    # A name taken from a real player (the online table, !ban, history): matched exactly, a
    # '*' in it is a letter, never a wildcard (12-bans 3.11: banning 'Tr*' removed Troy).
    exact: bool = False

    def key(self) -> tuple[str, str]:
        return self.kind, self.value.lower()

    def is_live(self, now: float) -> bool:
        return self.expires_at is None or now < self.expires_at

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> "BanEntry":
        fields = {k: data.get(k) for k in cls.__dataclass_fields__ if k in data}
        entry = cls(kind=str(fields.pop("kind", KIND_NAME)), value=str(fields.pop("value", "")))
        for name, value in fields.items():
            setattr(entry, name, value)
        entry.kind = KIND_IP if entry.kind == KIND_IP else KIND_NAME
        entry.reason = str(entry.reason or "")
        entry.added_by = str(entry.added_by or "")
        entry.linked = str(entry.linked or "")
        entry.exact = entry.exact is True
        try:
            entry.added_at = float(entry.added_at or 0.0)
        except (TypeError, ValueError, OverflowError):
            entry.added_at = 0.0
        if not sane_time(entry.added_at):
            entry.added_at = 0.0                   # 12-bans 3.5: 1e18 stopped WolfRAT starting
        try:
            entry.expires_at = None if entry.expires_at in (None, "") else float(entry.expires_at)
        except (TypeError, ValueError, OverflowError):
            entry.expires_at = None
        if entry.expires_at is not None and not sane_time(entry.expires_at):
            # Infinity, NaN or past what the PC can show as a date (99999999d): a ban for
            # good, as it was meant (12-bans 3.5).
            entry.expires_at = None
        try:
            entry.hits = int(entry.hits or 0)
        except (TypeError, ValueError, OverflowError):
            entry.hits = 0
        for stamp in ("last_hit_at",):
            value = getattr(entry, stamp)
            try:
                value = None if value in (None, "") else float(value)
            except (TypeError, ValueError, OverflowError):
                value = None
            setattr(entry, stamp, value if value is None or sane_time(value) else None)
        return entry


LATEST_TIME = 32503680000.0      # 3000-01-01: past this Windows can't turn a time into a date
MAX_EXPIRY_SECONDS = 10 * 365 * 86400


def sane_time(value) -> bool:
    """A time WolfRAT can store and show: a real number from 1970 up to the year 3000."""
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return value == value and 0.0 <= value < LATEST_TIME


# ---- matching ---------------------------------------------------------------

def looks_like_ip_pattern(text: str) -> bool:
    text = text.strip()
    return bool(_IPV4.match(text) or _WILD.match(text) or _CIDR.match(text) or _RANGE.match(text))


def ip_pattern_problem(pattern: str) -> Optional[str]:
    """Plain-words reason a pattern is unusable, or None when it is fine."""
    p = pattern.strip()
    # '081.*' or '81.02.*' never match anybody (the wildcard compares text): refuse
    # them instead of letting the owner think a range is banned (12-bans 3.17).
    if any(len(part) > 1 and part.startswith("0") for part in re.split(r"[.\-/\s]+", p) if part.isdigit()):
        return "a number in the address starts with 0 (write 81.2.* not 81.02.*)"
    try:
        if _IPV4.match(p):
            ipaddress.IPv4Address(p)
        elif _WILD.match(p):
            for part in p.split(".")[:-1]:
                if int(part) > 255:
                    return "a number in the address is over 255"
        elif _CIDR.match(p):
            ipaddress.IPv4Network(p, strict=False)
        elif _RANGE.match(p):
            lo, hi = (ipaddress.IPv4Address(x.strip()) for x in p.split("-"))
            if lo > hi:
                return "the range runs backwards"
        else:
            return "not an IP address, wildcard, CIDR or range"
    except ValueError:
        return "not a valid IP address"
    return None


def ip_matches(pattern: str, ip: str) -> bool:
    p = pattern.strip()
    if not ip or not p:
        return False
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    try:
        if _IPV4.match(p):
            return addr == ipaddress.IPv4Address(p)
        if _WILD.match(p):
            prefix = p[:-1]                      # "198.51." keeps the dot
            return (ip + ".").startswith(prefix)
        if _CIDR.match(p):
            return addr in ipaddress.IPv4Network(p, strict=False)
        if _RANGE.match(p):
            lo, hi = (ipaddress.IPv4Address(x.strip()) for x in p.split("-"))
            return lo <= addr <= hi
    except ValueError:
        return False
    return False


def ip_pattern_size(pattern: str) -> int:
    """How many addresses a pattern covers (1 for a plain address, 0 when unusable)."""
    p = pattern.strip()
    try:
        if _IPV4.match(p):
            return 1
        if _WILD.match(p):
            return 256 ** (4 - (len(p.split(".")) - 1))
        if _CIDR.match(p):
            return ipaddress.IPv4Network(p, strict=False).num_addresses
        if _RANGE.match(p):
            lo, hi = (ipaddress.IPv4Address(x.strip()) for x in p.split("-"))
            return max(0, int(hi) - int(lo) + 1)
    except ValueError:
        return 0
    return 0


WIDE_RANGE = 65536               # wider than a /16 asks first (12-bans 3.17)


_OLD_MARK = "�"     # what WolfRAT up to 2.10.44 saved for a letter outside plain English


def _same_letters(saved: str, name: str) -> bool:
    """``saved == name``, except that a mark saved by an older WolfRAT stands
    for any one letter outside plain English: that WolfRAT read every such
    byte as the mark, this one reads the letter itself (review-1215 verify
    N-S3: an accented name ban no longer matched).  Only ever bans more."""
    if _OLD_MARK not in saved:
        return saved == name
    return len(saved) == len(name) and all(
        a == b or (a == _OLD_MARK and b >= "\x80") for a, b in zip(saved, name))


def name_matches(pattern: str, name: str, exact: bool = False) -> bool:
    p, n = pattern.strip().lower(), (name or "").strip().lower()
    if not p or not n:
        return False
    if p.endswith("*") and not exact:
        return _same_letters(p[:-1], n[:len(p) - 1]) if p[:-1] else False
    return _same_letters(p, n)


def entry_matches(entry: BanEntry, name: str, ip: str) -> bool:
    if entry.kind == KIND_IP:
        return ip_matches(entry.value, ip)
    return name_matches(entry.value, name, getattr(entry, "exact", False))


def find_match(entries: Iterable[BanEntry], name: str, ip: str, now: float) -> Optional[BanEntry]:
    for entry in entries:
        if entry.is_live(now) and entry_matches(entry, name, ip):
            return entry
    return None


# ---- the list -----------------------------------------------------------------

@dataclass
class BanList:
    entries: list = field(default_factory=list)
    whitelist: list = field(default_factory=list)
    skipped: int = field(default=0, compare=False, repr=False)   # unreadable entries left out at load

    def add(self, entry: BanEntry, *, whitelist: bool = False) -> bool:
        """Add or replace (same kind + value).  Returns True when it was new."""
        target = self.whitelist if whitelist else self.entries
        for index, existing in enumerate(target):
            if existing.key() == entry.key():
                entry.hits, entry.last_hit_at = existing.hits, existing.last_hit_at
                entry.last_hit_name, entry.last_hit_ip = existing.last_hit_name, existing.last_hit_ip
                target[index] = entry
                return False
        target.append(entry)
        return True

    def remove(self, kind: str, value: str, *, whitelist: bool = False) -> bool:
        target = self.whitelist if whitelist else self.entries
        before = len(target)
        target[:] = [e for e in target if e.key() != (kind, value.lower())]
        return len(target) != before

    def remove_with_linked(self, value: str) -> list:
        """Unban a name or an address.  Returns the entries taken off.

        A ban by name + IP is two entries, and the address entry says which
        name it was banned with.  Taking only the name off would leave that
        player locked out, so the address entries banned with the name go
        too.  An address banned with another name, or typed in by hand, stays.
        """
        wanted = value.strip().lower()
        if not wanted:
            return []
        gone = [e for e in self.entries
                if e.value.lower() == wanted
                or (e.kind == KIND_IP and e.linked.strip().lower() == wanted)]
        self.entries[:] = [e for e in self.entries if not any(e is g for g in gone)]
        return gone

    PURGE_GRACE_SECONDS = 86400

    def purge_expired(self, now: float, grace: float = PURGE_GRACE_SECONDS) -> int:
        """Take off bans that ended more than ``grace`` ago (an ended ban already
        lets the player in; the day's grace stops a PC clock that jumps forward for
        a moment deleting every timed ban for good, 12-bans 3.14)."""
        before = len(self.entries)
        self.entries[:] = [e for e in self.entries if e.expires_at is None or now < e.expires_at + grace]
        return before - len(self.entries)

    def check(self, name: str, ip: str, now: float) -> Optional[BanEntry]:
        """The ban entry this player trips, or None (whitelist wins).

        A whitelisted ADDRESS beats everything.  A whitelisted NAME beats name bans,
        ranges and connection-check rules, but never a ban on that exact address:
        anyone can join under a regular's name (12-bans 3.2)."""
        white = find_match(self.whitelist, name, ip, now)
        if white is not None:
            if white.kind == KIND_IP:
                return None
            for entry in self.entries:
                if (entry.kind == KIND_IP and entry.is_live(now) and _IPV4.match(entry.value.strip())
                        and ip_matches(entry.value, ip)):
                    return entry
            return None
        return find_match(self.entries, name, ip, now)

    def covering_whitelist(self, entry: BanEntry, now: float) -> Optional[BanEntry]:
        """The whitelist entry that would stop this ban doing anything (12-bans 3.22)."""
        if entry.kind == KIND_NAME:
            if entry.value.strip().endswith("*") and not entry.exact:
                return None                    # a wildcard: can't say for every name
            return find_match(self.whitelist, entry.value, "", now)
        if _IPV4.match(entry.value.strip()):
            return next((w for w in self.whitelist if w.kind == KIND_IP and w.is_live(now)
                         and ip_matches(w.value, entry.value.strip())), None)
        return None

    def to_json(self) -> dict:
        return {"entries": [e.to_json() for e in self.entries],
                "whitelist": [e.to_json() for e in self.whitelist]}

    @classmethod
    def from_json(cls, data) -> "BanList":
        result = cls()
        if not isinstance(data, dict):
            return result
        for key in ("entries", "whitelist"):
            items = data.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict) and item.get("value"):
                    try:        # one bad entry is skipped, never the whole list (review-1215 12-bans 3.1)
                        getattr(result, key).append(BanEntry.from_json(item))
                    except Exception:
                        result.skipped += 1
        return result


# ---- punt on sight ----------------------------------------------------------------

@dataclass(frozen=True)
class Removal:
    player_id: str
    name: str
    ip: str
    entry: BanEntry
    player: dict = field(default_factory=dict)   # the FULL admin-port record - punting needs all of it

    def why(self) -> str:
        what = f"IP {self.entry.value}" if self.entry.kind == KIND_IP else f"name {self.entry.value}"
        return f"{self.name} ({self.ip or 'IP unknown'}) matches banned {what}" + (
            f" - {self.entry.reason}" if self.entry.reason else "")


class Enforcer:
    """Decides who to punt this tick.  Remembers who it punted recently so a
    player who takes a few seconds to leave is not punted five times - but
    only while they are STILL there.  The moment they drop off the list the
    memory is cleared, so a rejoin is punted on the very next poll.

    Live 2026-09-22: a 30 s cooldown keyed on the name alone let Dale rejoin
    after a punt and sit on the server for up to 30 s, chatting."""

    def __init__(self, cooldown: float = PUNT_COOLDOWN_SECONDS):
        self._cooldown = cooldown
        self._recent: dict[str, float] = {}
        self.unsure: list = []           # names two players share this poll (addresses not acted on)
        self.held: list = []             # (name, address, entry): an address ban not acted on (unsure)

    def note_punted(self, name: str, ip: str, now: float) -> None:
        """A punt was just sent by hand (button / !ban) - do not double up this tick."""
        self._recent[f"{name.lower()}|{ip}"] = now

    def decide(self, bans: BanList, players: Iterable[dict], ips: dict, now: float,
               ips_by_id: Optional[dict] = None) -> list:
        """players = admin-port dicts (id, name); ips = name -> ip from the process.

        Two players with one name: the address is read by name, so whose address it is
        can't be told by name.  ``ips_by_id`` (player id -> address, only for ids whose
        memory slot was proved to be that player, see bans_tab._ips_by_id) settles it;
        without it a match by address is never acted on (12-bans 3.10 punted the other
        one); a match by name still removes both.  ``unsure`` lists the names left
        unsettled, ``held`` the (name, address, entry) of a ban not acted on for that
        reason, so the owner can be told (verify round 2: a banned player taking the
        name of someone online)."""
        ips_by_id = ips_by_id or {}
        self.held = []
        removals = []
        present = set()
        players = list(players)
        counts: dict = {}
        for player in players:
            key = str(player.get("name", "")).lower()
            counts[key] = counts.get(key, 0) + 1
        self.unsure = sorted({str(p.get("name", "")) for p in players
                              if counts.get(str(p.get("name", "")).lower(), 0) > 1
                              and str(p.get("id", "")) not in ips_by_id})
        for player in players:
            name = str(player.get("name", ""))
            if counts.get(name.lower(), 0) > 1:
                present.add(f"{name.lower()}||{player.get('id', '')}")
            else:
                present.add(f"{name.lower()}|{ips.get(name, '') or ''}")
        # forget anyone who has left (the punt worked) or whose cooldown ran out
        self._recent = {k: t for k, t in self._recent.items()
                        if k in present and now - t < self._cooldown}
        for player in players:
            name = str(player.get("name", ""))
            ip = str(ips.get(name, "") or "")
            if counts.get(name.lower(), 0) > 1:
                ip = str(ips_by_id.get(str(player.get("id", "")), "") or "")   # "" = not known which
            entry = bans.check(name, ip, now)
            if entry is None:
                continue
            mark = (f"{name.lower()}||{player.get('id', '')}" if counts.get(name.lower(), 0) > 1
                    else f"{name.lower()}|{ip}")
            if mark in self._recent:
                continue
            self._recent[mark] = now
            entry.hits += 1
            entry.last_hit_at, entry.last_hit_name, entry.last_hit_ip = now, name, ip
            removals.append(Removal(str(player.get("id", "")), name, ip, entry, dict(player)))
        return removals


# ---- import / export ----------------------------------------------------------------

@dataclass(frozen=True)
class ParsedLine:
    raw: str
    entry: Optional[BanEntry]
    problem: str = ""          # why it was skipped, in plain words


_DURATION = re.compile(r"^(\d+)\s*([mhdw])$", re.I)
_UNITS = {"m": 60, "h": 3600, "d": 86400, "w": 7 * 86400}


def parse_expiry(text: str, now: float) -> Optional[float]:
    """'never'/'' -> None; '7d' / '12h' / '30m' / '2w' -> absolute time;
    'YYYY-MM-DD' -> midnight that day (local); 'YYYY-MM-DD HH:MM' -> that minute.
    At most ten years ahead; a date in the past is refused (12-bans 3.5: 99999999d
    was accepted and stopped WolfRAT starting)."""
    t = (text or "").strip().lower()
    if not t or t in ("never", "permanent", "perm", "-", "none"):
        return None
    bad = ValueError(f"'{text}' is not an expiry - use 7d, 12h, 30m or a date like 2026-12-31")
    m = _DURATION.match(t)
    if m:
        if len(m.group(1)) > 7:
            raise ValueError(f"'{text}' is too long - a ban can be at most 10 years, or 'never'")
        seconds = int(m.group(1)) * _UNITS[m.group(2).lower()]
        if seconds > MAX_EXPIRY_SECONDS:
            raise ValueError(f"'{text}' is too long - a ban can be at most 10 years, or 'never'")
        return now + seconds
    when = None
    for shape, size in (("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            when = time.mktime(time.strptime(t[:size], shape))
            break
        except (ValueError, OverflowError, OSError):
            continue
    if when is None:
        raise bad
    if not sane_time(when) or when - now > MAX_EXPIRY_SECONDS:
        raise ValueError(f"'{text}' is too far ahead - a ban can be at most 10 years, or 'never'")
    return when


def format_expiry(expires_at: Optional[float]) -> str:
    if expires_at is None:
        return "never"
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(expires_at))
    except (ValueError, OverflowError, OSError):
        return "never"                 # a time the PC can't show is kept as a ban for good


def _split_fields(line: str) -> list[str]:
    for sep in ("|", "\t", ","):
        if sep in line:
            return [part.strip() for part in line.split(sep)]
    if "=" in line:                       # Babstats-style ini: value=reason
        left, right = line.split("=", 1)
        return [left.strip(), right.strip()]
    return [line.strip()]


def _entry_from(raw: str, value: str, reason: str, expiry_text: str, kind_text: str, *,
                now: float, added_by: str, wide_ok: bool) -> ParsedLine:
    """One value (already cut out of its line) into an entry, or the reason it can't be."""
    if not value:
        return ParsedLine(raw, None, "no name or address on this line")
    kind_text = (kind_text or "").strip().lower()
    if kind_text not in (KIND_NAME, KIND_IP) and looks_like_ip_pattern(value):
        kind_text = KIND_IP
    if kind_text == KIND_IP:
        problem = ip_pattern_problem(value)
        if problem:
            return ParsedLine(raw, None, problem)
        if not wide_ok and ip_pattern_size(value) > WIDE_RANGE:
            return ParsedLine(raw, None, f"{value} covers {ip_pattern_size(value):,} addresses - add a range "
                                         "that wide by hand on the Ban list page if you mean it")
        kind = KIND_IP
    else:
        if len(value) > 32:
            return ParsedLine(raw, None, "a name longer than 32 characters cannot be a JO name")
        kind = KIND_NAME
    try:
        expires = parse_expiry(expiry_text, now)
    except ValueError as exc:
        return ParsedLine(raw, None, str(exc))
    return ParsedLine(raw, BanEntry(kind, value, reason, added_by, now, expires))


def parse_single(value: str, reason: str = "", expiry: str = "", *, now: float, added_by: str = "admin",
                 wide_ok: bool = False) -> ParsedLine:
    """What the owner typed in the Add box: ONE value, whatever it starts with.  A clan
    tag like '[FMJ]Troll', '#1Sniper', '//Slash', a name starting with 'Ban ' or holding
    '|' is a name, never a comment, a section or a banlist line (12-bans 3.12)."""
    value = (value or "").strip()
    return _entry_from(value, value, (reason or "").strip(), expiry, "", now=now, added_by=added_by,
                       wide_ok=wide_ok)


def _quoted_value(line: str):
    """'"a | b" | reason | ...' -> ('a | b', ['reason', ...]); None when not quoted."""
    if not line.startswith('"'):
        return None
    end = 1
    out = []
    while end < len(line):
        ch = line[end]
        if ch == '"':
            if line[end + 1:end + 2] == '"':      # "" is a quote inside the value
                out.append('"'); end += 2; continue
            break
        out.append(ch); end += 1
    rest = line[end + 1:].strip()
    if rest.startswith("|"):
        rest = rest[1:]
    fields = [part.strip() for part in rest.split("|")] if rest.strip() else []
    return "".join(out), fields


def parse_import(text: str, *, now: float, added_by: str = "import") -> list[ParsedLine]:
    """One entry per line: ``value``, ``value | reason``, ``value | reason | expiry``
    (``| name`` or ``| ip`` after the expiry says which the value is).
    Value = a name, an IP, ``198.51.*``, ``198.51.0.0/16`` or ``a.b.c.d-e.f.g.h``; a
    value in double quotes is taken as it stands (WolfRAT's own export quotes any value
    that would be read otherwise).  Blank lines, ``#``/``//``/``;`` comments and
    ``[sections]`` are listed as skipped."""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        quoted = _quoted_value(line)
        if quoted is not None:
            value, fields = quoted
            out.append(_entry_from(raw, value, fields[0] if fields else "",
                                   fields[1] if len(fields) > 1 else "",
                                   fields[2] if len(fields) > 2 else "",
                                   now=now, added_by=added_by, wide_ok=True))
            continue
        if line.startswith(("#", "//", ";", "[")):
            if not line.startswith("# WolfRAT ban list"):
                out.append(ParsedLine(raw, None, "a comment or [section] line"))
            continue
        if line.upper().startswith("BAN "):          # JO's own banlist.txt: BAN "pcid" "name"
            quoted_names = re.findall(r'"([^"]*)"', line)
            if len(quoted_names) >= 2 and quoted_names[1].strip():
                line = quoted_names[1].strip()
                out.append(_entry_from(raw, line, "", "", KIND_NAME, now=now, added_by=added_by,
                                       wide_ok=True))
            else:
                out.append(ParsedLine(raw, None, "JO banlist line without a name"))
            continue
        fields = _split_fields(line)
        out.append(_entry_from(raw, fields[0].strip().strip('"'),
                               fields[1].strip() if len(fields) > 1 else "",
                               fields[2].strip() if len(fields) > 2 else "",
                               fields[3].strip() if len(fields) > 3 else "",
                               now=now, added_by=added_by, wide_ok=True))
    return out


def _needs_quotes(entry: BanEntry) -> bool:
    v = entry.value
    return (any(ch in v for ch in '|\t,="') or v != v.strip()
            or v.startswith(("#", "//", ";", "[")) or v.upper().startswith("BAN ")
            or (entry.kind == KIND_NAME and looks_like_ip_pattern(v)))


def export_lines(entries: Iterable[BanEntry]) -> str:
    """The same shape parse_import reads, so a file round-trips: a value that would be
    read as something else is quoted, the expiry keeps its time of day, and the kind is
    written last (12-bans 3.12, 3.13)."""
    rows = ["# WolfRAT ban list - one per line: value | reason | expiry (never, 7d, 12h or a date "
            "and time) | name or ip"]
    for e in entries:
        if e.expires_at is None:
            expiry = "never"
        else:
            try:
                expiry = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.expires_at))
            except (ValueError, OverflowError, OSError):
                expiry = "never"
        value = ('"' + e.value.replace('"', '""') + '"') if _needs_quotes(e) else e.value
        rows.append(f"{value} | {e.reason.replace('|', '/')} | {expiry} | {e.kind}")
    return "\n".join(rows) + "\n"


# ---- firewall copy-paste ------------------------------------------------------------

def firewall_address(pattern: str) -> str:
    """What Windows' New-NetFirewallRule accepts for our pattern."""
    p = pattern.strip()
    if _WILD.match(p):
        parts = p.split(".")[:-1]
        lo = ".".join(parts + ["0"] * (4 - len(parts)))
        hi = ".".join(parts + ["255"] * (4 - len(parts)))
        return f"{lo}-{hi}"
    if _RANGE.match(p):
        return "-".join(x.strip() for x in p.split("-"))
    return p


def firewall_rule_name(pattern: str) -> str:
    return RULE_PREFIX + pattern.strip().replace('"', "")


def firewall_block_command(pattern: str) -> str:
    """One PowerShell line, run as administrator on the machine hosting the
    server.  Blocks every UDP packet from the address, which is all Joint Ops
    speaks, and nothing else."""
    return (f'New-NetFirewallRule -DisplayName "{firewall_rule_name(pattern)}" -Direction Inbound '
            f'-Action Block -Protocol UDP -RemoteAddress {firewall_address(pattern)} '
            f'-Profile Any -Enabled True | Out-Null; "Blocked {pattern.strip()}"')


def firewall_unblock_command(pattern: str) -> str:
    return (f'Remove-NetFirewallRule -DisplayName "{firewall_rule_name(pattern)}" '
            f'-ErrorAction SilentlyContinue; "Unblocked {pattern.strip()}"')
