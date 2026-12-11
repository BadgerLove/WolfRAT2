"""The player rating (MMR), worked out from the match records (Dale 2026-12-11: "Ok let's go
for that").

**What it is.**  Every kill in wolfrat_matches.db is a duel the killer won.  All the duels are
fitted together (a Bradley-Terry fit: a player's strength is whatever best explains who they
beat and who beat them, so beating strong players counts for more than beating weak ones).
Every player is also given PRIOR wins and PRIOR losses against a made-up average player, so
somebody with a handful of duels stays near the middle instead of jumping to the top.

The scale is the chess one: 1000 is the average player, and a player 100 points above another
is expected to win about 64 of 100 duels between them.

**Why this one.**  Tested on our own server's records on 2026-12-11 (18,841 duels, each rating
frozen at the start of a round and asked who wins that round's duels;
tmp/mmr-wr/rating_eval.py): this fit called 59.1 % right, K/D alone 58.9 %, a plain running
Elo 57.6 %, a coin 50 %.  Its real gain is that it is steady: the running Elo was still about
60 points out after 200 duels.  PRIOR 5, 15 and 30 gave the same result to three places; 15 is
used.  Leaving out kills on players who had been alive under 3 s changed nothing.

**NEW.**  Under MIN_DUELS duels (about a player's first hour here) the number is not shown:
the text is "NEW".  The same idea as the "provisional" ratings other games use: the number is
there, but not sure enough to show or to rank by.

Not in it yet (the next steps, see the vault page Systems/Match Records.md): round wins, one
rating for a player's linked names, a rating that can drift as a player gets better.

No Windows calls and no Qt here, so it is tested on its own.
"""

from __future__ import annotations

import math
import time
from typing import Mapping, Optional

PRIOR = 15.0            # made-up wins AND losses against the average player
MIN_DUELS = 100         # fewer duels than this = "NEW"
AVERAGE = 1000.0
SCALE = 400.0           # points for ten times the strength (the chess scale)
# When a fit stops.  Measured on our server's records on 2026-12-11 (88 names, 1,270 pairs): 60
# passes from cold were still 10 points out, 200 passes 0.3, and stopping at 1e-6 a pass is 0.01
# points out after about 0.1 s.  So: run until nobody moves, with a time limit for a very large
# database (the next fit starts where this one stopped).
MAX_PASSES = 5000
CLOSE_ENOUGH = 1e-6     # a pass that moves nobody by more than this (in log strength) ends the fit
BUDGET_SECONDS = 5.0
NEW_TEXT = "NEW"
# For balancing, a player who is not proven yet counts this much below their number, less with
# every duel, nothing at MIN_DUELS (other games balance on 'skill minus how unsure we are').  On
# our records (47 team rounds, 2026-12-11) calling winners went from 38 right at 0 to 40 at 50.
NEW_MARGIN = 50.0

DUELS_SQL = ("SELECT killer_lower, victim_lower, COUNT(*) FROM kills"
             " WHERE how = 'kill' AND killer_lower <> '' AND victim_lower <> ''"
             " AND killer_lower <> victim_lower GROUP BY killer_lower, victim_lower")


def load_duels(db) -> dict:
    """{(killer, victim): how many times} from the match records (names in lower case)."""
    return {(killer, victim): int(count) for killer, victim, count in db.execute(DUELS_SQL)}


def fit(duels: Mapping, start: Optional[Mapping] = None, prior: float = PRIOR,
        max_passes: int = MAX_PASSES, budget: float = BUDGET_SECONDS) -> tuple:
    """({name: strength}, {name: duels}) for ``duels`` = {(winner, loser): count}.

    Strength 1.0 is the average player; ``points()`` turns it into the number shown.
    ``start`` (the strengths of the last fit) makes the next fit a few passes long."""
    wins: dict = {}
    count: dict = {}
    met: dict = {}
    for (winner, loser), n in duels.items():
        if n <= 0 or winner == loser:
            continue
        wins[winner] = wins.get(winner, 0) + n
        wins.setdefault(loser, 0)
        for a, b in ((winner, loser), (loser, winner)):
            count[a] = count.get(a, 0) + n
            row = met.setdefault(a, {})
            row[b] = row.get(b, 0) + n
    strength = {name: float((start or {}).get(name) or 1.0) for name in wins}
    stop_at = time.perf_counter() + budget
    for _ in range(max_passes):
        moved = 0.0
        for name, others in met.items():
            mine = strength[name]
            against = 2.0 * prior / (mine + 1.0)
            for other, n in others.items():
                against += n / (mine + strength[other])
            new = (wins[name] + prior) / against
            moved = max(moved, abs(math.log(new / mine)))
            strength[name] = new
        if moved < CLOSE_ENOUGH or time.perf_counter() > stop_at:
            break
    return strength, count


def points(strength: float) -> int:
    return int(round(AVERAGE + SCALE * math.log10(strength)))


def win_chance(mine: float, theirs: float) -> float:
    """How likely a player rated ``mine`` is to win a duel against one rated ``theirs``."""
    return 1.0 / (1.0 + 10 ** ((theirs - mine) / SCALE))


class Ratings:
    """One finished fit.  Never changed after it is made, so any thread may read it."""

    def __init__(self, strength: Optional[Mapping] = None, duels: Optional[Mapping] = None,
                 min_duels: int = MIN_DUELS) -> None:
        self._strength = dict(strength or {})
        self._duels = dict(duels or {})
        self._min = min_duels
        self._points = {name: points(value) for name, value in self._strength.items()}

    @classmethod
    def from_db(cls, db, before: Optional["Ratings"] = None) -> "Ratings":
        strength, duels = fit(load_duels(db), start=before._strength if before is not None else None)
        return cls(strength, duels)

    @staticmethod
    def key(name: str) -> str:
        return str(name).lower()            # mmr_core's key (name_lower)

    def duels(self, name: str) -> int:
        return self._duels.get(self.key(name), 0)

    def rated(self, name: str) -> bool:
        """True when the player has enough duels for the number to be shown."""
        return self.duels(name) >= self._min

    def value(self, name: str) -> Optional[int]:
        """The number, or None while the player is NEW."""
        return self._points.get(self.key(name)) if self.rated(name) else None

    def raw(self, name: str) -> int:
        """The number even for a NEW player (1000 for somebody never seen): for balancing
        later, never for showing."""
        return self._points.get(self.key(name), int(AVERAGE))

    def balance(self, name: str) -> float:
        """The rating the team balance uses: ``raw`` less NEW_MARGIN for somebody never seen,
        less of it with every duel, none of it from MIN_DUELS on."""
        unsure = max(0.0, 1.0 - self.duels(name) / float(self._min)) if self._min > 0 else 0.0
        return self.raw(name) - NEW_MARGIN * unsure

    def text(self, name: str) -> str:
        value = self.value(name)
        return NEW_TEXT if value is None else str(value)

    def known(self) -> int:
        """How many players have a number that is shown."""
        return sum(1 for name in self._duels if self._duels[name] >= self._min)

    def table(self) -> list:
        """[(points, name_lower, duels)] for the rated players, best first."""
        return sorted(((self._points[name], name, n) for name, n in self._duels.items() if n >= self._min),
                      key=lambda row: (-row[0], row[1]))


__all__ = ["Ratings", "fit", "points", "win_chance", "load_duels", "PRIOR", "MIN_DUELS", "NEW_TEXT",
           "NEW_MARGIN"]
