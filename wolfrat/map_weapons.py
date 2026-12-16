"""Map weapons: each map comes up with its own weapon list.

A rule is a map name (exact file name, or a part of it such as "western") and
a Yes / Armory / No for every weapon, saved from the server's live table with
"Save for this map". When the server's current map changes, WolfRAT sends
that map's rule; a map with no rule gets every weapon Yes (or is left alone,
if the admin picks that).

Why this works, tested 2026-10-14 on a test host + joined player
(details: WolfRAT vault, Development/Map Weapons.md): WEAPON SET changes the server's table at
once, and the server checks a spawn kit and the armoury against that table.
A map change does NOT reset it, so going back to a normal map needs the
"every weapon Yes" step.

BUT a player's weapon MENU is taken when they load into the map.  On Dale's
server (2026-10-15) a big TAC map kept the admin port silent for 20 s, the
drop + 30 s reconnect made WolfRAT 55 s late, and everyone loaded in with
the old map's list.  So the next map's weapons now go on BEFORE the load:
  * WolfRAT's own switches (!map, the vote, Missions tab, web admin): the
    ServerManager runs ``steps_before_cycle`` just before MISSION CYCLE;
  * a round that ends on its own (timer, objectives, kill limit): the main
    window watches the server's round-over flag and calls ``round_over``
    - the server waits about 20 s on the scoreboard before it loads.
The normal "new map" apply still runs after the load as the check.

Weapons are applied once per map, plus one check a few seconds later. After
that WolfRAT keeps its hands off, so an admin can still hand weapons back
mid-match from the Weapons tab.

Rules are keyed by weapon NAME, not the ADMDEF number, so a rule survives a
mod that renumbers its weapons.

Map names keep their game-mode prefix here (unlike Weather and Sky, where
DM-, TD- and TK-SulphurCreek are one map): a deathmatch and a team
deathmatch on the same ground want different weapons (Dale, 2026-10-19).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time

from wolfrat import manual_mode
from wolfrat import safe_store
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from wolfrat.admin_commands import WeaponEntry, WeaponMode

_EXTENSION = re.compile(r"\.(bms|npj|npz|mis)$", re.IGNORECASE)   # .npz too (05 B15)
_MAP_FILE = re.compile(r"\.(?:bms|npj|npz)\b", re.IGNORECASE)


def map_key(name: str) -> str:
    """Lower case, no extension, letters and digits only. The game-mode
    prefix STAYS: 'DM-SulphurCreek.bms' -> 'dmsulphurcreek'."""
    text = _EXTENSION.sub("", (name or "").strip().lower())
    return re.sub(r"[^a-z0-9]", "", text)

NO_RULE_ALL_YES = "all_yes"
NO_RULE_LEAVE = "leave"
NO_RULE_DEFAULT = "default"
NO_RULE_LABELS = {
    NO_RULE_ALL_YES: "Every weapon Yes",
    # 07 A1: 'Leave them as they are' meant the LAST map's weapons (the game
    # does not reset its table at a map change), so it says so now.
    NO_RULE_LEAVE: "Keep the last map's weapons",
    # 07 A7: the server's own normal weapons, as the owner saved them.
    NO_RULE_DEFAULT: "My saved default weapons",
}
MODE_WORD = {WeaponMode.ALWAYS: "Yes", WeaponMode.ARMORY: "Armory", WeaponMode.NEVER: "No"}

RECHECK_SECONDS = 8.0       # second look after an apply, for a server that resets on load
PREPARED_SECONDS = 90.0     # a pre-load set this recent covers the round-over call too
BEFORE_LOAD = "before the next map loads"
# Server memory (same PC): 0 while a round is played, 1 from the moment it ends
# (timer, objectives, kill limit or MISSION CYCLE) until the next map starts.
ROUND_OVER_FLAG = 0x024C1928
RETRY_SECONDS = 3.0
MAX_ATTEMPTS = 3
MAX_APPLIES_PER_MAP = 3   # failures + 'changed back' re-applies, then wait for the next map
ALL_YES = "\x00every weapon Yes"   # a request that is not a map: put every weapon back to Yes


@dataclass
class MapRule:
    match: str                                   # map file name, or part of a name
    weapons: dict = field(default_factory=dict)  # weapon name -> "ALWAYS" / "ARMORY" / "NEVER"
    label: str = ""                              # the map's display name when it was saved
    saved: str = ""

    def others(self) -> WeaponMode:
        """The mode for a weapon the rule has never seen (a new mod weapon):
        whatever most of the rule's weapons are."""
        counts = Counter(self.weapons.values())
        if not counts:
            return WeaponMode.ALWAYS
        return WeaponMode(max(sorted(counts), key=lambda word: counts[word]))

    def mode_for(self, weapon_name: str) -> WeaponMode:
        word = _lower_lookup(self.weapons).get(weapon_name.lower())
        return WeaponMode(word) if word else self.others()

    def summary(self) -> str:
        counts = Counter(self.weapons.values())
        return ", ".join(f"{counts[mode.value]} {MODE_WORD[mode]}"
                         for mode in (WeaponMode.ALWAYS, WeaponMode.ARMORY, WeaponMode.NEVER)
                         if counts[mode.value])

    def to_json(self) -> dict:
        return {"match": self.match, "label": self.label, "saved": self.saved,
                "weapons": dict(self.weapons)}

    @classmethod
    def from_json(cls, data: dict) -> Optional["MapRule"]:
        match = str(data.get("match") or "").strip()
        if not map_key(match):
            return None
        weapons = {}
        given = data.get("weapons")
        for name, word in (given.items() if isinstance(given, dict) else ()):
            word = str(word).upper()
            if word in WeaponMode.__members__:
                weapons[str(name)] = word
        return cls(match=match, weapons=weapons, label=str(data.get("label") or ""),
                   saved=str(data.get("saved") or ""))


