"""What Keep stats has written back into the server, for the match records (Dale 2026-12-22).

Keep stats (keep_stats.py) adds a player's old numbers to their slot after a side change, a
rejoin or a hung copy.  The match records (mmr_core.py) count what a slot gained between two
looks, on their own thread, so without being told they counted those numbers a second time:
6 kills, a side change and 2 more kills were stored as 6 and 8.

So Keep stats leaves a note of every write, and the records read the notes with each look.
Two threads, no lock: the window never waits for the records.  ``stamp`` goes up when a write
starts and again when it is done, so it is odd while one is going on.  A look at the server
during which the stamp was odd or moved may have seen half of it: that look is thrown away and
taken again (mmr_collector.step).  A look that is kept has seen exactly the writes whose notes
``take`` hands over with it.
"""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass

KEPT = 1024        # notes nobody has read yet (match records off): the oldest go first


@dataclass(frozen=True)
class PutBack:
    """One write.  Slots are named as the match records name them: 'slot:join tick'."""
    target: str              # the slot the numbers were added to
    source: str              # the slot they were earned in (the same one after a side change)
    before: tuple            # the target's counters just before the write
    kept: tuple              # the counters that were added
    kept_hill: int = 0       # the hill score that was added (none on a side change: the game keeps it)


class PutBackNotes:
    def __init__(self) -> None:
        self._stamp = 0
        self._notes: deque = deque(maxlen=KEPT)

    @property
    def stamp(self) -> int:
        return self._stamp

    @contextmanager
    def writing(self):
        """Around every write.  A write that fails raises before ``add``, so it leaves no note."""
        self._stamp += 1
        try:
            yield
        finally:
            self._stamp += 1

    def add(self, note: PutBack) -> None:
        self._notes.append((self._stamp, note))

    def steady_since(self, stamp: int) -> bool:
        """True when nothing was being written at ``stamp`` and nothing has been since."""
        return stamp % 2 == 0 and self._stamp == stamp

    def take(self, stamp: int) -> list:
        """The notes of every write finished by ``stamp``, oldest first.  Each is given once."""
        out = []
        while self._notes and self._notes[0][0] < stamp:
            out.append(self._notes.popleft()[1])
        return out


__all__ = ["PutBack", "PutBackNotes"]
