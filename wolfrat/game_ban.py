"""The game's own ban (JO's ``PLAYER BAN``) alongside WolfRAT's list, only when it is safe.

Dale, 2026-12-16: "it should send JO's ban".  On a real NovaWorld server a
player carries an account ID (the PCID, "Public Customer ID") that NovaWorld
hands out locked; JO's ``PLAYER BAN <#>`` writes it to ``banlist.txt``, kicks
the player and refuses that ID at every join, whatever name they use.  On a LAN
server (TAC, ours) players have no PCID and the game answers
``ERROR - Player #n "name" doesn't have a PCID.`` and does nothing.

Engine sources (WolfRAT vault ``Jointops.exe.kong.c``):

* Admin ``PLAYER BAN`` (CAdminServer PLAYER handler @0x403EF0, L39113-39187):
  finds the first slot with ``[slot+4]`` set and ``[slot+20] == #``
  (L38998-39006); reads the PCID at ``[slot+28] + 592`` (L39158); empty ->
  "doesn't have a PCID." and no punt; otherwise ``LinkedList_AddEntry`` ->
  "OK - Banned Player #n "name"." + ``banlist.txt`` saved, then a punt (code
  33) and "OK - Player Banned.".  No ``[slot+28]`` -> "not connected to a
  network.".
* ``LinkedList_AddEntry`` @0x4DAE00 (L214292): returns 0 for a missing list or
  an empty key, so the game itself never bans an empty PCID.  No duplicate
  check.
* The join check (``Server_ValidatePlayerJoinRequest`` @0x512100,
  L262645-262661): every joiner whose PCID is on the list is refused (code
  29), compared case-insensitively (``LinkedList_FindByName`` @0x4DBBD0,
  L214862).  So ONE banned PCID shared by many players
  would lock all of them out: that is what the check below prevents.
* The ban list lives in memory, loaded from ``banlist.txt`` at level start only
  on NovaWorld (``BanList_InitFromMission`` @0x5098F0, L254943) and written
  whole at every ban (``BanList_SaveToFileWithHeader`` @0x4DB590: "Do not
  modify this file while the game is running!").  UNBAN needs the player
  connected (L256283-256330), which a banned player can't be: so a game ban
  cannot be taken back from WolfRAT, and cannot run out.

The check WolfRAT makes before it sends ``PLAYER BAN`` (``check``), all from the
server's memory on this PC (``jo_players``), read the moment of the ban:

1. the ban is permanent (the game's ban can't run out) and not covered by the
   whitelist, and the owner's tick box is on;
2. WolfRAT can read the server's memory on this PC (the right build);
3. exactly one active slot carries the player's number, with the same name;
4. its PCID is not empty (empty = LAN / TAC: no game ban at all);
5. the PCID looks like an ID: printable, no quote marks, not all one
   character, not only zeros / dashes, at most 128 characters;
6. no other player on the server now has the same PCID;
7. WolfRAT has never seen that PCID under another name (on NovaWorld the name
   comes from the same account, L262626-262643, so a second name means the ID
   is shared);
8. ``banlist.txt`` beside the server's exe has no line with that PCID and a
   different name.

Anything short of all eight: no ``PLAYER BAN``, WolfRAT's list + the plain
punt exactly as before.
"""

from __future__ import annotations

import os
import re
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

GAME_BANS_FILE = "wolfrat_game_bans.json"
MAX_PCID_LEN = 128
MAX_IDS = 5000                  # account IDs remembered
MAX_NAMES = 10                  # names remembered per account ID

# What the game answers (Kong.c L39113-39187).
BANNED = "banned"               # "OK - Banned Player #n ..." : on the list, kicked
KICKED_ONLY = "kicked"          # only "OK - Player Banned.": kicked, not stored (no list)
NO_PCID = "no_pcid"             # "... doesn't have a PCID."
OTHER = "other"                 # anything else, or no answer

_BAN_LINE = re.compile(r'^\s*BAN\s+"([^"]*)"(?:\s+"([^"]*)")?', re.IGNORECASE)


