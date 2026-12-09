"""Shorter end-of-map scoreboard (Dale, 2026-12-09).

When a map ends the server shows the scoreboard for a fixed 2790 server ticks
before it loads the next map.  Dale: "a lot of people leave because it just
hangs there for a while".  There is no server setting for it.

Engine (sources, checked on the live server exe sha 19850323 on 2026-12-09):
- ``Server_ProcessRoundEnd`` @0x5164F0 sets the round-over latch 0x24C1928 and
  ``g_EndRoundLingerTimer`` 0xC8D820 = 2790 (``mov [0xC8D820], 2790`` at
  0x5166C4, kong.c line 266085).
- ``Server_TickUpdate`` takes one off it each server tick and loads the next map
  at 0 (kong.c line 272214).
- The server ticks 62.5 times a second (measured: g_ServerFrameClock 0xC86FB0,
  3 x 10 s), so 2790 ticks = 44.6 s.  ``MISSION CYCLE`` uses 620 (9.9 s).

What this does: while the round-over latch is up, if the timer is still above
the admin's choice, write the choice into it.  It only ever SHORTENS the wait
(a value at or below the choice, e.g. a MISSION CYCLE's 620, is left alone), it
writes at most once per round, and only on the exe whose code bytes match.
"""

from __future__ import annotations

import struct
from typing import Callable, Optional

ROUND_OVER_FLAG = 0x024C1928          # set by Server_ProcessRoundEnd, cleared at Game_StartMission
LINGER_TIMER = 0x00C8D820             # g_EndRoundLingerTimer, server ticks left on the scoreboard
STOCK_TICKS = 2790                    # Server_ProcessRoundEnd's value
TICKS_PER_SECOND = 62.5               # measured on the live server 2026-12-09

# mov dword ptr [0xC8D820], 2790 - checked before anything is written
CODE_VA = 0x005166C4
CODE_BYTES = b"\xc7\x05" + struct.pack("<I", LINGER_TIMER) + struct.pack("<I", STOCK_TICKS)

MIN_SECONDS = 10
MAX_SECONDS = 44                      # 44.6 s is the stock wait
DEFAULT_SECONDS = 15
STOCK_SECONDS = STOCK_TICKS / TICKS_PER_SECOND

FEATURE = "Shorter end-of-map scoreboard"


def seconds_to_ticks(seconds: int) -> int:
    return int(round(seconds * TICKS_PER_SECOND))


def ticks_to_seconds(ticks: int) -> float:
    return ticks / TICKS_PER_SECOND


class ScoreboardTimer:
    """Called a few times a second with the server's memory handle."""

    def __init__(self, log: Callable[[str], None] = lambda _t: None,
                 skip: Callable[[str], bool] = lambda _f: False) -> None:
        self.enabled = False
        self.seconds = DEFAULT_SECONDS
        self._log = log
        self._skip = skip
        self._code_ok: Optional[bool] = None   # per server handle
        self._memory_id = None
        self._done_this_round = False
        self.last = "Not seen a map end yet."

    def forget_server(self) -> None:
        self._code_ok = None
        self._memory_id = None
        self._done_this_round = False

    @staticmethod
    def _dword(mem, address: int) -> int:
        return struct.unpack("<i", mem.read(address, 4))[0]

    def _check_code(self, mem) -> bool:
        if self._code_ok is None:
            try:
                self._code_ok = mem.read(CODE_VA, len(CODE_BYTES)) == CODE_BYTES
            except Exception:
                return False
            if not self._code_ok:
                self.last = "Off: this server's Jointops.exe is not the one this was checked on."
                self._log("server exe does not match (end-of-map timer code not found): left alone")
        return bool(self._code_ok)

    def tick(self, mem, writable: bool) -> None:
        if mem is None:
            self.forget_server()
            return
        if id(mem) != self._memory_id:
            self.forget_server()
            self._memory_id = id(mem)
        if not self.enabled:
            return
        over = self._dword(mem, ROUND_OVER_FLAG)
        if not over:
            self._done_this_round = False
            return
        if self._done_this_round:
            return
        left = self._dword(mem, LINGER_TIMER)
        if left <= 0:
            return                        # not set yet (the latch goes up after the timer, kong.c 266179)
        target = seconds_to_ticks(self.seconds)
        if left <= target or left > STOCK_TICKS:
            # already short enough (MISSION CYCLE, or nearly done), or not a value we know
            self._done_this_round = True
            return
        if not writable or not self._check_code(mem):
            return
        if self._skip(FEATURE):
            return
        mem.write(LINGER_TIMER, struct.pack("<i", target))
        self._done_this_round = True
        self.last = (f"Last map end: scoreboard cut to {self.seconds} s "
                     f"({ticks_to_seconds(left):.1f} s were left).")
        self._log(f"scoreboard cut to {self.seconds} s ({ticks_to_seconds(left):.1f} s were left)")


def status_text(timer: ScoreboardTimer, connected: bool) -> str:
    if not timer.enabled:
        return f"Off: the game's own wait ({STOCK_SECONDS:.0f} s) is used."
    if not connected:
        return "Waiting: needs WolfRAT on the same PC as the server."
    return timer.last


__all__ = ["ScoreboardTimer", "status_text", "seconds_to_ticks", "ticks_to_seconds",
           "ROUND_OVER_FLAG", "LINGER_TIMER", "STOCK_TICKS", "CODE_VA", "CODE_BYTES",
           "MIN_SECONDS", "MAX_SECONDS", "DEFAULT_SECONDS", "FEATURE"]
