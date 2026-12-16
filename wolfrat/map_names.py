"""The one map file name length check (review 2026-12-15, 05-missions A1, 03-console 1).

A mission file name of 32 characters or more, counted WITH its extension,
crashes the server when that map loads (seen live on 15 Nov and 5 Dec 2026 with
AS-SurgaMountainOverwatchTAC.npj, exactly 32).  Source for the count: the engine
copies the name into a fixed 32-byte field (Game_ApplySessionSettingsToGlobals
@0x551500, Kong.c L316034-316037; Jointops_64Hz/vault/Systems/Entity Limits.md
L43-51).  Rescan Maps had the only check; every route that can put a map on the
server now asks this module:

- the command builder (admin_commands._validate_mission_filename), so MISSION ADD
  from any tab, the phone, the chat and the Console's raw line is refused there;
- SETNEXT / switch of a rotation row whose name is too long (a game.cfg row);
- the Missions tab (Add, Add All, Load, phone load, Edit Order, Import), chat
  !map / !setnext, players' !vote <map> and the Map Voting pool / winner, each
  with its own plain-English refusal before anything is sent.
"""

from __future__ import annotations

import re
from typing import Iterable

MAX_FILE_NAME = 31


def _name(value) -> str:
    """A file name from a str or any entry with a ``filename``."""
    if isinstance(value, str):
        return value.strip()
    return str(getattr(value, "filename", "") or "").strip()


def too_long(value) -> bool:
    """True when this map file name would crash the server (32+ characters)."""
    return len(_name(value)) > MAX_FILE_NAME


def long_names(values: Iterable) -> list[str]:
    """The too-long names among ``values``, in their order, each once."""
    seen, out = set(), []
    for value in values or ():
        name = _name(value)
        key = name.casefold()
        if name and len(name) > MAX_FILE_NAME and key not in seen:
            seen.add(key)
            out.append(name)
    return out


def why(name) -> str:
    """The owner's one-sentence reason (Missions tab, Console, logs)."""
    name = _name(name)
    return (f"'{name}' is {len(name)} characters long. A map file name over "
            f"{MAX_FILE_NAME} characters (counting .bms / .npj / .npz) crashes the server "
            f"when the map loads. Rename the file to {MAX_FILE_NAME} characters or fewer "
            "(then Rescan Maps or restart the server).")


def why_list(names: Iterable) -> str:
    """The owner's reason for several names at once."""
    names = [_name(n) for n in names or () if _name(n)]
    if not names:
        return ""
    if len(names) == 1:
        return why(names[0])
    shown = ", ".join(names[:12]) + (f" and {len(names) - 12} more" if len(names) > 12 else "")
    return (f"{len(names)} maps have a file name over {MAX_FILE_NAME} characters and were "
            f"left out: {shown}. A name that long crashes the server when the map loads. "
            f"Rename the files to {MAX_FILE_NAME} characters or fewer.")


CHAT_REFUSAL = "Map file name too long: it would crash the server."   # 50 chars
# Round 2 N1: !next / !skip when the NEXT row in the rotation is too long.
NEXT_REFUSAL = "Next map's file name too long: it would crash the server."   # 57 chars


_COOP_FILE = re.compile(r"^CP\d", re.IGNORECASE)          # stock co-op: CP01..CP19.BMS
_TRAINING_FILE = re.compile(r"^\d\dTR", re.IGNORECASE)   # stock training: 00TRA..09TR.BMS
_COOP_WORD = re.compile(r"co-?op", re.IGNORECASE)


def looks_coop_or_training(filename, title: str = "") -> bool:
    """A GUESS from the names (unverified): the admin port never says a
    map's game mode before it loads, and the server's memory only has the
    mode of the map being played (coop_guard).  The stock co-op files are
    CP01-CP19 ('Operation: ...'), the training files 00TRA-09TR ('Training:
    ...'); custom co-op maps usually say 'co-op' / 'coop' in the file or
    title (live server's map list, 2026-12-15).  Used to keep players' !vote
    off co-op and training maps."""
    name = _name(filename)
    title = str(title or "").strip()
    if _COOP_FILE.match(name) or _TRAINING_FILE.match(name):
        return True
    if "training" in name.casefold():
        return True
    if title.casefold().startswith(("operation:", "training:")):
        return True
    return bool(_COOP_WORD.search(name) or _COOP_WORD.search(title))


__all__ = ["MAX_FILE_NAME", "too_long", "long_names", "why", "why_list", "CHAT_REFUSAL",
           "NEXT_REFUSAL",
           "looks_coop_or_training"]