def _lower_lookup(weapons: dict) -> dict:
    return {str(name).lower(): word for name, word in weapons.items()}


@dataclass
class MapWeaponsConfig:
    enabled: bool = False          # off until the admin ticks it: it overrides game.cfg weapons
    no_rule: str = NO_RULE_ALL_YES
    rules: list = field(default_factory=list)
    default: dict = field(default_factory=dict)   # weapon name -> mode for NO_RULE_DEFAULT

    def default_rule(self) -> Optional["MapRule"]:
        return MapRule(match="(maps without a rule)", weapons=dict(self.default)) if self.default else None

    def to_json(self) -> dict:
        return {"enabled": self.enabled, "no_rule": self.no_rule,
                "rules": [rule.to_json() for rule in self.rules],
                "default": dict(self.default)}

    @classmethod
    def from_json(cls, data: dict) -> "MapWeaponsConfig":
        # One wrong value or rule costs only itself, never every rule
        # (review-1215 05-missions B11, 07-weapons).
        config = cls(enabled=safe_store.pick(data, "enabled", False, bool, label=LABEL))
        no_rule = data.get("no_rule")
        config.no_rule = no_rule if isinstance(no_rule, str) and no_rule in NO_RULE_LABELS else NO_RULE_ALL_YES
        rules = data.get("rules")
        for item in (rules if isinstance(rules, list) else ()):
            try:
                rule = MapRule.from_json(item) if isinstance(item, dict) else None
            except Exception:
                rule = None
            if rule is not None:
                config.rules.append(rule)
        given = data.get("default")
        for name, word in (given.items() if isinstance(given, dict) else ()):
            word = str(word).upper()
            if word in WeaponMode.__members__:
                config.default[str(name)] = word
        return config


LABEL = "Map Weapons rules (wolfrat_map_weapons.json)"


def load_config(path: str) -> MapWeaponsConfig:
    # safe_store (review-1215 17-core pattern 1): BOM-tolerant; a damaged file
    # is kept aside and the owner told, never replaced by an empty one.
    return MapWeaponsConfig.from_json(safe_store.load_data(path, label=LABEL))


