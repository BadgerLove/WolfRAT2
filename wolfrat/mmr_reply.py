"""!mmr: a player asks for their own rating (Dale 2026-12-11: "Let them use MMR command";
2026-12-12: "ok build it, send it privately").

One line, to that player only, through the same helper as !mycmd (rank_tone.py: one line to one
slot, no sound), so nobody else sees the number.  In colour, never plain white.  The helper's
lines skip the admin chat path's 59 cut, so the limit is the client's line (mycmd.LINE_LIMIT).

* rated:  "Your MMR: 1099 (combat 1108, team play -9) - 5th of 35 rated players"
  The bracket is there whenever team play is on, "team play +0" included (Dale 2026-12-13: with
  his team play at 0 the bracket vanished and the line looked broken).
* NEW:    "Your MMR: NEW - 68 of 100 duels fought. Your number shows at 100."

Linked names share one rating, so a player sees the same answer on any of their names.
It only ever answers about the player who typed it.  No Qt here.
"""

from __future__ import annotations

from wolfrat.mycmd import LINE_LIMIT

COOLDOWN = 10                 # seconds between one player's answers
HEADING = "ffff00"            # yellow
NUMBER = "00ff00"             # green
NEW = "ff8000"                # orange
PARTS = "40c0ff"              # light blue
QUIET = "c0c0c0"              # light grey


def _c(colour: str, text: str) -> str:
    return f"<c{colour}>{text}"


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return str(n) + {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def parts_text(ratings, name: str):
    """"combat 1106, team play +0": shown whenever the ratings carry a team play part at all (team play
    switched on), even when this player's part is 0.  None when team play is off."""
    if not getattr(ratings, "_team", None):
        return None
    return "combat %d, team play %+d" % (ratings.combat(name), ratings.team(name))


def reply(ratings, name: str, limit: int = LINE_LIMIT) -> list:
    """The line(s) for ``name``.  ``ratings`` = mmr_rating.Ratings (the last fit)."""
    value = ratings.value(name)
    if value is None:
        need = ratings.min_duels
        have = min(ratings.duels(name), need)
        line = (_c(HEADING, "Your MMR: ") + _c(NEW, "NEW ")
                + _c(QUIET, f"- {have} of {need} duels fought. Your number shows at {need}."))
        return [line[:limit]]
    head = _c(HEADING, "Your MMR: ") + _c(NUMBER, str(value))
    parts = parts_text(ratings, name)
    middle = _c(PARTS, f" ({parts})") if parts else ""
    place = ratings.place(name)
    tail = _c(QUIET, f" - {ordinal(place[0])} of {place[1]} rated players") if place else ""
    for line in (head + middle + tail, head + tail, head):
        if len(line) <= limit:
            return [line]
    return [head[:limit]]


__all__ = ["reply", "ordinal", "COOLDOWN"]
