"""Linked names: one player, several names, one rating (Dale 2026-12-11: "I think it should
combine them automatically. And undo this if they are on the same network by an option in WR,
that prevents people starting a new account to get around it or an admin missing it").

**Automatic.**  Two names that have ever joined from the same network (the same scrambled IP in
the match records' ``player_ips``) are taken to be one player, and so on along the chain: A with
B, B with C = one player of three names.  All their duels feed one rating, and a name joining
for the first time has that rating from its first second - no hour as "NEW" for a new account.

**Never automatically:** two names that have been on the server *at the same time* for
TOGETHER_SECONDS or more.  One person cannot be two players at once, so those are two people
on one network (a household, a LAN centre).  The owner can still link them by hand.

**The owner's word comes first** (the Linked names window, Players tab):
* *apart* - "these two are different people".  Kept apart whatever the network says, and no
  chain through a third name brings them together again.
* *together* - linked by hand, for an alt the network does not show.

**History.**  Every link made and undone is written down with its date, automatic ones too
(``AltBook.note``), so "why did my rating change" always has an answer.  Nothing is lost by a
link: kills stay stored under the name that made them and the ratings are worked out fresh
each time, so a separated name gets exactly the rating it would have had alone.

Pure rules and a small settings file here; no Qt, no Windows calls.  The collector's thread
builds the groups (``build``) each time the ratings are worked out; the window only ever
changes the ``AltBook``.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional

from wolfrat import safe_store

SETTINGS_FILE = "wolfrat_alts.json"
TOGETHER_SECONDS = 180.0      # on the server at the same time this long = two people
                              # (a rejoin while the old copy hangs overlaps for up to 2 minutes)
AUTO, MANUAL = "same network", "linked by you"
# What the history says (a complete record of every link made and undone).
H_AUTO, H_LINK, H_APART, H_BACK = ("linked automatically (same network)", "linked by you",
                                   "separated by you", "your word taken back")
HISTORY_KEPT = 2000
_COLOUR = re.compile(r"<c[0-9A-Fa-f]{3,6}>|</>")


def key(name) -> str:
    return str(name).lower()                  # the match records' key (name_lower)


def pair(a, b) -> tuple:
    a, b = key(a), key(b)
    return (a, b) if a <= b else (b, a)


def plain(name: str) -> str:
    """A name without its colour codes, for showing."""
    return _COLOUR.sub("", str(name)).strip() or str(name)


# ---- what the match records say ------------------------------------------------------------

def ip_pairs(db) -> set:
    """Every two names that have joined from the same network."""
    rows = db.execute(
        "SELECT a.name_lower, b.name_lower FROM player_ips a JOIN player_ips b"
        " ON a.ip_hash = b.ip_hash AND a.name_lower < b.name_lower WHERE a.ip_hash <> ''")
    return {pair(a, b) for a, b in rows}


def seen_together(db, pairs: Iterable, now: float) -> set:
    """Those of ``pairs`` whose two names were on the server at the same time for
    TOGETHER_SECONDS or more, all visits added up."""
    visits: dict = {}

    def of(name):
        if name not in visits:
            visits[name] = db.execute(
                'SELECT joined, COALESCE("left", ?) FROM sessions WHERE name_lower = ?', (now, name)).fetchall()
        return visits[name]

    out = set()
    for a, b in pairs:
        total = 0.0
        for start_a, end_a in of(a):
            for start_b, end_b in of(b):
                total += max(0.0, min(end_a, end_b) - max(start_a, start_b))
        if total >= TOGETHER_SECONDS:
            out.add(pair(a, b))
    return out


# ---- the owner's word ------------------------------------------------------------------------

class AltBook:
    """The pairs the owner has set: kept apart, or linked by hand.  Any thread may read it."""

    def __init__(self, path: Optional[str] = None, clock=time.time) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._apart: set = set()
        self._together: set = set()
        self._history: list = []            # [when, what, name, other name], oldest first
        self._known: set = set()            # names whose automatic link is already in the history
        self.version = 0                    # goes up with every change: time to work the ratings out again
        self._load()

    _LABEL = "Linked player names (wolfrat_alts.json)"

    def _load(self) -> None:
        # safe_store (review-1215 04-players, 17-core pattern 1): a damaged
        # file is kept aside and the owner told; one wrong value is skipped.
        if not self._path:
            return
        self._take(safe_store.load_data(self._path, label=self._LABEL))

    def _take(self, data) -> None:
        def items(name):
            value = data.get(name)
            return value if isinstance(value, list) else ()
        for name, into in (("apart", self._apart), ("together", self._together)):
            for entry in items(name):
                if isinstance(entry, (list, tuple)) and len(entry) == 2 and key(entry[0]) != key(entry[1]):
                    into.add(pair(entry[0], entry[1]))
        self._together -= self._apart
        for entry in items("history"):
            if isinstance(entry, (list, tuple)) and len(entry) == 4:
                try:
                    self._history.append([float(entry[0]), str(entry[1]), str(entry[2]), str(entry[3])])
                except (TypeError, ValueError):
                    pass
        self._known = {key(name) for name in items("known") if isinstance(name, str)}

    @staticmethod
    def _merge(base, disk, ours):
        """Two WolfRATs on one folder: each keeps the other's links."""
        if not isinstance(disk, dict):
            return ours
        base = base if isinstance(base, dict) else {}
        out = {}
        for name in ("apart", "together", "known"):
            out[name] = sorted(safe_store.merge_lists(base.get(name) or [], disk.get(name) or [],
                                                      ours[name], lambda e: json.dumps(e)),
                               key=lambda e: json.dumps(e))
        history = safe_store.merge_lists(base.get("history") or [], disk.get("history") or [],
                                         ours["history"], lambda e: json.dumps(e))
        out["history"] = sorted(history, key=lambda e: e[0] if isinstance(e, list) and e and
                                isinstance(e[0], (int, float)) else 0)[-HISTORY_KEPT:]
        return out

    def _adopt(self, merged) -> None:
        # Called from _save, which always runs with self._lock held.
        self._apart, self._together, self._history = set(), set(), []
        self._take(merged)
        self.version += 1

    def _save(self) -> None:
        if not self._path:
            return
        safe_store.save(self._path, {"apart": sorted(map(list, self._apart)),
                                     "together": sorted(map(list, self._together)),
                                     "known": sorted(self._known),
                                     "history": self._history[-HISTORY_KEPT:]},
                        label=self._LABEL, merge=self._merge, adopt=self._adopt)

    def _change(self, add: Optional[set], drop: tuple, value: tuple, what: str) -> None:
        with self._lock:
            for group in drop:
                group.discard(value)
            if add is not None:
                add.add(value)
            self._history.append([self._clock(), what, value[0], value[1]])
            self.version += 1
            self._save()

    def separate(self, a, b) -> None:
        """These two are different people."""
        if key(a) != key(b):
            self._change(self._apart, (self._together,), pair(a, b), H_APART)

    def link(self, a, b) -> None:
        """These two are the same player."""
        if key(a) != key(b):
            self._change(self._together, (self._apart,), pair(a, b), H_LINK)

    def forget(self, a, b) -> None:
        """Take the owner's word on these two away: back to what the network says."""
        self._change(None, (self._apart, self._together), pair(a, b), H_BACK)

    def note(self, links: "Links") -> None:
        """Write down the automatic links in ``links`` that are not in the history yet (the
        collector calls this each time it has worked the groups out).  A name that is no
        longer linked is forgotten, so a later link is written down again."""
        linked = {}
        for main, names in links.groups:
            for name, why in names:
                if name != main and why == AUTO:
                    linked[name] = main
        with self._lock:
            new = sorted(name for name in linked if name not in self._known)
            gone = self._known - set(linked)
            if not new and not gone:
                return
            now = self._clock()
            for name in new:
                self._history.append([now, H_AUTO, name, linked[name]])
            self._known = set(linked)
            self._save()

    def history(self) -> list:
        """[(when, what, name, other name)], newest first."""
        with self._lock:
            return [tuple(entry) for entry in reversed(self._history)]

    def snapshot(self) -> tuple:
        with self._lock:
            return frozenset(self._apart), frozenset(self._together)