def _merge(base, disk, ours):
    """Two WolfRATs on one folder (07-weapons): rules merge map by map."""
    if not isinstance(disk, dict):
        return ours
    out = safe_store.merge3({k: v for k, v in (base or {}).items() if k != "rules"},
                            {k: v for k, v in disk.items() if k != "rules"},
                            {k: v for k, v in ours.items() if k != "rules"})
    rule_key = lambda r: map_key(str(r.get("match") or "")) if isinstance(r, dict) else None  # noqa: E731
    out["rules"] = safe_store.merge_lists((base or {}).get("rules") or [],
                                          disk.get("rules") if isinstance(disk.get("rules"), list) else [],
                                          ours["rules"], rule_key)
    return out


def save_config(path: str, config: MapWeaponsConfig) -> bool:
    """Write safely (temp file + swap, .bak kept).  False = not written (logged);
    never raises (a failed save gave the crash box, 05-missions B11).  The other
    copy's rules, if a second WolfRAT changed the file, are taken in."""
    def adopt(merged):
        other = MapWeaponsConfig.from_json(merged)
        config.enabled, config.no_rule = other.enabled, other.no_rule
        config.rules[:] = other.rules
    return safe_store.save(path, config.to_json(), label=LABEL, indent=1, merge=_merge, adopt=adopt)


def file_key(name: str) -> str:
    """The map's exact file name, any case, without its extension:
    'AS-Villa.bms' -> 'as-villa'. Unlike map_key, nothing else is dropped."""
    return _EXTENSION.sub("", (name or "").strip()).casefold()


def rule_for(map_name: Optional[str], rules: Sequence[MapRule]) -> Optional[MapRule]:
    """The rule saved for exactly this map file (any case, extension or not).

    Review 2026-12-15 (05 B3 / 07): a rule used to also cover any map whose
    name contained it, so MegaCity's weapons went to MegaCity2 and
    MegaCityNoHeli, and AS-Villa's to AAS-Villa.  Exact file names only now;
    a rule that matches no map on the server is marked on the Weapons tab."""
    target = file_key(map_name or "")
    if not target:
        return None
    for rule in rules:
        if file_key(rule.match) == target:
            return rule
    return None


def rule_matches_a_map(rule: MapRule, map_files) -> bool:
    """True when ``rule`` is for one of ``map_files`` (05 B4: a renamed map
    loses its rule without a word, so such rules are marked)."""
    key = file_key(rule.match)
    return any(file_key(name) == key for name in map_files or ())


def targets(entries: Sequence[WeaponEntry], rule: Optional[MapRule],
            no_rule: str) -> Optional[dict]:
    """ADMDEF id -> wanted mode for every weapon on the server, or None for
    "leave this map alone"."""
    if rule is None:
        if no_rule == NO_RULE_LEAVE:
            return None
        return {entry.admdef_id: WeaponMode.ALWAYS for entry in entries}
    return {entry.admdef_id: rule.mode_for(entry.name) for entry in entries}


def rule_or_default(map_name, config: "MapWeaponsConfig") -> Optional[MapRule]:
    """The map's own rule, else the saved defaults when the owner picked
    'My saved default weapons' for maps without a rule (07 A7)."""
    rule = rule_for(map_name, config.rules)
    if rule is None and config.no_rule == NO_RULE_DEFAULT:
        return config.default_rule()
    return rule


@dataclass(frozen=True)
class Step:
    mode: WeaponMode
    entry: Optional[WeaponEntry] = None          # None = WEAPON SET ALL

    def describe(self) -> str:
        what = "every weapon" if self.entry is None else self.entry.name
        return f"{what} -> {MODE_WORD[self.mode]}"


def plan(entries: Sequence[WeaponEntry], wanted: dict) -> list:
    """The fewest commands that turn `entries` into `wanted`: either one SET
    per weapon that is wrong, or SET ALL to the commonest wanted mode then
    the exceptions, whichever is shorter. A table that is already right
    gives no commands at all."""
    wrong = [entry for entry in entries if wanted.get(entry.admdef_id, entry.mode) is not entry.mode]
    if not wrong:
        return []
    counts = Counter(wanted[entry.admdef_id] for entry in entries if entry.admdef_id in wanted)
    base = max(sorted(counts, key=lambda mode: mode.value), key=lambda mode: counts[mode])
    exceptions = [entry for entry in entries
                  if entry.admdef_id in wanted and wanted[entry.admdef_id] is not base]
    if 1 + len(exceptions) < len(wrong):
        return [Step(base)] + [Step(wanted[entry.admdef_id], entry) for entry in exceptions]
    return [Step(wanted[entry.admdef_id], entry) for entry in wrong]