@dataclass(frozen=True)
class Check:
    ok: bool
    pcid: str = ""
    why: str = ""               # plain words: why the game's ban is not used
    no_pcid: bool = False       # the player simply has no account ID (LAN / TAC)


def _same(a: str, b: str) -> bool:
    return str(a or "").strip().casefold() == str(b or "").strip().casefold()


def id_problem(pcid: str) -> str:
    """'' when this looks like a real account ID, else why not (WolfRAT's own
    caution: the real format is only seen in the game's example,
    "A-MM-WXXIB2", Kong.c BanList_SaveToFileWithHeader)."""
    text = str(pcid or "")
    if not text.strip():
        return "it is empty"
    if len(text) > MAX_PCID_LEN:
        return "it is far too long to be an account ID"
    if any(not (0x21 <= ord(ch) <= 0x7E) for ch in text):
        return "it holds characters an account ID never has"
    if '"' in text:
        return "it holds a quote mark, which banlist.txt can't store"
    if len(set(text.casefold())) == 1:
        return "it is one character repeated (a default, not a real ID)"
    if not set(text) - set("0-_ ."):
        return "it is only zeros and dashes (a default, not a real ID)"
    return ""


def parse_banlist(text: str) -> list:
    """``[(pcid, name), ...]`` from the game's ``banlist.txt``
    (``BAN "<pcid>" "<name>"``; ``//`` lines are comments)."""
    out = []
    for line in str(text or "").splitlines():
        if line.lstrip().startswith("//"):
            continue
        match = _BAN_LINE.match(line)
        if match:
            out.append((match.group(1), match.group(2) or ""))
    return out


def read_banlist(exe_path: str) -> Optional[list]:
    """The ban lines of ``banlist.txt`` beside the server's exe, or None when
    there is none to read.  The game opens the bare name ``banlist.txt``, so
    it sits in the server's working folder; that this is the exe's folder is
    unverified (when it isn't, this check is skipped, the others stand)."""
    if not exe_path:
        return None
    path = os.path.join(os.path.dirname(str(exe_path)), "banlist.txt")
    try:
        with open(path, "rb") as handle:
            raw = handle.read(1_000_000)
    except OSError:
        return None
    return parse_banlist(raw.decode("latin-1", "replace"))


class Record:
    """Account IDs WolfRAT has seen, with the names that came with them, and
    the game bans it made.  Saved as ``wolfrat_game_bans.json``.  Thread-safe:
    a game ban's answer arrives on the admin link's thread."""

    def __init__(self, enabled: bool = True):
        self.enabled = bool(enabled)
        self._seen: dict = {}       # pcid.casefold() -> {"pcid", "names": [...], "last"}
        self._banned: dict = {}     # pcid.casefold() -> {"pcid", "name", "at"}
        self._lock = threading.Lock()
        self.dirty = False

    # ---- what was seen ------------------------------------------------------
    def observe(self, slots: Iterable, now: float) -> bool:
        """Note every slot's account ID with its name.  True when something new."""
        changed = False
        with self._lock:
            for slot in slots or ():
                pcid = str(getattr(slot, "pcid", "") or "")
                name = str(getattr(slot, "name", "") or "").strip()
                if not pcid or not name or id_problem(pcid):
                    continue
                rec = self._seen.get(pcid.casefold())
                if rec is None:
                    rec = self._seen[pcid.casefold()] = {"pcid": pcid, "names": [], "last": now}
                    changed = True
                if not any(_same(n, name) for n in rec["names"]):
                    rec["names"] = (rec["names"] + [name])[-MAX_NAMES:]
                    changed = True
                rec["last"] = now
            if len(self._seen) > MAX_IDS:
                for key in sorted(self._seen, key=lambda k: self._seen[k].get("last", 0))[:len(self._seen) - MAX_IDS]:
                    del self._seen[key]
                changed = True
            if changed:
                self.dirty = True
        return changed

    def other_names(self, pcid: str, name: str) -> list:
        with self._lock:
            rec = self._seen.get(str(pcid).casefold())
            return [n for n in (rec or {}).get("names", ()) if not _same(n, name)]

    # ---- game bans made -----------------------------------------------------
    def note_banned(self, pcid: str, name: str, now: float) -> None:
        with self._lock:
            self._banned[str(pcid).casefold()] = {"pcid": pcid, "name": name, "at": now}
            self.dirty = True

    def banned_names(self) -> list:
        with self._lock:
            return [b["name"] for b in self._banned.values()]

    def game_banned(self, name: str) -> bool:
        with self._lock:
            return any(_same(b["name"], name) for b in self._banned.values())

    # ---- file -----------------------------------------------------------------
    def to_json(self) -> dict:
        with self._lock:
            return {"enabled": self.enabled,
                    "seen": [dict(v, names=list(v["names"])) for v in self._seen.values()],
                    "game_bans": [dict(v) for v in self._banned.values()]}

    @classmethod
    def from_json(cls, data) -> "Record":
        data = data if isinstance(data, dict) else {}
        rec = cls(enabled=data.get("enabled", True) is not False)
        for item in data.get("seen") or ():
            try:
                pcid = str(item["pcid"])
                names = [str(n) for n in item.get("names") or () if str(n).strip()][-MAX_NAMES:]
                last = float(item.get("last") or 0)
            except (KeyError, TypeError, ValueError):
                continue
            if pcid and not id_problem(pcid):
                rec._seen[pcid.casefold()] = {"pcid": pcid, "names": names, "last": last}
        for item in data.get("game_bans") or ():
            try:
                pcid, name, at = str(item["pcid"]), str(item.get("name") or ""), float(item.get("at") or 0)
            except (KeyError, TypeError, ValueError):
                continue
            if pcid:
                rec._banned[pcid.casefold()] = {"pcid": pcid, "name": name, "at": at}
        return rec