# ---- the groups ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Links:
    """One finished grouping.  Never changed after it is made."""
    main: Mapping = field(default_factory=dict)       # name -> the group's main name (only names in a group)
    groups: tuple = ()                                # ((main, ((name, why), ...)), ...) main first, biggest group first
    apart: tuple = ()                                 # pairs the owner keeps apart
    together_seen: tuple = ()                         # same network, but seen playing at the same time

    def of(self, name) -> str:
        name = key(name)
        return self.main.get(name, name)

    def members(self, name) -> tuple:
        """Every name of the player ``name`` belongs to (just the name itself when it stands alone)."""
        main = self.of(name)
        for head, names in self.groups:
            if head == main:
                return tuple(n for n, _why in names)
        return (key(name),)


def build(weight: Mapping, auto: Iterable = (), together: Iterable = (), apart: Iterable = (),
          manual: Iterable = ()) -> Links:
    """Group the names.  ``weight`` (name -> duels) picks each group's main name: the one that
    has played the most.  ``auto`` = same-network pairs, ``together`` = pairs seen on at the same
    time, ``apart`` / ``manual`` = the owner's word."""
    apart = {pair(*p) for p in apart}
    manual = {pair(*p) for p in manual} - apart
    blocked_auto = apart | ({pair(*p) for p in together} - manual)
    parent: dict = {}
    why: dict = {}

    def find(name):
        parent.setdefault(name, name)
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    def members(root) -> list:
        return [n for n in list(parent) if find(n) == root]

    def join(a, b, blocked, reason) -> None:
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        side_a, side_b = set(members(ra)), set(members(rb))
        if any((x in side_a and y in side_b) or (x in side_b and y in side_a) for x, y in blocked):
            return                               # would put two people together who must stay apart
        parent[rb] = ra
        for name in (a, b):
            why.setdefault(name, reason)

    for a, b in sorted(manual):
        join(a, b, apart, MANUAL)
    for a, b in sorted({pair(*p) for p in auto}):
        if pair(a, b) not in blocked_auto:
            join(a, b, blocked_auto, AUTO)

    by_root: dict = {}
    for name in parent:
        by_root.setdefault(find(name), []).append(name)
    main, groups = {}, []
    for names in by_root.values():
        if len(names) < 2:
            continue
        names.sort(key=lambda n: (-float(weight.get(n, 0)), n))
        head = names[0]
        for name in names:
            main[name] = head
        groups.append((head, tuple((n, why.get(n, AUTO)) for n in names)))
    groups.sort(key=lambda g: (-len(g[1]), -float(weight.get(g[0], 0)), g[0]))
    kept = {pair(*p) for p in together} - manual - apart
    return Links(main, tuple(groups), tuple(sorted(apart)), tuple(sorted(kept)))


def from_db(db, book: AltBook, weight: Mapping, now: float) -> Links:
    """The grouping for the match records as they stand, with the owner's word applied."""
    auto = ip_pairs(db)
    apart, manual = book.snapshot()
    return build(weight, auto, seen_together(db, auto, now), apart, manual)


__all__ = ["AltBook", "Links", "build", "from_db", "ip_pairs", "seen_together", "pair", "plain", "key",
           "SETTINGS_FILE", "TOGETHER_SECONDS", "AUTO", "MANUAL", "H_AUTO", "H_LINK", "H_APART", "H_BACK"]
