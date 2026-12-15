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


class OnTogether:
    """``on(a, b)``: True when names ``a`` and ``b`` were on the server at the same time for
    TOGETHER_SECONDS or more, all visits added up.  Each name's visits are read once and every
    answer is kept, so ``build`` can ask about any two names (04-players fault 3: the check is
    made for every name of one group against every name of the other, not only for the two
    names that share a network)."""

    def __init__(self, db, now: float) -> None:
        self._db, self._now = db, now
        self._visits: dict = {}
        self._answers: dict = {}

    def _of(self, name):
        if name not in self._visits:
            self._visits[name] = self._db.execute(
                'SELECT joined, COALESCE("left", ?) FROM sessions WHERE name_lower = ?', (self._now, name)).fetchall()
        return self._visits[name]

    def __call__(self, a, b) -> bool:
        p = pair(a, b)
        if p not in self._answers:
            total = 0.0
            for start_a, end_a in self._of(p[0]):
                for start_b, end_b in self._of(p[1]):
                    total += max(0.0, min(end_a, end_b) - max(start_a, start_b))
                    if total >= TOGETHER_SECONDS:
                        break
                if total >= TOGETHER_SECONDS:
                    break
            self._answers[p] = total >= TOGETHER_SECONDS
        return self._answers[p]


def seen_together(db, pairs: Iterable, now: float, on: Optional[OnTogether] = None) -> set:
    """Those of ``pairs`` whose two names were on the server at the same time for
    TOGETHER_SECONDS or more, all visits added up."""
    on = on if on is not None else OnTogether(db, now)
    return {pair(a, b) for a, b in pairs if on(a, b)}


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
    # Names that could belong to either of two (or more) players who are not one person (a house
    # of two, a guest on two people's networks): linked to neither, listed for the owner to say
    # (04-players faults 3, 24).  ((name, (main name, main name, ...)), ...)
    unsure: tuple = ()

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


UNSURE_ROUNDS = 8                 # how many times the grouping is worked again as names are set aside


def build(weight: Mapping, auto: Iterable = (), together: Iterable = (), apart: Iterable = (),
          manual: Iterable = (), on_together=None) -> Links:
    """Group the names.  ``weight`` (name -> duels) picks each group's main name: the one that
    has played the most.  ``auto`` = same-network pairs, ``together`` = pairs seen on at the same
    time, ``apart`` / ``manual`` = the owner's word.  ``on_together(a, b)`` (OnTogether), when
    given, answers for ANY two names, so an automatic link never puts two people who have been
    on together into one player through a third name (04-players fault 3).

    A name that could go with either of two groups that must stay apart (a new name from a
    house of two, a guest who shared a network with two people) is linked to neither and
    listed in ``Links.unsure`` for the owner (04-players fault 24), never given to whoever comes
    first in the alphabet."""
    apart = {pair(*p) for p in apart}
    manual = {pair(*p) for p in manual} - apart
    together = {pair(*p) for p in together}
    auto = {pair(*p) for p in auto}
    in_manual = {name for p in manual for name in p}

    def two_people(x, y) -> bool:
        """May ``x`` and ``y`` never be linked automatically?"""
        p = pair(x, y)
        if p in apart:
            return True
        if p in manual:
            return False
        if p in together:
            return True
        return bool(on_together is not None and on_together(x, y))

    unsure: dict = {}
    for _round in range(UNSURE_ROUNDS):
        parent, why = _group(manual, auto, apart, two_people, set(unsure))
        found = _tossups(parent, auto, two_people, set(unsure) | in_manual)
        if not found:
            break
        unsure.update(found)

    def find(name):
        while parent[name] != name:
            name = parent[name]
        return name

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
    kept = together - manual - apart
    listed = []
    for name in sorted(unsure):
        heads = sorted({main.get(other, other) for other in _neighbours(auto, name)
                        if other not in unsure and not two_people(name, other)})
        listed.append((name, tuple(heads)))
    return Links(main, tuple(groups), tuple(sorted(apart)), tuple(sorted(kept)), tuple(listed))


def _neighbours(auto: set, name: str) -> list:
    return [b if a == name else a for a, b in auto if name in (a, b)]


def _group(manual: set, auto: set, apart: set, two_people, left_out: set) -> tuple:
    """(parent, why): the owner's links first, then the automatic ones that put no two people
    together (every name of one side checked against every name of the other).  Names in
    ``left_out`` get no automatic link."""
    parent: dict = {}
    why: dict = {}
    sides: dict = {}                     # root -> its names

    def find(name):
        if name not in parent:
            parent[name] = name
            sides[name] = {name}
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    def join(a, b, blocked, reason) -> None:
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        side_a, side_b = sides[ra], sides[rb]
        if any(blocked(x, y) for x in side_a for y in side_b):
            return                               # would put two people together who must stay apart
        parent[rb] = ra
        sides[ra] = side_a | side_b
        del sides[rb]
        for name in (a, b):
            why.setdefault(name, reason)

    for a, b in sorted(manual):
        join(a, b, lambda x, y: pair(x, y) in apart, MANUAL)
    for a, b in sorted(auto):
        if a in left_out or b in left_out or two_people(a, b):
            continue
        join(a, b, two_people, AUTO)
    for name in list(parent):
        find(name)
    return parent, why


def _tossups(parent: dict, auto: set, two_people, skip: set) -> dict:
    """{name: None} for each name with automatic links into two or more groups that could each
    take it alone but cannot be put together: which one it belongs to is a toss-up."""
    def find(name):
        while parent.get(name, name) != name:
            name = parent[name]
        return name

    members: dict = {}
    for name in parent:
        members.setdefault(find(name), set()).add(name)
    out = {}
    for name in sorted({n for p in auto for n in p} - skip):
        roots = {find(other) for other in _neighbours(auto, name)
                 if other not in skip and not two_people(name, other)}
        if len(roots) < 2:
            continue
        could = [root for root in roots
                 if not any(two_people(name, other) for other in members.get(root, {root}) if other != name)]
        if len(could) >= 2:
            out[name] = None
    return out


def from_db(db, book: AltBook, weight: Mapping, now: float) -> Links:
    """The grouping for the match records as they stand, with the owner's word applied."""
    auto = ip_pairs(db)
    apart, manual = book.snapshot()
    on = OnTogether(db, now)
    return build(weight, auto, seen_together(db, auto, now, on), apart, manual, on_together=on)


__all__ = ["AltBook", "Links", "OnTogether", "build", "from_db", "ip_pairs", "seen_together", "pair", "plain", "key",
           "SETTINGS_FILE", "TOGETHER_SECONDS", "AUTO", "MANUAL", "H_AUTO", "H_LINK", "H_APART", "H_BACK"]