def still_wrong(entries: Sequence[WeaponEntry], wanted: dict) -> list:
    return [entry for entry in entries if wanted.get(entry.admdef_id, entry.mode) is not entry.mode]


def full_plan(entries: Sequence[WeaponEntry], wanted: dict) -> list:
    """Every weapon to its wanted mode WITHOUT trusting the table we hold
    (it can be minutes old): SET ALL to the commonest mode, then the rest."""
    counts = Counter(wanted[entry.admdef_id] for entry in entries if entry.admdef_id in wanted)
    if not counts:
        return []
    base = max(sorted(counts, key=lambda mode: mode.value), key=lambda mode: counts[mode])
    return [Step(base)] + [Step(wanted[entry.admdef_id], entry) for entry in entries
                           if entry.admdef_id in wanted and wanted[entry.admdef_id] is not base]


def _line_file(line: str) -> str:
    """The file name of one MISSION LIST line.  Taken up to its extension,
    so 'AS - Black Rock TAC.npj' stays whole (05 B2: it was cut to 'AS')."""
    text = re.sub(r"<[^>]*>", "", str(line or "")).strip()
    head = re.match(r"^\d+\s*[:.]\s*", text)
    if head:
        text = text[head.end():]
    found = _MAP_FILE.search(text)
    if found:
        return text[:found.end()].strip()
    return text.split(" - ")[0].strip()


def _mission_rows(lines) -> list:
    """(file name, current?, next?, x2?, flipped?) for each MISSION LIST line.
    '(2x)' / '(IS FLIPPED)' are printed by the server (Kong.c L38659-38680)."""
    rows = []
    for line in lines or ():
        line = str(line)
        if " - " not in line and not _MAP_FILE.search(line):
            continue
        name = _line_file(line)
        if name:
            rows.append((name, "<CURRENT MISSION>" in line, "<NEXT MISSION>" in line,
                         "(2x)" in line, "(IS FLIPPED)" in line))
    return rows


def next_from_rows(rows) -> Optional[str]:
    """The map the server loads next, from (name, current, next, x2, flipped)
    rows (07 A2; OpenNova novaworld-net-re.md 5.70.4-5.70.5):
    the <NEXT MISSION> row (a SETNEXT skips an x2 second half); else, when
    the map being played is x2 and in its first half (not flipped), the SAME
    map (the server replays it, sides swapped); else the row after it.
    Several rows marked current: unknown (the after-load apply does the work)."""
    rows = list(rows)
    for name, _current, is_next, _x2, _flipped in rows:
        if is_next:
            return name
    current = [index for index, row in enumerate(rows) if row[1]]
    if len(current) != 1:
        return None
    index = current[0]
    name, _c, _n, x2, flipped = rows[index]
    if x2 and not flipped:
        return name
    return rows[(index + 1) % len(rows)][0]


def next_map_from_missions(lines) -> Optional[str]:
    """The map the server loads next (see next_from_rows)."""
    return next_from_rows(_mission_rows(lines))


def next_from_entries(entries) -> Optional[str]:
    """next_from_rows for MissionEntry records: ServerManager's own copy of
    this rule (protocol._next_mission_filename) used to ignore x2."""
    rows = [(e.filename, bool(e.is_current), bool(e.is_next), bool(e.double_time),
             bool(e.is_flipped))
            for e in sorted(entries or (), key=lambda e: e.queue_index)]
    return next_from_rows(rows)


def current_half(lines) -> Optional[bool]:
    """True when the map being played is in its second (flipped) half, False
    in its first, None when the list does not say."""
    for _name, current, _next, x2, flipped in _mission_rows(lines):
        if current:
            return bool(flipped) if x2 else None
    return None


def current_map_from_missions(lines) -> Optional[str]:
    """The <CURRENT MISSION> file name from MISSION LIST lines (the parse the
    Weather and Sprees tabs use), kept whole when it holds ' - ' (05 B2)."""
    for line in lines or ():
        if "<CURRENT MISSION>" in str(line):
            return _line_file(line) or None
    return None