def check(player_id, name: str, slots: Optional[Iterable], *, readable: bool, record: Record,
          banlist: Optional[list], permanent: bool, whitelisted: bool) -> Check:
    """May WolfRAT send ``PLAYER BAN <player_id>``?  See the module text for the rules."""
    if not record.enabled:
        return Check(False, why="the game's own ban is switched off on the Bans tab")
    if not permanent:
        return Check(False, why="a timed ban: the game's own ban can never run out, so only "
                                "WolfRAT's list is used")
    if whitelisted:
        return Check(False, why="the whitelist covers this player")
    if not readable:
        return Check(False, why="WolfRAT can't read the server on this PC, so it can't check "
                                "the player's account ID is his alone")
    try:
        number = int(str(player_id).strip())
    except (TypeError, ValueError):
        return Check(False, why="the player's number is not known")
    slots = list(slots or ())
    mine = [s for s in slots if getattr(s, "server_id", None) == number]
    if len(mine) != 1:
        return Check(False, why=("the player was not found in the server's memory" if not mine else
                                 "more than one slot carries the player's number"))
    me = mine[0]
    if not _same(me.name, name):
        return Check(False, why="the server's memory shows another name under that number")
    pcid = str(getattr(me, "pcid", "") or "")
    if not pcid:
        return Check(False, no_pcid=True,
                     why="no account ID on this server (a LAN / TAC server), so only WolfRAT's list is used")
    problem = id_problem(pcid)
    if problem:
        return Check(False, why=f"the player's account ID can't be trusted: {problem}")
    for other in slots:
        if other is me:
            continue
        if _same(getattr(other, "pcid", ""), pcid):
            return Check(False, why=f"{other.name or 'another player'} on the server has the same "
                                    f"account ID, so banning it could lock out more than one player")
    others = record.other_names(pcid, name)
    if others:
        return Check(False, why=f"the same account ID was seen before as {', '.join(others[:3])}, so it "
                                f"may be shared")
    for listed_pcid, listed_name in banlist or ():
        if _same(listed_pcid, pcid) and listed_name and not _same(listed_name, name):
            return Check(False, why=f"banlist.txt already has that account ID as {listed_name}, so it "
                                    f"may be shared")
    return Check(True, pcid=pcid)


