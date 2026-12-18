"""Moderator ranks: who may type which chat command.

Pure data + rules, no Qt.  The Mods tab owns one ``ModRoster``; the chat
command gate asks it ``allows(sender, "!ban")``.

The ranks are the server owner's to set up (Dale, 2026-12-06: "Ranks should be
set up by the WolfRAT server owner. New owners can have the admin rank in
there by default but it's custom and can be changed or renamed").  A new
install starts with two, and both are ordinary ranks: their commands can be
ticked and unticked, they can be renamed, and deleted.

* **Admin** - every command except ``!mod`` / ``!unmod``.
* **Moderator** - the day-to-day commands.  Everyone on a pre-2.6.6 mods list
  lands here.

Owners can add any number of ranks ("Server Owner", "Trial Mod") and tick
which commands each one gets.  No rank has to hold everything: the WolfRAT
window and its phone page are the owner's and need no rank.  A command added
by a later release is off for every rank until the owner ticks it.

Up to 2.10.38 Admin was built in: it always held every command, could not be
edited and was never written to the file.  A file from then (no
``ranks_version``) is read as it was meant: Admin with every command of that
time (``LEGACY_ADMIN``), so nothing changes on a server until its owner
changes it.

Saved inside ``wolfrat_mods.json`` next to the plain ``mods`` name list, which
is still written so an older WolfRAT keeps working after a roll-back (it gives
Admin every command again and ignores the Admin entry).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Optional

ADMIN = "Admin"              # the names of the two ranks a new install starts with
MODERATOR = "Moderator"
MAX_RANK_NAME = 24
RANKS_VERSION = 2            # in the file once every rank, Admin too, is the owner's own

# (section, ((permission key, label shown beside the tick-box, commands),))
PERMISSION_GROUPS = (
    ("Match control", (
        ("startvote", "!startvote - start the map vote now", ("!startvote",)),
        ("startgame", "!startgame - end the start delay (game in 5 s)", ("!startgame",)),
        ("next", "!next - skip to the next map", ("!next",)),
        ("map", "!map - switch to any map", ("!map",)),
        ("setnext", "!setnext - choose the next map (no skip)", ("!setnext",)),
        ("gametime", "!gametime - set the game time", ("!gametime",)),
        ("time", "!time - set the time of day", ("!time",)),
    )),
    ("Weather", (
        ("weather", "Sky commands - !storm !rain !snow !fog !clear ...",
         ("!storm", "!rain", "!drizzle", "!snow", "!blizzard", "!fog",
          "!overcast", "!clear")),
        ("quake", "!quake - earthquake", ("!quake",)),
        ("lightning", "!lightning - flash and thunder", ("!lightning",)),
        ("weather_dynamic", "!weather on / off - the changing weather", ("!weather",)),
    )),
    ("Sky", (
        ("sky", "!sky - sky colours, scenes and the demo", ("!sky",)),
    )),
    ("Teams", (
        ("swap", "!swap - move a player to the other team", ("!swap",)),
        ("mixteams", "!mixteams - shuffle everyone", ("!mixteams",)),
        ("balanceteams", "!balanceteams - even the teams up", ("!balanceteams",)),
        # Added 2026-12-11: off for every rank, Admin too, until the owner ticks them.
        ("autobalance", "!autobalance on / off - the automatic team balance", ("!autobalance",)),
        ("mmrbalance", "!mmrbalance on / off - balancing by player rating (MMR)", ("!mmrbalance",)),
    )),
    ("Players", (
        ("warn", "!warn - warn a player", ("!warn",)),
        ("kill", "!kill - kill a player", ("!kill",)),
        ("kick", "!kick - kick a player", ("!kick",)),
        ("ban", "!ban / !unban - ban and unban a player", ("!ban", "!unban")),
    )),
    ("Rotation", (
        ("add", "!add - add a map to the rotation", ("!add",)),
        ("remove", "!remove - remove a map from the rotation", ("!remove",)),
        # Added 2026-12-18 (Dale): off for every rank, Admin too, until the owner ticks it.
        ("reload", "!reload - read the map files again (new maps, no restart)", ("!reload",)),
    )),
    # Off for every rank, Admin too, until the owner ticks it (mod_grant.py).
    ("Making moderators", (
        ("mod", "!mod / !unmod - this rank may give a player a rank, or take one away",
         ("!mod", "!unmod")),
    )),
)

ALL_PERMISSIONS = tuple(
    key for _, perms in PERMISSION_GROUPS for key, _, _ in perms
)
_COMMAND_PERMISSION = {
    command: key
    for _, perms in PERMISSION_GROUPS
    for key, _, commands in perms
    for command in commands
}

# Every command there was while Admin was built in (2.6.6 - 2.10.38): what
# the Admin rank of a file from then holds, and what a new install's Admin
# starts with.  Fixed: a command added later is never put in here.
LEGACY_ADMIN = frozenset({
    "startvote", "startgame", "next", "map", "setnext", "gametime", "time",
    "weather", "quake", "lightning", "weather_dynamic", "sky",
    "swap", "mixteams", "balanceteams", "warn", "kill", "kick", "ban",
    "add", "remove",
})
DEFAULT_ADMIN = LEGACY_ADMIN

# What a Moderator can do out of the box: run the match day to day, but not
# ban, force a map, change the game time or edit the rotation.
DEFAULT_MODERATOR = frozenset({
    "startvote", "startgame", "next", "weather", "quake", "lightning", "weather_dynamic", "sky",
    "swap", "mixteams", "balanceteams", "warn", "kill", "kick",
})


def permission_for(command: str) -> Optional[str]:
    """Permission key guarding a chat command, or None if it is not guarded."""
    return _COMMAND_PERMISSION.get(command.lower())


class RankError(ValueError):
    """A rank edit the owner should be told about, in plain words."""


@dataclass
class Rank:
    name: str
    permissions: frozenset


class ModRoster:
    """Ranks, and which rank each moderator holds."""

    def __init__(self) -> None:
        self._ranks: list[Rank] = [
            Rank(ADMIN, DEFAULT_ADMIN),
            Rank(MODERATOR, DEFAULT_MODERATOR),
        ]
        self._members: dict[str, tuple[str, str]] = {}  # lower -> (display, rank)

    # ---- load / save ----

    @classmethod
    def from_config(cls, cfg: Mapping) -> "ModRoster":
        roster = cls()
        # A file written since the ranks became the owner's own lists every
        # rank, and is taken as it stands.  An older one never listed Admin:
        # there it keeps every command it had (the start above).
        owned = cfg.get("ranks_version") == RANKS_VERSION
        saved = []
        ranks = cfg.get("ranks")
        for entry in (ranks if isinstance(ranks, (list, tuple)) else ()):
            if not isinstance(entry, Mapping):
                continue
            name = " ".join(str(entry.get("name", "")).split())[:MAX_RANK_NAME]
            if not name:
                continue
            if not owned and name.casefold() == ADMIN.casefold():
                continue                     # a hand-edited old file cannot trim Admin
            granted = entry.get("permissions")
            permissions = frozenset(
                key for key in (granted if isinstance(granted, (list, tuple)) else ())
                if isinstance(key, str) and key in ALL_PERMISSIONS
            )
            saved.append(Rank(name, permissions))
        if owned and saved:
            roster._ranks = []
        for rank in saved:
            existing = roster._find_rank(rank.name)
            if existing is not None:
                existing.permissions = rank.permissions
            else:
                roster._ranks.append(rank)
        assigned = cfg.get("mod_ranks")
        assigned = assigned if isinstance(assigned, Mapping) else {}
        assigned = {str(k).lower(): str(v) for k, v in assigned.items()}
        mods = cfg.get("mods")
        for display in (mods if isinstance(mods, (list, tuple)) else ()):
            display = str(display).strip()
            if not display:
                continue
            # pre-2.6.6 file, or a name with no/unknown rank: Moderator (or
            # the least of the ranks when there is none of that name)
            rank = roster._find_rank(assigned.get(display.lower(), ""))
            roster._members[display.lower()] = (
                display, (rank or roster.default_rank()).name
            )
        return roster

    def to_config(self) -> dict:
        """Keys to merge into wolfrat_mods.json."""
        return {
            "mods": sorted(display for display, _ in self._members.values()),
            "mod_ranks": {
                display: rank
                for display, rank in sorted(self._members.values())
            },
            "ranks_version": RANKS_VERSION,
            "ranks": [
                {"name": rank.name, "permissions": sorted(rank.permissions)}
                for rank in self._ranks
            ],
        }

    # ---- people ----

    def names(self) -> dict:
        """{lowercase name: display name} - the shape the tab has always used."""
        return {key: display for key, (display, _) in self._members.items()}

    def members(self) -> list:
        """[(display name, rank name)] sorted by name."""
        return sorted(self._members.values(), key=lambda m: m[0].casefold())

    def add_member(self, name: str, rank: Optional[str] = None) -> bool:
        """``rank`` None, or one that is not there: the default rank."""
        name = name.strip()
        if not name or name.lower() in self._members:
            return False
        found = self._find_rank(rank) if rank else None
        self._members[name.lower()] = (name, (found or self.default_rank()).name)
        return True

    def remove_member(self, name: str) -> bool:
        return self._members.pop(name.strip().lower(), None) is not None

    def set_member_rank(self, name: str, rank: str) -> bool:
        key = name.strip().lower()
        found = self._find_rank(rank)
        if key not in self._members or found is None:
            return False
        self._members[key] = (self._members[key][0], found.name)
        return True

    def rank_of(self, name: str) -> Optional[Rank]:
        member = self._members.get(name.strip().lower())
        return self._find_rank(member[1]) if member else None

    def allows(self, name: str, command: str) -> bool:
        """May this moderator type this command?  Unguarded commands: yes."""
        rank = self.rank_of(name)
        if rank is None:
            return False
        key = permission_for(command)
        return key is None or key in rank.permissions

    # ---- ranks ----

    def ranks(self) -> list:
        return list(self._ranks)

    def default_rank(self) -> Rank:
        """Where somebody lands when no rank is named (a pre-ranks mods list,
        ``!mod Badger`` with no rank typed, the People page's 'Add as'): the
        rank called Moderator while there is one, else the rank with the
        fewest commands (the later one when two have as few), so nobody gets
        more than was meant."""
        named = self._find_rank(MODERATOR)
        if named is not None:
            return named
        least = self._ranks[0]
        for rank in self._ranks[1:]:
            if len(rank.permissions) <= len(least.permissions):
                least = rank
        return least

    def rank_names(self) -> list:
        return [rank.name for rank in self._ranks]

    def member_count(self, rank: str) -> int:
        found = self._find_rank(rank)
        if found is None:
            return 0
        return sum(1 for _, held in self._members.values() if held == found.name)

    def add_rank(self, name: str, copy_from: Optional[str] = None) -> Rank:
        """A new rank with the commands of ``copy_from``: the default rank
        when none is named, no commands when the one named is not there."""
        name = self._checked_new_name(name)
        source = self.default_rank() if copy_from is None else self._find_rank(copy_from)
        rank = Rank(name, source.permissions if source else frozenset())
        self._ranks.append(rank)
        return rank

    def rename_rank(self, old: str, new: str) -> Rank:
        rank = self._require(old)
        if new.strip().casefold() != rank.name.casefold():
            new = self._checked_new_name(new)
        else:
            new = new.strip()
        for key, (display, held) in list(self._members.items()):
            if held == rank.name:
                self._members[key] = (display, new)
        rank.name = new
        return rank

    def delete_rank(self, name: str) -> None:
        rank = self._require(name)
        if len(self._ranks) == 1:
            raise RankError("There has to be at least one rank.")
        count = self.member_count(rank.name)
        if count:
            # never move people silently: another rank may hold more power
            raise RankError(
                f"{count} {'person is' if count == 1 else 'people are'} still "
                f"in {rank.name}. Move them to another rank first."
            )
        self._ranks.remove(rank)

    def set_permission(self, rank: str, key: str, allowed: bool) -> None:
        found = self._find_rank(rank)
        if found is None:
            raise RankError(f"No rank called {rank}.")
        if key not in ALL_PERMISSIONS:
            raise RankError(f"Unknown command permission: {key}")
        permissions = set(found.permissions)
        (permissions.add if allowed else permissions.discard)(key)
        found.permissions = frozenset(permissions)

    def ranks_allowing(self, command: str) -> list:
        """Rank names that may use a command ([] = not a guarded command)."""
        key = permission_for(command)
        if key is None:
            return []
        return [rank.name for rank in self._ranks if key in rank.permissions]

    # ---- internals ----

    def _find_rank(self, name: str) -> Optional[Rank]:
        folded = str(name).strip().casefold()
        return next(
            (rank for rank in self._ranks if rank.name.casefold() == folded), None
        )

    def _require(self, name: str) -> Rank:
        rank = self._find_rank(name)
        if rank is None:
            raise RankError(f"No rank called {name}.")
        return rank

    def _checked_new_name(self, name: str) -> str:
        name = " ".join(str(name).split())
        if not name:
            raise RankError("Give the rank a name.")
        if len(name) > MAX_RANK_NAME:
            raise RankError(f"Rank names can be up to {MAX_RANK_NAME} characters.")
        if self._find_rank(name) is not None:
            raise RankError(f"There is already a rank called {name}.")
        return name


def commands_for(keys: Iterable[str]) -> list:
    """Chat commands unlocked by a set of permission keys, in menu order."""
    keys = set(keys)
    return [
        command
        for _, perms in PERMISSION_GROUPS
        for key, _, commands in perms if key in keys
        for command in commands
    ]


__all__ = [
    "ADMIN", "ALL_PERMISSIONS", "DEFAULT_ADMIN", "DEFAULT_MODERATOR", "LEGACY_ADMIN",
    "MAX_RANK_NAME", "MODERATOR", "ModRoster", "PERMISSION_GROUPS", "RANKS_VERSION",
    "Rank", "RankError",
    "commands_for", "permission_for",
]
