"""Which game types have two teams, and which rounds count for the rating (MMR).

One place for both rules, so the match records, the kill feed, team play, first
blood and the local rating all answer the same way.

**Teams (Dale 2026-12-15).**  Every game type with the 0x10000 bit has two teams
(the engine's own test: GameEvent_ProcessScoring reads the team byte only when
``gameType & 0x10000``, first_blood_memory.py docstring, Kong L266631-266638).
King of the Hill (0x00001) is ALSO a two-team battle on our servers (Dale's word,
settled; the engine source for the team byte in that mode is unverified): it is
recorded as a team mode, so team-play points count and a kill on your own side
is a team kill.  Deathmatch (0x00000) and FM (0x00008) have no teams.  Co-op is a
team mode against the bots.

**The rating (MMR), Dale 2026-12-15 ~20:45, the same rule as the global hub
(global-stats hub/compute.py, commit 2c4eb0c):** "no deathmatch, no co-op, and
that is it."  Left out of the MMR: deathmatch (0x00000) rounds, co-op rounds,
Redneck Christmas (any map whose name holds 'redneckchristmas', any case, any
extension, spaces / _ / - ignored), kills on or by AI, and kills outside a
round.  Everything else counts: Team Deathmatch, King of the Hill, FM, Team KOTH,
A&D, CTF, Flagball, A&S, CAC, Search & Destroy (0x90002) and any new or unknown
type.  These are hard rules: no tick box changes them.  XP and stats are not
touched by this (deathmatch always counts there).
"""

from __future__ import annotations

from typing import Optional

from wolfrat import coop_guard

TEAM_BIT = 0x10000
DEATHMATCH = 0x00000
KING_OF_THE_HILL = 0x00001
SEARCH_AND_DESTROY = 0x90002
TWO_TEAM_EXTRA = frozenset({KING_OF_THE_HILL})     # two teams without the 0x10000 bit

MMR_OUT_GAME_TYPES = {DEATHMATCH: "Deathmatch"}
REDNECK = "redneckchristmas"


def has_teams(game_type: Optional[int], teams_seen=None) -> bool:
    """True for a game type played by two teams (co-op included: humans against bots).

    King of the Hill counts as two teams only when players are SEEN on both team 1 and
    team 2 (``teams_seen``: the team numbers of the players in the round, or None when
    the caller can't say, which counts as yes).  Our records hold no KOTH round yet
    (checked 2026-12-15 on a copy: DM, TDM, TKOTH, FB, AAS, co-op only), and in
    deathmatch the server puts everybody on team 1 (mmr_collector.py comment, records:
    every DM kill is team 1 on team 1).  Should a KOTH server ever do the same, this
    keeps every kill from being taken for a team kill."""
    if game_type is None:
        return False
    if game_type & TEAM_BIT:
        return True
    if game_type in TWO_TEAM_EXTRA:
        if teams_seen is None:
            return True
        seen = set(teams_seen)
        return 1 in seen and 2 in seen
    return False


def engine_has_no_teams(game_type: Optional[int]) -> bool:
    """The engine itself only knows teams in game types with the 0x10000 bit
    (GameEvent_ProcessScoring, Kong L266631-266638): in King of the Hill it scores a
    kill on your own side as an enemy kill (the kills counter goes up).  Callers that
    count kills from that counter take such a team kill back out themselves."""
    return game_type is None or not (game_type & TEAM_BIT)


def teams_seen_in_memory(mem, entities, team_offset: int) -> set:
    """The team bytes of the given entity pointers (best effort; a failed read is skipped)."""
    seen = set()
    for entity in entities:
        if not entity:
            continue
        try:
            seen.add(mem.read(entity + team_offset, 1)[0])
        except Exception:
            continue
    return seen


def round_has_teams(game_type: Optional[int], mem, entities, team_offset: int) -> bool:
    """has_teams() for a memory reader: the team bytes are only read for King of the Hill."""
    if game_type is None or not has_teams(game_type):
        return False
    if game_type & TEAM_BIT:
        return True
    return has_teams(game_type, teams_seen_in_memory(mem, entities, team_offset))


TEAM_GAME_SQL = "((r.game_type & %d) <> 0 OR r.game_type IN (%s))" % (
    TEAM_BIT, ", ".join(str(int(g)) for g in sorted(TWO_TEAM_EXTRA)))


def is_redneck(mission: Optional[str]) -> bool:
    text = (mission or "").lower()
    for ch in (" ", "_", "-"):
        text = text.replace(ch, "")
    return REDNECK in text


def round_counts_for_mmr(game_type: Optional[int], mission: Optional[str]) -> bool:
    """A round whose kills may feed the rating.  An unknown game type counts (as on the hub);
    a round with NO game type recorded is out, exactly as the hub's SQL treats a NULL
    (`NULL IN (0)` is not true there; verify round 2, item 7; no such round exists)."""
    if is_redneck(mission):
        return False
    if game_type is None:
        return False
    if game_type in MMR_OUT_GAME_TYPES or coop_guard.is_coop(game_type):
        return False
    return True


# The same rule as SQL on ``rounds r`` (wolfrat_matches.db), for mmr_rating's duel query.
_COOP_SQL = "((r.game_type & %d) = %d)" % (coop_guard.COOP_MASK, coop_guard.COOP_VALUE)
_DM_SQL = "(r.game_type IN (%s))" % ", ".join(str(int(g)) for g in sorted(MMR_OUT_GAME_TYPES))
_REDNECK_SQL = ("(REPLACE(REPLACE(REPLACE(LOWER(COALESCE(r.mission, '')), ' ', ''), '_', ''), '-', '')"
                " LIKE '%%%s%%')" % REDNECK)
# A kill with no round (between rounds) is out; so is a round with no game type recorded (as the hub).
MMR_ROUND_SQL = ("r.id IS NOT NULL AND r.game_type IS NOT NULL AND NOT (%s OR %s) AND NOT %s"
                 % (_DM_SQL, _COOP_SQL, _REDNECK_SQL))

NEVER_IN_MMR_TEXT = "deathmatch, co-op, Redneck Christmas and kills on or by AI"


__all__ = ["has_teams", "TEAM_GAME_SQL", "is_redneck", "round_counts_for_mmr", "MMR_ROUND_SQL", "NEVER_IN_MMR_TEXT",
           "TEAM_BIT", "DEATHMATCH", "KING_OF_THE_HILL", "SEARCH_AND_DESTROY"]
