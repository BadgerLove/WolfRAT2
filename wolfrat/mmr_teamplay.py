"""Team play in the rating: revives and zone captures (Dale 2026-12-11: "medics are massive in
the game, they revive the dead. If they are good they change the game" and "I would like to
start using these stats, the capture points and the medics ... we can watch and learn as it
goes").

**What is counted**, from the match records, in team game types only (King of the Hill
included, Dale 2026-12-15), never in co-op or on Redneck Christmas (out of the MMR, as on the
hub) and never on a map the owner has left out of the rating:
* revives - record dword 9, NUMMEDICSAVES (GameEvent_RevivePlayer @0x517CD0);
* zone captures - record dword 39, NUMLFPTAKEOVERS: the takeover Advance and Secure pays 15 XP
  for and shows on its board.  (Not dword 16, NUMPSPTAKEOVERS, a spawn point takeover: that is
  the records' ``zones`` column and it is nearly always 0 in AAS.)
Sources: CPlayerStats_GetFieldByIndex @0x52D630, CPlayerStats_RecordEvent @0x52C8E0,
GameEvent_ProcessScoring @0x52F550 and the order of the VAR lines in score.ini (WolfRAT vault,
Systems/Match Records.md, "The AAS counters identified").

**How it is scored.**  A player's revives and captures per hour of team game play are set
against the server's average, and each one above it adds POINTS to the rating (each one below
takes POINTS off), up to LIMIT either way:

    team play = 4 x (revives an hour - server average) + 4 x (captures an hour - server average)

An hour of made-up average play is mixed in first, so twenty good minutes say little.

**Why 4, and how sure that is.**  Not very.  Two rough routes give 4 to 5: (1) a revive undoes
a kill, and for a player who fights about 70 duels an hour one more duel won an hour is worth
about 5 points on this scale; (2) the three busiest medics on our server in December 2026 won
about one round in ten more than their sides' ratings said they should.  Tried on our 47 team
rounds (tmp/mmr-wr/teamplay_eval.py), 4 and 4 called the winner 38 times against 39 without it,
with a slightly better fit (log loss 0.378 against 0.391): no proof either way yet.  It is in
because good medics visibly change rounds, it is limited so a mistake in it stays small, and
the owner can turn it off (Match records box).

Kept apart from the duel fit on purpose: counting a revive as a duel won INSIDE the fit pushed
every player's number up by about 166 points (tried 2026-12-11), because the extra wins have no
loser.

No Qt, no Windows calls.
"""

from __future__ import annotations

import json
from typing import Mapping, Optional

from wolfrat import game_modes
from wolfrat.mmr_rating import maps_clause

REVIVE_POINTS = 4.0        # for each revive an hour above (below) the server's average
CAPTURE_POINTS = 4.0       # for each zone capture an hour above (below) it
LIMIT = 60.0               # the most team play can add or take off
STEADY_SECONDS = 3600.0    # this much average play is mixed in before a player's own counts
REVIVES_INDEX, CAPTURES_INDEX = 8, 38      # record dwords 9 and 39 in counters_json
TEAM_GAME = game_modes.TEAM_BIT

# Team game rounds (game_modes.has_teams: the 0x10000 bit, and King of the Hill, a two-team
# battle on our servers (Dale 2026-12-15), when players were on both sides) that count for the
# MMR (game_modes.MMR_ROUND_SQL: no deathmatch, no co-op, no Redneck Christmas).  The MMR SQL
# holds a literal '%', so the parts are joined, never '%'-formatted.
_BOTH_SIDES_SQL = ("(r.game_type NOT IN (%s) OR EXISTS (SELECT 1 FROM round_spans t WHERE t.round_id = r.id"
                   " AND t.team = 2))" % ", ".join(str(int(g)) for g in sorted(game_modes.TWO_TEAM_EXTRA)))
SPANS_HEAD = ("SELECT s.name_lower, s.seconds, s.counters_json FROM round_spans s"
              " JOIN rounds r ON r.id = s.round_id"
              " WHERE s.team IN (1, 2) AND " + game_modes.TEAM_GAME_SQL + " AND " + _BOTH_SIDES_SQL
              + " AND " + game_modes.MMR_ROUND_SQL)
SPANS_SQL = SPANS_HEAD.replace("%", "%%") + "%s"      # 'SPANS_SQL % clause', for older callers


def load(db, main: Optional[Mapping] = None, maps_out=()) -> dict:
    """{player: [seconds, revives, captures]} over the team game rounds in the records that
    count for the MMR, a player's linked names added together (``main``: name -> the player's
    main name)."""
    main = main or {}
    clause, values = maps_clause(maps_out, db=db)
    out: dict = {}
    for name, seconds, counters in db.execute(SPANS_HEAD + clause, values):
        try:
            row = json.loads(counters) if counters else ()
            revives, captures = int(row[REVIVES_INDEX]), int(row[CAPTURES_INDEX])
        except (ValueError, TypeError, IndexError):
            revives = captures = 0
        entry = out.setdefault(main.get(name, name), [0.0, 0, 0])
        entry[0] += float(seconds or 0.0)
        entry[1] += max(revives, 0)
        entry[2] += max(captures, 0)
    return out


def averages(stats: Mapping) -> tuple:
    """(revives, captures) per hour for the whole server, (0, 0) with nothing played."""
    seconds = sum(row[0] for row in stats.values())
    if seconds <= 0:
        return 0.0, 0.0
    return (sum(row[1] for row in stats.values()) / seconds * 3600.0,
            sum(row[2] for row in stats.values()) / seconds * 3600.0)


def rates(row, average: tuple) -> tuple:
    """(revives, captures) per hour for one player, with the made-up average hour mixed in."""
    seconds, revives, captures = row
    weight = seconds + STEADY_SECONDS
    return ((revives + average[0] * STEADY_SECONDS / 3600.0) / weight * 3600.0,
            (captures + average[1] * STEADY_SECONDS / 3600.0) / weight * 3600.0)


def points(stats: Mapping) -> dict:
    """{player: team play points}, each between -LIMIT and +LIMIT."""
    average = averages(stats)
    out = {}
    for name, row in stats.items():
        revives, captures = rates(row, average)
        value = REVIVE_POINTS * (revives - average[0]) + CAPTURE_POINTS * (captures - average[1])
        out[name] = max(-LIMIT, min(LIMIT, value))
    return out


__all__ = ["load", "averages", "rates", "points", "REVIVE_POINTS", "CAPTURE_POINTS", "LIMIT", "STEADY_SECONDS"]
