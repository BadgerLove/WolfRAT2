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

**Rounds left out (Dale 2026-12-15, the same rule as the global hub, game_modes.py).**
Deathmatch, co-op, Redneck Christmas (a knife map that was 23 % of every kill on our server:
31 % by knife, 7.7 m apart on average), kills on or by AI and kills outside a round never
count; every other game type does.  No tick box changes that.

**Maps left out.**  The owner can leave further maps out of the rating
(``load_duels(maps_out)``), by file name with or without its ending.

**Team play.**  Revives and zone captures are a second, limited part of the number
(mmr_teamplay.py): ``value`` = the duel fit (``combat``) + ``team``.

**Linked names.**  A player's names are rated as one (mmr_alts.py says which names belong
together): every name's duels are counted for the group's main name, and every name shows the
group's rating.  So a new account has its player's rating at once, not an hour as NEW.

Not in it yet (the next steps, see the vault page Systems/Match Records.md): round wins, a
rating that can drift as a player gets better.

No Windows calls and no Qt here, so it is tested on its own.
"""

from __future__ import annotations

import math
import time
from typing import Mapping, Optional

from wolfrat import game_modes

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

# Which rounds' kills are duels: Dale's rule for the local MMR (2026-12-15, the same as the hub):
# deathmatch, co-op, Redneck Christmas, kills on or by AI and kills outside a round are left
# out, everything else counts (game_modes.MMR_ROUND_SQL).  That SQL holds a literal '%' (a
# LIKE), so it is joined on, never pushed through '%' formatting.
# The rounds are picked first (a few hundred rows), then the kills in them: 0.03 s on our records
# of 2026-12-15 against 0.15 s for a join that tests every kill's round.
DUELS_HEAD = ("SELECT k.killer_lower, k.victim_lower, COUNT(*) FROM kills k"
              " WHERE k.how = 'kill' AND k.killer_lower <> '' AND k.victim_lower <> ''"
              " AND k.killer_lower <> k.victim_lower"
              " AND k.round_id IN (SELECT r.id FROM rounds r WHERE " + game_modes.MMR_ROUND_SQL)
DUELS_TAIL = ") GROUP BY k.killer_lower, k.victim_lower"
DUELS_SQL = DUELS_HEAD.replace("%", "%%") + "%s" + DUELS_TAIL     # 'DUELS_SQL % clause', for older callers


def _bare(name: str) -> str:
    """A map name in lower case without its file ending (.npj / .bms / .npz)."""
    low = str(name).strip().lower()
    for end in (".npj", ".bms", ".npz"):
        if low.endswith(end):
            return low[:-len(end)]
    return low


def maps_clause(maps_out, column: str = "r.mission", db=None) -> tuple:
    """(SQL, values) that leaves out the rounds played on ``maps_out`` (map file names in any
    case, with or without the file ending).  A kill between rounds has no map and is kept.

    With ``db`` the names are matched in Python against the maps in the records (so a name
    with an accented capital matches: SQLite's LOWER only knows A-Z) and the SQL lists the
    exact names found; without it, SQLite's LOWER is used as before."""
    maps = sorted({str(name).lower() for name in maps_out or () if str(name).strip()})
    if not maps:
        return "", []
    if db is not None:
        wanted = {_bare(name) for name in maps}
        exact = sorted({mission for (mission,) in db.execute("SELECT DISTINCT mission FROM rounds")
                        if mission and _bare(mission) in wanted})
        if not exact:
            return "", []
        marks = ",".join("?" * len(exact))
        return " AND (%s IS NULL OR %s NOT IN (%s))" % (column, column, marks), exact
    marks = ",".join("?" * len(maps))
    return " AND (%s IS NULL OR LOWER(%s) NOT IN (%s))" % (column, column, marks), maps


def load_duels(db, maps_out=()) -> dict:
    """{(killer, victim): how many times} from the match records (names in lower case): the
    rounds that count for the MMR (game_modes), without the maps the owner has left out of the
    rating (a knife map, say)."""
    clause, values = maps_clause(maps_out, db=db)
    sql = DUELS_HEAD + clause + DUELS_TAIL
    return {(killer, victim): int(count) for killer, victim, count in db.execute(sql, values)}


def duel_counts(duels: Mapping) -> dict:
    """{name: duels fought} for ``duels`` = {(winner, loser): count}."""
    out: dict = {}
    for (winner, loser), n in duels.items():
        if n > 0 and winner != loser:
            out[winner] = out.get(winner, 0) + n
            out[loser] = out.get(loser, 0) + n
    return out


def group_duels(duels: Mapping, main: Optional[Mapping]) -> dict:
    """``duels`` with every name replaced by its player's main name (``main``: name -> main
    name, names not in it stand for themselves).  A duel between two names of one player
    cannot be: it is dropped."""
    if not main:
        return dict(duels)
    out: dict = {}
    for (winner, loser), n in duels.items():
        winner, loser = main.get(winner, winner), main.get(loser, loser)
        if winner != loser:
            out[(winner, loser)] = out.get((winner, loser), 0) + n
    return out


def fit(duels: Mapping, start: Optional[Mapping] = None, prior: float = PRIOR,
        max_passes: int = MAX_PASSES, budget: float = BUDGET_SECONDS, info: Optional[dict] = None) -> tuple:
    """({name: strength}, {name: duels}) for ``duels`` = {(winner, loser): count}.

    Strength 1.0 is the average player; ``points()`` turns it into the number shown.
    ``start`` (the strengths of the last fit) makes the next fit a few passes long.
    ``info`` (a dict), when given, is told ``settled``: False when the fit stopped on its
    time or pass limit before the numbers stood still (the next fit carries on from here)."""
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
    settled = not met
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
        if moved < CLOSE_ENOUGH:
            settled = True
            break
        if time.perf_counter() > stop_at:
            break
    if info is not None:
        info["settled"] = settled
    return strength, count


def points(strength: float) -> int:
    """The number shown for a strength; never below 0 (a player who has lost 100,000 duels to
    one opponent would otherwise show a minus number)."""
    return max(0, int(round(AVERAGE + SCALE * math.log10(strength))))


def win_chance(mine: float, theirs: float) -> float:
    """How likely a player rated ``mine`` is to win a duel against one rated ``theirs``."""
    return 1.0 / (1.0 + 10 ** ((theirs - mine) / SCALE))


class Ratings:
    """One finished fit.  Never changed after it is made, so any thread may read it."""

    def __init__(self, strength: Optional[Mapping] = None, duels: Optional[Mapping] = None,
                 min_duels: int = MIN_DUELS, main: Optional[Mapping] = None,
                 team: Optional[Mapping] = None, settled: bool = True) -> None:
        self.settled = bool(settled)        # False: the fit hit its time limit, the numbers are still moving
        self._strength = dict(strength or {})
        self._duels = dict(duels or {})
        self._min = min_duels
        self._main = dict(main or {})       # name -> its player's main name (linked names)
        self._team = {name: int(round(value)) for name, value in (team or {}).items()}   # mmr_teamplay.py
        self._combat = {name: points(value) for name, value in self._strength.items()}
        self._points = {name: max(0, value + self._team.get(name, 0)) for name, value in self._combat.items()}

    @classmethod
    def from_duels(cls, duels: Mapping, before: Optional["Ratings"] = None,
                   main: Optional[Mapping] = None, team: Optional[Mapping] = None) -> "Ratings":
        """Fitted on ``duels`` (as ``load_duels`` gives them), linked names rated as one.
        ``team`` ({main name: points}) is the team play part, added on top of the fit."""
        info: dict = {}
        strength, count = fit(group_duels(duels, main),
                              start=before._strength if before is not None else None, info=info)
        return cls(strength, count, main=main, team=team, settled=info.get("settled", True))

    @classmethod
    def from_db(cls, db, before: Optional["Ratings"] = None, main: Optional[Mapping] = None,
                maps_out=()) -> "Ratings":
        return cls.from_duels(load_duels(db, maps_out), before=before, main=main)

    def combat(self, name: str) -> int:
        """The duel part of the number (1000 for somebody never seen)."""
        return self._combat.get(self.key(name), int(AVERAGE))

    def team(self, name: str) -> int:
        """The team play part: points added (or taken off) for revives and zone captures."""
        return self._team.get(self.key(name), 0)

    def parts_text(self, name: str) -> Optional[str]:
        """"combat 1103, team play +52" for a rated player with a team play part, else None."""
        team = self.team(name)
        if not team or not self.rated(name):
            return None
        return "combat %d, team play %+d" % (self.combat(name), team)

    def key(self, name: str) -> str:
        name = str(name).lower()            # mmr_core's key (name_lower)
        return self._main.get(name, name)

    def linked(self) -> int:
        """How many players have more than one name."""
        return len(set(self._main.values()))

    def duels(self, name: str) -> int:
        return self._duels.get(self.key(name), 0)

    def rated(self, name: str) -> bool:
        """True when the player has enough duels for the number to be shown."""
        return self.duels(name) >= self._min

    def value(self, name: str) -> Optional[int]:
        """The number, or None while the player is NEW."""
        return self._points.get(self.key(name)) if self.rated(name) else None

    def raw(self, name: str) -> int:
        """The number even for a NEW player (1000 for somebody never seen): for balancing,
        never for showing.  Team play counts for a player who has no duel yet, too."""
        key = self.key(name)
        return self._points.get(key, int(AVERAGE) + self._team.get(key, 0))

    def balance(self, name: str) -> float:
        """The rating the team balance uses: ``raw`` less NEW_MARGIN for somebody never seen,
        less of it with every duel, none of it from MIN_DUELS on."""
        unsure = max(0.0, 1.0 - self.duels(name) / float(self._min)) if self._min > 0 else 0.0
        return self.raw(name) - NEW_MARGIN * unsure

    def text(self, name: str) -> str:
        value = self.value(name)
        return NEW_TEXT if value is None else str(value)

    @property
    def min_duels(self) -> int:
        """Duels a player needs before the number is shown."""
        return self._min

    def place(self, name: str):
        """(place, rated players) for a rated player, best = 1, else None."""
        if not self.rated(name):
            return None
        key = self.key(name)
        table = self.table()
        for index, (_points, player, _duels) in enumerate(table, 1):
            if player == key:
                return index, len(table)
        return None

    def players(self) -> list:
        """Every player with a duel (main names), rated or not."""
        return list(self._duels)

    def any(self) -> bool:
        """True when at least one player has a duel.  No duel at all = no ratings (an empty
        database, or a WolfRAT that cannot read the server): nothing says NEW for everybody."""
        return any(n > 0 for n in self._duels.values())

    def known(self) -> int:
        """How many players have a number that is shown."""
        return sum(1 for name in self._duels if self._duels[name] >= self._min)

    def table(self) -> list:
        """[(points, name_lower, duels)] for the rated players, best first."""
        return sorted(((self._points[name], name, n) for name, n in self._duels.items() if n >= self._min),
                      key=lambda row: (-row[0], row[1]))


__all__ = ["Ratings", "fit", "points", "win_chance", "load_duels", "duel_counts", "group_duels", "PRIOR",
           "MIN_DUELS", "NEW_TEXT", "NEW_MARGIN"]
