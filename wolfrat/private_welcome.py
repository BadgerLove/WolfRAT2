"""The private welcome: lines only the player who joined sees (Dale, 2026-11-21).

Rebuilt on the private-line helper that already carries !mycmd and the rank-up
sound (rank_tone.py: one line to one player's slot). The old version wrote two
lines into the server's script (server.wac): 63 characters each, and a change
only showed at the next map. Now each line holds what one helper line carries
to the player (118 characters, colour codes included, the same limit as
!mycmd), up to three lines (the chat shows three), and a change is live for the
next player who joins: no script, no map change. It needs WolfRAT running on
the same PC as the server, like the helper itself.

A player is welcomed once per visit: a name that turns up in the 5 s player
list and was not in it during the last REVISIT_SECONDS. The first list after
WolfRAT starts only learns who is already playing, so a restart of WolfRAT
does not welcome everyone again. No Qt here.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from wolfrat import mycmd, safe_store, server_wac, wire_text

LINE_LIMIT = mycmd.LINE_LIMIT      # 118: one helper line, colour codes included
# What the server script's fixed copy can carry while the helper is not in the
# server (whisper.py, 2026-12-16): a ptext line, colour codes included.
SCRIPT_LIMIT = server_wac.WAC_STRING_MAX
MAX_LINES = 3                      # the chat shows three; a 4th only in J history
NAME_ROOM = 16                     # JO names are up to 16 characters ("%-16s")
MIN_SECONDS, MAX_SECONDS, DEFAULT_SECONDS = 5, 300, 30
REVISIT_SECONDS = 600              # back within 10 minutes = the same visit
# After WolfRAT starts (or switches server) the lists of the first 30 s are
# 'already here': a list taken while players are still loading back after a
# map change is short, and the rest would all look new (review 2026-12-15,
# 09 #7 / #12).
JOIN_WARMUP_SECONDS = 30
PLACEHOLDER = "{player}"

FIRST_LINE_HINT = "<c40c0ff>Welcome<co> to the server, {player}!"
SECOND_LINE_HINT = "<cffff00>Commands:<co> !stats !rank !mycmd !vote mapname !skip"


@dataclass
class Settings:
    enabled: bool = False
    lines: list = field(default_factory=lambda: ["", "", ""])
    seconds: int = DEFAULT_SECONDS
    imported: bool = False         # the old script welcome has been read in once

    def used_lines(self) -> list:
        return [line.strip() for line in self.lines[:MAX_LINES] if line.strip()]


LABEL = "Private welcome settings (wolfrat_private_welcome.json)"


def load(path) -> Optional[Settings]:
    """The saved settings, or None if there are none yet.

    safe_store (review-1215 17-core pattern 1): a damaged file is kept aside
    and the owner told; a file holding null / a list no longer stops WolfRAT
    opening; one wrong value falls back to its own default."""
    got = safe_store.load(path, label=LABEL)
    if got.status == safe_store.MISSING:
        return None
    data = got.data if isinstance(got.data, dict) else {}
    if got.status != safe_store.OK:
        # Not first use: the old script welcome was dealt with long ago, so
        # nothing is taken out of server.wac again.
        data = dict(data, imported=True)
    lines = [str(line) for line in safe_store.str_list(data.get("lines"))][:MAX_LINES]
    lines += [""] * (MAX_LINES - len(lines))
    seconds = safe_store.pick(data, "seconds", DEFAULT_SECONDS, int,
                              lo=MIN_SECONDS, hi=MAX_SECONDS, label=LABEL)
    return Settings(safe_store.pick(data, "enabled", False, bool, label=LABEL), lines, seconds,
                    safe_store.pick(data, "imported", False, bool, label=LABEL))


def save(path, settings: Settings) -> None:
    data = {"enabled": settings.enabled, "lines": list(settings.lines[:MAX_LINES]),
            "seconds": settings.seconds, "imported": settings.imported}
    if not safe_store.save(path, data, label=LABEL):
        raise OSError("the file could not be written; the log says why")

def line_problem(line: str) -> Optional[str]:
    """Why a line can't go out as typed, or None (blank lines are skipped)."""
    # Characters the game has no letter for are made plain as the line is
    # sent (wire_text, review 2026-12-15), so they no longer stop a line; the
    # panel says what they become (wire_text.problem).
    text = wire_text.fold(line.strip())
    if not text:
        return None
    room = len(text.replace(PLACEHOLDER, "x" * NAME_ROOM))
    if room > LINE_LIMIT:
        named = " with a 16-letter name" if PLACEHOLDER in text else ""
        return f"Too long: {room} of {LINE_LIMIT} characters{named}, colour codes count."
    return None


def script_lines(settings: Optional[Settings]) -> tuple:
    """The welcome as the server script's fixed copy carries it while the
    helper is not in the server (whisper.py, 2026-12-16): coloured and folded
    like a helper line, or () when it can't be carried (off, empty, a
    {player} name, or a line the script cannot hold)."""
    from wolfrat import chat_out, whisper
    if settings is None or not settings.enabled:
        return ()
    used = settings.used_lines()
    if not used or any(PLACEHOLDER in line for line in used):
        return ()
    lines = tuple(wire_text.fold(chat_out.coloured(line, chat_out.WELCOME)) for line in used)
    return () if whisper.entry_problem(lines) else lines


def render(line: str, name: str) -> str:
    """The line as one player gets it: their name in, cut to one helper line."""
    return line.strip().replace(PLACEHOLDER, name)[:LINE_LIMIT]


def old_script_lines(server_dir) -> Optional[list]:
    """The lines of the old script welcome in server.wac, codes and all, or None."""
    if not server_dir:
        return None
    try:
        old = server_wac.read_welcome(server_dir)
    except server_wac.ServerWacError:
        return None
    if old is None:
        return None
    lines = [server_wac.compose(old.text, old.colour)]
    if old.text2:
        lines.append(server_wac.compose(old.text2, old.colour2))
    return lines


class JoinWatch:
    """Who just joined, from the player list WolfRAT reads every 5 s."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 revisit: float = REVISIT_SECONDS, warmup: float = 0.0):
        self._clock = clock
        self._revisit = revisit
        self._warmup = warmup
        self._last_seen: dict = {}
        self._learned = False
        self._learn_until: Optional[float] = None

    def reset(self) -> None:
        """Another server: start again as if WolfRAT had just started."""
        self._last_seen.clear()
        self._learned = False
        self._learn_until = None

    def learning(self) -> bool:
        """Still in the 'already here' time after a start / reset."""
        if not self._learned:
            return True
        return self._learn_until is not None and self._clock() < self._learn_until

    def update(self, names: Iterable[str]) -> list:
        now = self._clock()
        present = [name for name in names if name]
        if not self._learned or (self._learn_until is not None and now < self._learn_until):
            # The first list(s) after WolfRAT starts: these were already playing.
            if not self._learned:
                self._learned = True
                self._learn_until = now + self._warmup if self._warmup > 0 else None
            for name in present:
                self._last_seen[name] = now
            return []
        joined = []
        for name in present:
            last = self._last_seen.get(name)
            if last is None or now - last > self._revisit:
                joined.append(name)
            self._last_seen[name] = now
        return joined