def classify(result, error) -> tuple:
    """(BANNED / KICKED_ONLY / NO_PCID / OTHER, the server's words) for a ``PLAYER BAN`` answer."""
    if error is not None:
        return OTHER, str(error) or type(error).__name__
    replies = [str(r).strip() for r in (getattr(result, "replies", None) or ())]
    text = " / ".join(replies) or "no answer"
    if any(r.upper().startswith("OK - BANNED PLAYER") for r in replies):
        return BANNED, text
    if replies and replies[-1].upper() == "OK - PLAYER BANNED.":
        return KICKED_ONLY, text
    if any("DOESN'T HAVE A PCID" in r.upper() for r in replies):
        return NO_PCID, text
    return OTHER, text


def _settle(target: Future, *, result=None, error=None) -> None:
    if target.done():
        return
    if error is not None:
        target.set_exception(error)
    else:
        target.set_result(result)


def kick(server, player, message: str, verdict: Check, *, note: Callable[[str], None],
         banned: Callable[[str, str], None], exe_path: str = "") -> Future:
    """The kick after a ban.  ``verdict.ok``: ``PLAYER BAN`` first; when the
    game banned (it kicks too) that is the kick; any other answer, an error or
    no answer: the plain ``PLAYER PUNT``, as before.  Otherwise just the punt.

    ``note(text)`` and ``banned(pcid, name)`` may be called from the admin
    link's thread."""
    if not verdict.ok:
        return server.punt_player(player, message)
    name = str(getattr(player, "name", "") or "")
    out: Future = Future()
    try:
        ban = server.ban_player(player)
    except Exception as exc:
        note(f"{name}: the game's own ban could not be sent ({exc}); kicking as usual")
        return server.punt_player(player, message)

    def punt_instead(why: str) -> None:
        note(why)
        try:
            punt = server.punt_player(player, message)
        except BaseException as exc:
            _settle(out, error=exc)
            return

        def punted(done: Future) -> None:
            try:
                _settle(out, result=done.result())
            except BaseException as exc:
                _settle(out, error=exc)
        punt.add_done_callback(punted)

    def answered(done: Future) -> None:
        try:
            result, error = done.result(), None
        except BaseException as exc:
            result, error = None, exc
        kind, words = classify(result, error)
        if kind == BANNED:
            banned(verdict.pcid, name)
            listed = read_banlist(exe_path)
            where = ""
            if listed is not None:
                names = [n for p, n in listed if _same(p, verdict.pcid)]
                if any(not _same(n, name) for n in names if n):
                    where = (" WARNING: banlist.txt now shows that account ID under another name too; "
                             "check the file while the server is stopped")
            note(f"{name}: also banned by the game (account ID {verdict.pcid}); the game kicked them" + where)
            _settle(out, result=result)
        elif kind == KICKED_ONLY:
            note(f"{name}: the game kicked them but did not keep its own ban ({words}); "
                 f"WolfRAT's list still keeps them out")
            _settle(out, result=result)
        elif kind == NO_PCID:
            punt_instead(f"{name}: no account ID on this server (LAN / TAC), kicking as usual")
        else:
            punt_instead(f"{name}: the game's own ban did not go through ({words}); kicking as usual")

    ban.add_done_callback(answered)
    return out


def kick_after_ban(server, player, message: str = "", *, expiry: str = "", bans_tab=None) -> Future:
    """The kick after a new ban, for every caller (Players tab, !ban, the
    phone, the bad-words Ban): through the Bans tab's ``kick_banned`` (the
    game's own ban too when safe), or the plain punt when there is no Bans tab.
    ``bans_tab``: the tab when the caller holds it; else ``server._bans_tab``."""
    if bans_tab is None:
        bans_tab = getattr(server, "_bans_tab", None)
    kick_banned = getattr(bans_tab, "kick_banned", None)
    if callable(kick_banned):
        return kick_banned(server, player, message, expiry=expiry)
    return server.punt_player(player, message)


def undo_text(name: str) -> str:
    return (f"{name} is also banned by the game itself (account ID). WolfRAT can't lift that: stop the "
            f"server, delete the line with {name} from banlist.txt in the server's folder, and start it "
            f"again.")
