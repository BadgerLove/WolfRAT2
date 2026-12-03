"""No player map vote or skip vote at the end of a map (Dale, 2026-12-03).

Players were starting ``!vote <map>`` / ``!skip`` in the last seconds of a map
and on the scoreboard.  A vote runs 60 s, WolfRAT reads chat every few seconds
and the switch itself takes a moment, so a vote that passes then lands while the
map is already ending.  Dale: "starting any vote at the end of a match is not
allowed. They have to wait" - 3 minutes.

Only the players' votes are stopped.  ``!yes`` on a vote already running still
counts (it started in time), and every admin route (``!map``, ``!startvote``,
the Missions tab, Web Admin) is untouched.

The time left is the server's game time in whole minutes (the reading the
Missions tab's feed guard uses, ``sky_minutes_left``): None when unknown, stale
or untimed (a co-op map), and then nothing is stopped.  The round being over
(the server's round-over latch, map_weapons.ROUND_OVER_FLAG, WolfRAT on the
server's PC) stops it too, whatever the clock says.
"""

from __future__ import annotations

from typing import Optional

MINUTES = 3                       # no player vote with less than this left on the map

CHAT_LINE = "Too late to vote - map ends soon. Wait for the next map."
PHONE_LINE = (f"Too late for a vote: less than {MINUTES} minutes are left on this map "
              "(or the round is over). Wait for the next map.")


def too_late(minutes_left: Optional[int], round_over: Optional[bool]) -> bool:
    """True when a player may not start a map vote or a skip vote now."""
    if round_over:
        return True
    if minutes_left is None:
        return False
    return minutes_left < MINUTES


__all__ = ["MINUTES", "CHAT_LINE", "PHONE_LINE", "too_late"]