class ServerWeapons:
    """The keeper's three server calls on a ServerManager. They run on the
    keeper's worker thread and WAIT for each future (.result()), so a failed
    or unverified set raises into MapWeaponsKeeper.apply, which retries and
    puts the reason on the Weapons tab's "Last:" line. Nothing is dropped."""

    def __init__(self, server, timeout: float = 20.0) -> None:
        self.server = server
        self.timeout = timeout

    def list_weapons(self) -> Sequence[WeaponEntry]:
        self.server.refresh_weapons(quiet=True).result(timeout=self.timeout)
        return self.server.weapon_entries

    def set_all(self, mode: WeaponMode) -> object:
        return self.server.set_all_weapons(mode).result(timeout=self.timeout)

    def set_one(self, entry: WeaponEntry, mode: WeaponMode) -> object:
        return self.server.set_weapon(entry, mode).result(timeout=self.timeout)


class MapWeaponsKeeper:
    """Watches the current map and applies its weapons, on a worker thread.

    Every server call is injected so the logic tests without a server:
      list_weapons() -> fresh WeaponEntry list (blocking, raises on failure)
      set_all(mode) / set_one(entry, mode)    (blocking, raise on failure)
      log(text)       the WolfRAT log
      status(text)    the "Last:" line on the Weapons tab
    """

    def __init__(self, path: str, *, list_weapons: Callable[[], Sequence[WeaponEntry]],
                 set_all: Callable[[WeaponMode], object],
                 set_one: Callable[[WeaponEntry, WeaponMode], object],
                 log: Callable[[str], None] = lambda _text: None,
                 status: Callable[[str], None] = lambda _text: None,
                 clock: Callable[[], float] = time.monotonic,
                 start_thread: bool = True) -> None:
        self.path = os.fspath(path)
        self.config = load_config(self.path)
        self._list = list_weapons
        self._set_all = set_all
        self._set_one = set_one
        self._log = log
        self._status = status
        self._clock = clock
        self._wake = threading.Condition()
        self._request: Optional[tuple] = None    # (map name, reason)
        self._closed = False
        self.current_map: Optional[str] = None
        self.next_map: Optional[str] = None      # what the server loads next (mission list)
        self.applied_map: Optional[str] = None   # the map the last apply was for
        self._prepared: Optional[tuple] = None   # (map key, clock) of the last pre-load set
        self._recheck_after_connect = False
        self._manual = False                     # the admin changed weapons by hand on this map
        self._applies_this_map = 0
        self._half: Optional[bool] = None        # x2 map: False = first half, True = second
        self.last_status = "Not run yet."
        self.applying: Optional[str] = None      # map whose weapons are being set right now
        # 07 A9: 'map X applied / changed by hand' survives a WolfRAT restart,
        # so a restart mid-round does not undo the owner's hand changes.
        self._state_path = self.path[:-5] + "_state.json" if self.path.endswith(".json") \
            else self.path + ".state"
        self._state_lock = threading.Lock()
        self._restored = self._load_state(clock)
        if start_thread:
            threading.Thread(target=self._run, name="map-weapons", daemon=True).start()

    # ------------------------------------------------------------- state
    STATE_LABEL = "Map Weapons' last map (wolfrat_map_weapons_state.json)"
    STATE_SECONDS = 90 * 60    # older than a long round: not the same round any more

    def _load_state(self, clock) -> Optional[tuple]:
        data = safe_store.load_data(self._state_path, label=self.STATE_LABEL)
        name = data.get("map") if isinstance(data, dict) else None
        when = data.get("at") if isinstance(data, dict) else None
        if not isinstance(name, str) or not name or not isinstance(when, (int, float)):
            return None
        if time.time() - float(when) > self.STATE_SECONDS:
            return None
        return name, data.get("manual", False) is True     # not bool("false") (verify C14)

    def _store_state(self) -> None:
        with self._state_lock:
            safe_store.save(self._state_path,
                            {"map": self.applied_map or "", "manual": bool(self._manual),
                             "at": round(time.time())},
                            label=self.STATE_LABEL)

    # ------------------------------------------------------------- settings
    def save(self) -> None:
        save_config(self.path, self.config)

    def set_enabled(self, enabled: bool) -> None:
        self.config.enabled = bool(enabled)
        self.save()
        if enabled and self.current_map:
            self.applied_map = None
            self._ask(self.current_map, "turned on")

    def set_no_rule(self, choice: str) -> None:
        if choice in NO_RULE_LABELS:
            self.config.no_rule = choice
            self.save()

    def save_rule(self, map_name: str, entries: Sequence[WeaponEntry], label: str = "",
                  match: Optional[str] = None) -> MapRule:
        """Store the live table as the rule for this map (replacing its old one)."""
        match = (match or map_name or "").strip()
        rule = MapRule(match=match, label=label,
                       weapons={entry.name: entry.mode.value for entry in entries},
                       saved=time.strftime("%Y-%m-%d %H:%M"))
        # exact file names (review-1215): 'AS_Villa' no longer replaces 'AS-Villa'
        self.config.rules = [old for old in self.config.rules if file_key(old.match) != file_key(match)]
        self.config.rules.append(rule)
        self.save()
        if file_key(match) and file_key(match) == file_key(self.current_map or ""):
            self.applied_map = self.current_map   # it IS what the server has right now
            self._manual = False
        return rule

    def copy_rule(self, source: MapRule, maps: Sequence[tuple]) -> list:
        """Give each (map file, display name) in `maps` its own copy of
        `source`'s weapons, replacing any rule saved under that exact name.
        The maps do not need to be playing. Returns the new rules."""
        made = []
        for map_name, label in maps:
            key = file_key(map_name)
            if not key or key == file_key(source.match):
                continue
            rule = MapRule(match=map_name.strip(), label=label or "", weapons=dict(source.weapons),
                           saved=time.strftime("%Y-%m-%d %H:%M"))
            self.config.rules = [old for old in self.config.rules if file_key(old.match) != key]
            self.config.rules.append(rule)
            made.append(rule)
        if made:
            self.save()
        current = file_key(self.current_map or "")
        if self.config.enabled and current and any(file_key(rule.match) == current for rule in made):
            self._manual = False                     # the map being played just got new weapons
            self._applies_this_map = 0
            self._ask(self.current_map, "rule copied")
        return made

    def remove_rule(self, match: str) -> None:
        self.config.rules = [rule for rule in self.config.rules if file_key(rule.match) != file_key(match)]
        self.save()

    def save_default(self, entries: Sequence[WeaponEntry]) -> int:
        """07 A7: the live table becomes 'My saved default weapons' for maps
        without a rule (the server's own game.cfg weapons, as the owner
        has them).  Returns how many weapons were saved."""
        self.config.default = {entry.name: entry.mode.value for entry in entries}
        self.save()
        return len(self.config.default)

    def all_yes_now(self, reason: str = "Map Weapons off") -> None:
        """07 A1: put every weapon back to Yes on the server now (the game
        keeps the last map's table at a map change, so turning Map Weapons off
        used to leave a restricted list on for the rest of the evening)."""
        self._ask(ALL_YES, reason)

    def preparing_next(self) -> Optional[str]:
        """The next map, while its weapons are already on the server and the
        current map has not changed yet (07 A10), else None."""
        recent = self._prepared
        if not recent or self._clock() - recent[1] >= PREPARED_SECONDS:
            return None
        if recent[0] == map_key(self.current_map or ""):
            return None
        return self.next_map

    # ------------------------------------------------------------- triggers
    def on_map(self, map_name: Optional[str], half: Optional[bool] = None) -> None:
        """Called on every mission poll with the server's current map (and,
        on an x2 map, which half is being played)."""
        if not map_name:
            return
        changed = map_name != self.current_map
        self.current_map = map_name
        if changed:
            self._manual = False
            self._applies_this_map = 0
            self._half = half
            restored, self._restored = self._restored, None
            if restored is not None and restored[0] == map_name:
                # 07 A9: WolfRAT restarted on the map it already did: keep the
                # owner's hand changes, no new apply.
                self.applied_map, self._manual = map_name, restored[1]
        elif half is not None and self._half is not None and half != self._half:
            # 07 A2: the second half of an x2 map: the hand-change mark is
            # cleared and this map's weapons are checked again.
            self._half = half
            self._manual = False
            self._applies_this_map = 0
            self.applied_map = None
        elif half is not None:
            self._half = half
        if not self.config.enabled:
            return
        if manual_mode.quiet():
            if map_name != self.applied_map:
                manual_mode.skip("Map Weapons")
            return
        if map_name != self.applied_map:
            self._ask(map_name, "new map")
        elif self._recheck_after_connect and not self._manual:
            self._ask(map_name, "reconnected")
        self._recheck_after_connect = False

    def on_next(self, map_name: Optional[str]) -> None:
        """Called on every mission poll with the map the server loads next."""
        self.next_map = map_name or None

    def steps_before_cycle(self, next_map: Optional[str], entries: Sequence[WeaponEntry]) -> list:
        """WolfRAT is about to send MISSION CYCLE: the next map's weapons as
        (mode, entry or None for SET ALL) pairs, sent first in the same queue.
        Nothing when Map Weapons is off, the map is unknown, or "leave alone"."""
        next_map = next_map or self.next_map
        if not self.config.enabled or not next_map or not entries:
            return []
        if manual_mode.quiet():
            return []
        rule = rule_or_default(next_map, self.config)
        wanted = targets(entries, rule, self.config.no_rule)
        if wanted is None:
            return []
        steps = full_plan(entries, wanted)
        self._prepared = (map_key(next_map), self._clock())
        name = f"rule '{rule.match}'" if rule else "no rule"
        # 07 A11: said before anything is sent, so it says 'sending'; the
        # server manager logs how many were set once they have run.
        self._say(f"{next_map}: {name} - sending {len(steps)} command(s) before the switch.")
        return [(step.mode, step.entry) for step in steps]

    def round_over(self) -> None:
        """The server's round just ended (it loads the next map in ~20 s):
        put the next map's weapons on now, so players load in with them."""
        if not self.config.enabled or not self.next_map:
            return
        if manual_mode.quiet():
            return
        recent = self._prepared
        if recent and recent[0] == map_key(self.next_map) and \
                self._clock() - recent[1] < PREPARED_SECONDS:
            return                                # WolfRAT's own switch already did it
        self._prepared = (map_key(self.next_map), self._clock())
        self._ask(self.next_map, BEFORE_LOAD)

    def on_connected(self) -> None:
        """A (re)connect: the next mission poll checks the weapons again, in
        case the server put its own back while it loaded."""
        self._recheck_after_connect = True

    def note_manual_change(self) -> None:
        """The admin set weapons by hand: leave this map alone until it changes."""
        self._manual = True
        if self.applied_map:
            self._store_state()

    def apply_now(self) -> None:
        if self.current_map:
            self._manual = False
            self._applies_this_map = 0
            self._ask(self.current_map, "Apply now")
        else:
            self._say("No current map yet - connect to the server first.")

    def close(self) -> None:
        with self._wake:
            self._closed = True
            self._wake.notify_all()

    # ------------------------------------------------------------- worker
    def _ask(self, map_name: str, reason: str) -> None:
        with self._wake:
            self._request = (map_name, reason)
            self._wake.notify_all()

    def _take(self, timeout: Optional[float] = None) -> Optional[tuple]:
        with self._wake:
            if self._request is None and not self._closed:
                self._wake.wait(timeout)
            request, self._request = self._request, None
            return request

    @staticmethod
    def _by_hand(request: tuple) -> bool:
        """Apply now and Every weapon Yes are the owner's clicks."""
        return request[0] == ALL_YES or request[1] == "Apply now"

    def _run(self) -> None:
        while not self._closed:
            request = self._take()
            while request is not None and not self._closed:
                # A job queued just before the switch to Manual mode is not
                # sent after it (review-1215 verify C4).
                if not self._by_hand(request) and manual_mode.quiet():
                    manual_mode.skip("Map Weapons")
                    break
                self.applying = request[0]
                try:
                    request = self.apply(*request)
                finally:
                    self.applying = None

    def _all_yes(self, reason: str) -> Optional[tuple]:
        try:
            entries = list(self._list())
            wanted = {entry.admdef_id: WeaponMode.ALWAYS for entry in entries}
            steps = plan(entries, wanted)
            for step in steps:
                if step.entry is None:
                    self._set_all(step.mode)
                else:
                    self._set_one(step.entry, step.mode)
            self._say(f"every weapon back to Yes ({reason})" if steps
                      else f"every weapon is Yes already ({reason})")
        except Exception as error:  # noqa: BLE001 - on the status line
            self._say(f"could not put every weapon back to Yes: {type(error).__name__}: {error}")
        return None

    def apply(self, map_name: str, reason: str) -> Optional[tuple]:
        """One map's apply + its later check. Returns a newer request that
        arrived meanwhile (the worker runs it next), else None."""
        if map_name == ALL_YES:
            return self._all_yes(reason)
        started = self._clock()
        rule = rule_or_default(map_name, self.config)
        name = f"rule '{rule.match}'" if rule else "no rule"
        early = reason == BEFORE_LOAD             # for the NEXT map: the after-load apply still checks it
        if not early:
            self.applied_map = map_name
            self._applies_this_map += 1
        wanted, done = None, []
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                entries = list(self._list())
                if not entries:
                    raise RuntimeError("the server sent an empty weapon list")
                wanted = targets(entries, rule, self.config.no_rule)
                if wanted is None:
                    self._say(f"{map_name}: no rule - the last map's weapons kept ({reason}).")
                    return None
                steps = plan(entries, wanted)
                for step in steps:
                    if step.entry is None:
                        self._set_all(step.mode)
                    else:
                        self._set_one(step.entry, step.mode)
                    done.append(step)
                wrong = still_wrong(list(self._list()), wanted) if steps else []
                if not wrong:
                    break
                problem = f"{len(wrong)} weapon(s) did not take: " + ", ".join(e.name for e in wrong[:4])
            except Exception as error:  # noqa: BLE001 - every failure goes on the status line
                problem = f"{type(error).__name__}: {error}"
            if attempt == MAX_ATTEMPTS:
                self._say(f"{map_name}: {name} FAILED after {attempt} tries - {problem}")
                if not early and self._applies_this_map < MAX_APPLIES_PER_MAP:
                    self.applied_map = None          # the next mission poll tries again
                return None
            newer = self._take(RETRY_SECONDS)
            if newer is not None:
                return newer
        took = self._clock() - started
        counts = Counter(wanted.values())
        mix = ", ".join(f"{counts[mode]} {MODE_WORD[mode]}"
                        for mode in (WeaponMode.ALWAYS, WeaponMode.ARMORY, WeaponMode.NEVER) if counts[mode])
        if done:
            self._say(f"{map_name}: {name} set ({mix}) with {len(done)} command(s) in {took:.1f} s ({reason}).")
        else:
            self._say(f"{map_name}: {name} - already right ({mix}) ({reason}).")
        if early:
            return None
        self._store_state()
        self.applying = None                     # set; the later look is only a check
        return self._recheck(map_name, wanted, name)

    def _recheck(self, map_name: str, wanted: dict, name: str) -> Optional[tuple]:
        """One look a few seconds later; a server that reloads its own weapon
        settings during the load would show up here."""
        newer = self._take(RECHECK_SECONDS)
        if newer is not None or self._closed:
            return newer
        if self._manual or map_name != self.current_map:
            return None
        try:
            wrong = still_wrong(list(self._list()), wanted)
        except Exception:  # noqa: BLE001 - the next poll or map change tries again
            return None
        if wrong and self._applies_this_map >= MAX_APPLIES_PER_MAP:
            self._say(f"{map_name}: the server keeps changing {len(wrong)} weapon(s) back - "
                      f"stopped trying until the next map (Apply now tries again).")
            return None
        if wrong:
            self._log(f"[MAP WEAPONS] {map_name}: {len(wrong)} weapon(s) changed back after the load - setting again")
            return (map_name, "changed back after the load")
        return None

    def _say(self, text: str) -> None:
        self.last_status = text
        self._log(f"[MAP WEAPONS] {text}")
        self._status(text)
