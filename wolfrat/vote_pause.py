"""The 15-minute pause on players' !vote <map> and !skip (Dale, 2026-12-15).

Dale's decision for the review of 2026-12-15 replaces his 2026-09-21 'no
cooldown for !vote': after a FAILED vote (not enough !yes in time) the same
15-minute pause as after a passed skip, server-wide (one pause for everybody on
that server, not per player), and the pause survives a WolfRAT restart.

- A FAILED vote of either kind (the 60 s ran out without enough !yes) pauses
  BOTH !vote and !skip for 15 minutes: one shared pause (Dale 2026-12-16,
  'Yes, let's share the cooldown together').  ``failed()`` does that.
- A skip vote that PASSED pauses !skip only (as it always has).
- A passed !vote, a vote cancelled by a map change and one stopped for
  Manual mode pause nothing.

Kept per server (``host:port``, as Manual mode keys its answers) in
``wolfrat_vote_pause.json`` through safe_store (damaged file kept aside, the
owner told, written by swap).  Old pauses are dropped when the file is saved.
"""

from __future__ import annotations

import time
from typing import Callable

from wolfrat import safe_store

PAUSE_SECONDS = 15 * 60
KINDS = ("vote", "skip")
LABEL = "Player vote pauses (wolfrat_vote_pause.json)"


class VotePause:
    def __init__(self, path, clock: Callable[[], float] = time.time):
        self.path = str(path)
        self.clock = clock
        data = safe_store.load_data(self.path, label=LABEL)
        self._until: dict[str, dict[str, float]] = {}
        for server, kinds in (data or {}).items():
            if not isinstance(kinds, dict):
                continue
            clean = {}
            for kind in KINDS:
                value = kinds.get(kind)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    clean[kind] = float(value)
            if clean:
                self._until[str(server)] = clean

    def until(self, server: str, kind: str) -> float:
        return float(self._until.get(str(server or ""), {}).get(kind, 0.0))

    def left(self, server: str, kind: str) -> int:
        """Whole seconds of pause left (0 = none)."""
        return max(0, int(self.until(server, kind) - self.clock()))

    def set_until(self, server: str, kind: str, until: float) -> None:
        if kind not in KINDS:
            raise ValueError(kind)
        self._until.setdefault(str(server or ""), {})[kind] = float(until or 0)
        self._save()

    def start(self, server: str, kind: str, seconds: int = PAUSE_SECONDS) -> None:
        self.set_until(server, kind, self.clock() + seconds)

    def failed(self, server: str, seconds: int = PAUSE_SECONDS) -> None:
        """A !vote or a !skip ran out without enough votes: pause BOTH, in one
        write.  A pause already running longer is never shortened."""
        key = str(server or "")
        until = self.clock() + seconds
        kinds = self._until.setdefault(key, {})
        for kind in KINDS:
            kinds[kind] = max(float(kinds.get(kind, 0.0)), until)
        self._save()

    def _save(self) -> bool:
        now = self.clock()
        live = {}
        for server, kinds in self._until.items():
            keep = {k: v for k, v in kinds.items() if v > now}
            if keep:
                live[server] = keep
        self._until = {s: dict(k) for s, k in live.items()}
        return safe_store.save(self.path, live, label=LABEL)


def wait_text(seconds: int) -> str:
    """'12m 5s' for a refusal line."""
    seconds = max(0, int(seconds))
    return f"{seconds // 60}m {seconds % 60}s"


__all__ = ["VotePause", "PAUSE_SECONDS", "KINDS", "wait_text"]
