"""Automatic team balance during the round, with volunteers.

Dale's design (2026-09-23): when one team has 2+ more players, the server
warns 30 seconds ahead and asks for volunteers (``!1``).  When the time is up
WolfRAT moves the players the gap needs - picked at random from the
volunteers on the bigger team first, then at random from everyone else on it.
No exemptions: an owner who turns this on wants it automatic.

Joint Ops has its own balance (``AutoBalanceOnRecycle``) but it only runs as a
new map starts, never mid-round.  The panel offers one or the other.

Every line WolfRAT says fits the 59-character chat limit.

Balance by rating (Dale 2026-12-11: "Sounds like a brilliant plan. Let's build that").
With ratings to hand (mmr_rating.py, WolfRAT on the server's PC) the balancer also looks at
how strong each side is.  One number, the *score*:

    score = average rating of Joint Ops - average rating of Rebels
            + PLAYER_POINTS for each player Joint Ops have more

On our own records (47 team rounds, 2-10 Dec 2026, ratings as they stood before each round;
WolfRAT vault Systems/Match Records.md, 'Balance study') the side ahead on this score won 6
of 13 rounds under 15, 13 of 15 from 15 to 30 and all 19 at 30 or more, and one extra player
counted like about 50 points of average rating.

That study used each round's line-up over the whole round.  The balancer sees the line-up
of the moment, which is jumpier: tried on the line-ups a minute into those same 47 rounds,
acting at 30 meant a swap in 32 rounds, and the side ahead went on to win only 22 of them;
at 50 a swap in 21 rounds, 18 of which that side won; at 60, 14 rounds and 13.  So the
trigger starts at 50 (the owner can set 15 to 100).  So:

* a head-count balance (the rule above, unchanged) now picks WHO moves so the score ends
  nearest zero - among the volunteers when there are enough, as before;
* with the numbers level (or one apart) and the score at ``trigger`` or more, it warns the
  same way and swaps one player each way, the pair that brings the score nearest zero.  A
  side one player short therefore gets the stronger players.  Once a round at most;
* nobody is moved in the first START_HOLD_SECONDS of a round: a player moved while the
  game counts down spawns at the base they picked, which is now the enemy's (Dale: 30 s is
  enough; 45 allows for WolfRAT seeing the round start a little late);
* no rating swap is started with under END_HOLD_MINUTES left.

Without ratings (WolfRAT on another PC, no match records) nothing changes: random picks.

Four changes after the first evening it ran with players (2026-12-11, Dale: "it just swapped
their best player to my side and they are losing").  At 9 v 10 with the two sides' ratings
level, the one extra player alone made a score of 51; the only swap that cancels that on
teams of that size is the best player for the worst, so their best player came over - to the
side that already held more zones and had more kills.  A player then rejoined onto the
stronger side and nothing could be put right, because of the one-swap limit.  So:

* an extra player counts PLAYER_POINTS only on a side of FULL_VALUE_SIDE players or fewer
  (the size the 50 was measured at) and less in proportion on bigger teams: about 24 at 9 v 10;
* a difference in numbers alone never starts a rating swap: the sides' average ratings must
  also be MIN_AVERAGE_GAP apart, the same way round as the score;
* the side that is winning the round (``round_leader``: more zones and not behind on kills,
  or more kills where there are no zones) is never made stronger;
* after a swap, one more is allowed in the same round, only once the score is past
  CORRECTION_SCORE (somebody joined and upset it).

No volunteers when there are ratings (Dale 2026-12-12: the "type !1" ask is "counterproductive
... we should be using the MMR feature"; on the first night one player typed !1 four times in
an hour and changed side three times).  With balancing by rating on and ratings to hand
(``Balancer.auto``), WolfRAT picks who moves, for a head-count balance as well as a rating
swap, and !1 does nothing:

* the pick is the one that leaves the score nearest zero, but never one of a side's top
  players (``protected``: the top two on a side of six or more, the top one on a smaller
  side) and nobody it has already moved this round;
* picks within CLOSE_POINTS of the best count as equal, and the latest arrival goes;
* in a head-count balance, when the bigger side is the one losing the round, its
  lowest-rated players go (it is weakened as little as can be);
* each moved player is told why in a private coloured line (``Tell``), and the lines for
  everybody are in colour too (``Say.colour``).

With balancing by rating off, or no ratings (WolfRAT on another PC; a co-op server never
balances at all), it is the old way exactly: the !1 ask, volunteers first, then at random.

A player who is joining is put on the side that needs them (Dale 2026-12-12: "Balancing new
player inbound, switching over, do it silently ... just like an auto balance joined right
after they started").  The server gives a joining player a side on numbers alone
(Server_AssignPlayerTeam @0x4FE310, kong.c 243877: ``(team 1 count > team 2 count) + 1`` over
every slot but theirs, the host's included - so with level teams it is always the Rebels),
and it does so the moment they take a slot, some 20 seconds before they are in the game.
While they are still loading (``Balancer.joining``, from the match records: a new slot, not
yet playing) WolfRAT works out the score with them on each side, with the same rating the
balance uses for everybody (``join_side``):

* numbers level before they came: they go where the score ends nearest zero; when the two
  are within JOIN_CLOSE of each other, to the side that is losing the round, and when
  nobody is clearly losing they stay where the server put them;
* numbers not level: the server has put them on the short side, and there they stay;
* the move is the server's plain team swap, with no kill (they have no body yet) and no
  line to anybody (``Place``); WolfRAT's log says what was done and why (``Note``);
* they count as moved for the round, so no later pick moves them again;
* never once they are playing, never later than JOIN_WINDOW seconds after they took the
  slot, and never when more than JOIN_MAX_AT_ONCE players appear in one look (that is a
  map loading, not people joining).
"""

from __future__ import annotations

import itertools
import math
import random
import re
import time
from dataclasses import dataclass
from typing import Callable, Optional

from wolfrat import coop_guard, game_modes, vote_rules
from wolfrat.admin_commands import MAX_CHAT_LEN

MODE_OFF, MODE_JOINTOPS, MODE_WOLFRAT = "off", "jointops", "wolfrat"
MODE_LABELS = {
    MODE_OFF: "Off",
    MODE_JOINTOPS: "Joint Ops' own (only as each new map starts)",
    MODE_WOLFRAT: "WolfRAT (during the round)",
}
TEAM_NAMES = {1: "Joint Ops", 2: "Rebels"}
VOLUNTEER = "!1"
DEFAULT_GAP = 2
SETTLE_SECONDS = 20        # the gap must hold this long first (someone may be rejoining)
COUNTDOWN_SECONDS = 30     # warning -> move, as Dale asked
COOLDOWN_SECONDS = 120     # after a balance, let the moves settle before looking again
CHAT_LIMIT = MAX_CHAT_LEN   # 59: JO cuts every line there
CANCEL_LINE = "Teams are even again - auto-balance cancelled"
PLAYER_POINTS = 50.0       # one extra player counts like this many points of average rating ...
FULL_VALUE_SIDE = 4.5      # ... on a side of this many players or fewer; less in proportion on bigger teams
MIN_AVERAGE_GAP = 20       # the sides' average ratings must be this far apart before a rating swap
CORRECTION_SCORE = 100     # after a swap, a second one in the round only once the score is past this
MAX_SWAPS = 2              # rating swaps in one round, the correction included
LEAD_MIN_KILLS = 10        # a side "leads on kills" with at least this many ...
LEAD_MIN_MARGIN = 5        # ... this many more than the other side ...
LEAD_KILL_SHARE = 0.10     # ... and at least this share more
DEFAULT_TRIGGER = 50       # act when the score reaches this (see the docstring: why not 30)
FAIR_SCORE = 15            # under this a round is a coin toss: never touched
CANCEL_MARGIN = 10         # during the warning the score must fall this far under the trigger to cancel
MIN_GAIN = 10              # a swap must bring the score at least this much nearer zero
MIN_SIDE = 2               # players a side needs before a rating swap
START_HOLD_SECONDS = 45    # nobody is moved this early in a round (spawn at the wrong base)
START_MARGIN = 15          # ... or the server's Start Delay plus this, when that is longer (review 2026-12-15 B8)
CONFIRM_SECONDS = 20       # a move the server's player list has not shown by then has failed (B5)
END_HOLD_MINUTES = 5       # no rating swap is started with less than this left
MAX_SETS = 3000            # more ways to pick the movers than this: pick them one at a time
SKILL_WARNING = "Auto-balance: teams are uneven on skill"
# When WolfRAT picks who moves (ratings on): who it never picks, and how it says so.
PROTECT_BIG_SIDE = 6       # on a side of this many or more ...
PROTECT_TOP_BIG = 2        # ... its top two players are never moved;
PROTECT_TOP_SMALL = 1      # on a smaller side, its top one
CLOSE_POINTS = 5.0         # picks this near the best one count as equal: the latest arrival goes
# A player who is joining (still loading in) is put on the side that needs them.
JOIN_MIN_AGE = 2.0         # seconds after the slot is taken before deciding (a linked name gets its rating)
JOIN_WINDOW = 15.0         # ... and never later than this: they may be in the game by then
JOIN_CLOSE = 10.0          # the two sides this near on score: the side losing the round gets them
JOIN_MAX_AT_ONCE = 2       # more new players than this in one look = a map loading, nobody is placed
JOIN_FORGET = 180.0        # how long a decided join is remembered (longer than the records report it)
NOTICE_COLOUR, MOVED_COLOUR = "ff8000", "00ff00"                     # orange warnings, green "Moved to"
TELL_HEAD, TELL_MOVE, TELL_QUIET = "ffff00", "00ff00", "c0c0c0"      # the private line
_NAME_CODE = re.compile(r"<c[0-9A-Fa-f]{3,6}>|</>")
TEAM_FAMILIES = (vote_rules.MODE_AS, vote_rules.MODE_TDM, vote_rules.MODE_TKOTH,
                 vote_rules.MODE_CTF, vote_rules.MODE_FB)


@dataclass(frozen=True)
class Say:
    text: str
    colour: Optional[str] = None     # set: said in this colour through the chat helper when it is there


@dataclass(frozen=True)
class Move:
    player: dict
    to_team: int


@dataclass(frozen=True)
class Tell:
    """One line to one player only (already in colour)."""
    name: str
    text: str


@dataclass(frozen=True)
class Place:
    """A player who is still loading in goes to this side: the plain team swap, no kill, and
    nothing is said to anybody."""
    player: dict
    to_team: int


@dataclass(frozen=True)
class Note:
    """A line for WolfRAT's own log only."""
    text: str


def is_team_game(game_type: Optional[int], map_filename: Optional[str]) -> bool:
    """Team modes only, never co-op.  The server's own game type when WolfRAT
    can read it (same PC), otherwise the map filename (as Map Voting does).

    King of the Hill (0x00001) is balanced like any team mode (Dale 2026-12-16:
    'KOTH is the same, needs teams sorting like normal'; game_modes.has_teams).
    The admin swap flips a player between teams 1 and 2 in any game type
    (kong.c 39047-39048, see extra_teams)."""
    if game_type is not None:
        return game_modes.has_teams(game_type) and not coop_guard.is_coop(game_type)
    return vote_rules.game_mode(map_filename) in TEAM_FAMILIES


def extra_teams(players) -> int:
    """How many players are on team 3 or 4.  The engine runs four teams in Team Deathmatch,
    Team King of the Hill and Flagball when its team count setting is 4
    (Server_AssignPlayerTeam @0x4FE310, kong.c 243910-243914); the admin swap only flips
    between teams 1 and 2 (kong.c 39047-39048), so WolfRAT never balances such a game."""
    return sum(1 for player in players or []
               if str(player.get("id", "")) != "0" and str(player.get("team", "")) in ("3", "4"))


def slot_of(key) -> Optional[int]:
    """The slot number in a match-records slot key ('slot:join tick', mmr_collector._note_joins),
    or None when the key does not carry one."""
    head = str(key).split(":", 1)[0] if key is not None else ""
    return int(head) if head.isdigit() else None


def teams(players) -> dict:
    """{1: [...], 2: [...]} from the admin-port player list (host excluded)."""
    out = {1: [], 2: []}
    for player in players or []:
        if str(player.get("id", "")) == "0":
            continue
        team = str(player.get("team", ""))
        if team in ("1", "2"):
            out[int(team)].append(player)
    return out


def fit(text: str) -> str:
    return text[:CHAT_LIMIT]


def warning_lines(bigger: int, gap: int, seconds: int = COUNTDOWN_SECONDS) -> list:
    team, other = TEAM_NAMES[bigger], TEAM_NAMES[3 - bigger]
    return [fit(f"Auto-balance: {team} have {gap} more players than {other}"),
            fit(f"Balancing in {seconds}s - {team} players type {VOLUNTEER} to volunteer")]


def skill_warning_lines(seconds: int = COUNTDOWN_SECONDS) -> list:
    return [fit(SKILL_WARNING),
            fit(f"Swapping one player each way in {seconds}s, picked by rating")]


def auto_warning_lines(bigger: int, gap: int, seconds: int = COUNTDOWN_SECONDS) -> list:
    """The head-count warning when WolfRAT picks who moves: nobody is asked to volunteer."""
    return [warning_lines(bigger, gap, seconds)[0],
            fit(f"Evening the teams in {seconds}s - players are picked by rating")]


def _name(player) -> str:
    return str(player.get("name", ""))


def side_ratings(sides: dict, rating) -> Optional[dict]:
    """{1: [rating, ...], 2: [...]} in the order of ``sides``, or None when there are no
    ratings (``rating`` is None, or says None for somebody)."""
    if rating is None:
        return None
    out = {}
    for team in (1, 2):
        values = [rating(_name(p)) for p in sides[team]]
        if any(v is None for v in values):
            return None
        out[team] = [float(v) for v in values]
    return out


def player_points(first_count: int, second_count: int) -> float:
    """What one extra player counts for on teams of this size: PLAYER_POINTS up to
    FULL_VALUE_SIDE a side, less in proportion above it (one of ten is not one of four)."""
    size = (first_count + second_count) / 2.0
    if size <= FULL_VALUE_SIDE:
        return PLAYER_POINTS
    return PLAYER_POINTS * FULL_VALUE_SIDE / size


def average_gap(ratings: dict) -> float:
    """Average rating of side 1 less that of side 2 (0 when a side is empty)."""
    if not ratings[1] or not ratings[2]:
        return 0.0
    return sum(ratings[1]) / len(ratings[1]) - sum(ratings[2]) / len(ratings[2])


def score_of(first: list, second: list) -> Optional[float]:
    """The score for two lists of ratings: above zero = the first side is ahead."""
    if not first or not second:
        return None
    return (sum(first) / len(first) - sum(second) / len(second)
            + player_points(len(first), len(second)) * (len(first) - len(second)))


def round_leader(state) -> int:
    """1 or 2 = the side winning the round as it stands, 0 = nobody clearly, or not known.
    ``state`` = ((kills by side 1, by side 2), (zones held by side 1, by side 2)) or None.
    With zones on the map: the side holding more of them, unless the other side leads on
    kills.  Without: the side that leads on kills."""
    if not state:
        return 0
    try:
        (k1, k2), (z1, z2) = state
    except (TypeError, ValueError):
        return 0
    big, small = max(k1, k2), min(k1, k2)
    kill_lead = 0
    if big >= LEAD_MIN_KILLS and big - small >= max(LEAD_MIN_MARGIN, LEAD_KILL_SHARE * big):
        kill_lead = 1 if k1 > k2 else 2
    if z1 + z2 > 0:
        if z1 == z2:
            return 0
        zone_lead = 1 if z1 > z2 else 2
        return zone_lead if kill_lead in (0, zone_lead) else 0
    return kill_lead


def join_side(ratings: dict, newcomer: float, on: int, leader: int = 0) -> tuple:
    """Where a player who has just joined should play: (side, scores).  ``ratings`` = the two
    sides WITHOUT them, ``newcomer`` = their rating, ``on`` = the side the server put them on,
    ``leader`` = the side winning the round (0 = nobody clearly).  ``scores`` = {1: the score
    with them on Joint Ops, 2: with them on the Rebels}, or None when there is nothing to
    weigh: the numbers were not level (the server has put them on the short side) or nobody
    else is on."""
    one, two = list(ratings[1]), list(ratings[2])
    if len(one) != len(two) or not one:
        return on, None
    scores = {1: score_of(one + [float(newcomer)], two), 2: score_of(one, two + [float(newcomer)])}
    if abs(abs(scores[1]) - abs(scores[2])) <= JOIN_CLOSE:
        return (3 - leader if leader in (1, 2) else on), scores
    return (1 if abs(scores[1]) < abs(scores[2]) else 2), scores


def protected(side: list) -> set:
    """The indexes of a side's top players, which an automatic pick never moves: the top
    PROTECT_TOP_BIG on a side of PROTECT_BIG_SIDE or more, the top one on a smaller side,
    nobody on a side of one.  ``side`` = that side's ratings."""
    count = len(side)
    if count <= 1:
        return set()
    keep = PROTECT_TOP_BIG if count >= PROTECT_BIG_SIDE else PROTECT_TOP_SMALL
    return set(sorted(range(count), key=lambda i: (-side[i], i))[:keep])


def shown(name: str) -> str:
    """A player's name for a coloured line: its own colour codes taken out, and no < or > left
    to be read as one."""
    plain = _NAME_CODE.sub("", str(name)).strip() or str(name)
    return plain.replace("<", "(").replace(">", ")")


def best_swap(ratings: dict, allowed: Optional[dict] = None, arrived: Optional[dict] = None) -> Optional[tuple]:
    """(score after, index on team 1, index on team 2) for the one-each-way swap that brings
    the score nearest zero.  ``allowed`` = {1: indexes, 2: indexes} that may be moved (all when
    None).  ``arrived`` = {1: [time each player arrived], 2: [...]}: among the swaps within
    CLOSE_POINTS of the best one, the pair that arrived last is taken (they are the least
    settled)."""
    one, two = ratings[1], ratings[2]
    if not one or not two:
        return None
    sum1, sum2, n1, n2 = sum(one), sum(two), len(one), len(two)
    head = player_points(n1, n2) * (n1 - n2)
    found = []
    for i in (range(n1) if allowed is None else allowed[1]):
        for j in (range(n2) if allowed is None else allowed[2]):
            a, b = one[i], two[j]
            after = (sum1 - a + b) / n1 - (sum2 - b + a) / n2 + head
            found.append((abs(after), after, i, j))
    if not found:
        return None
    if arrived is None:
        return min(found)[1:]
    best = min(found)[0]
    close = [f for f in found if f[0] <= best + CLOSE_POINTS]
    close.sort(key=lambda f: (-(arrived[1][f[2]] + arrived[2][f[3]]), f[0], f[2], f[3]))
    return close[0][1:]


def best_movers(ratings: dict, bigger: int, needed: int, allowed: Optional[list] = None,
                fixed: tuple = (), arrived: Optional[list] = None, weakest: bool = False) -> list:
    """The indexes of ``needed`` players of the bigger side whose move to the other side leaves
    the score nearest zero.  ``allowed`` limits who may be picked; ``fixed`` go in any case.
    ``arrived`` (the time each player of the bigger side arrived): among the picks within
    CLOSE_POINTS of the best, the latest arrivals go.  ``weakest``: take the lowest-rated
    instead (the bigger side is losing the round: it is weakened as little as can be)."""
    pool, other = ratings[bigger], ratings[3 - bigger]
    free = [i for i in (range(len(pool)) if allowed is None else allowed) if i not in fixed]
    needed = min(needed, len(free))
    recent = (lambda i: arrived[i]) if arrived is not None else (lambda i: 0.0)

    def after(chosen) -> float:
        moving = set(chosen) | set(fixed)
        stay = [r for i, r in enumerate(pool) if i not in moving]
        gone = other + [pool[i] for i in moving]
        value = score_of(stay, gone)
        return abs(value) if value is not None else float("inf")

    if needed <= 0:
        return []
    if weakest:
        return sorted(free, key=lambda i: (pool[i], -recent(i), i))[:needed]
    if math.comb(len(free), needed) <= MAX_SETS:
        sets = [(after(chosen), chosen) for chosen in itertools.combinations(free, needed)]
        best = min(sets)[0]
        close = [s for s in sets if s[0] <= best + CLOSE_POINTS] if arrived is not None else sets
        return list(min(close, key=lambda s: (-sum(recent(i) for i in s[1]), s[0]))[1])
    chosen: list = []
    for _ in range(needed):                        # a very full server: one at a time
        chosen.append(min((i for i in free if i not in chosen), key=lambda i: after(chosen + [i])))
    return chosen


def moved_lines(names, to_team: int) -> list:
    """'Moved to Rebels: A, B' split over as many 59-char lines as it takes."""
    prefix = f"Moved to {TEAM_NAMES[to_team]}: "
    lines, current = [], ""
    for name in names:
        name = name[:CHAT_LIMIT - len(prefix)]
        candidate = f"{current}, {name}" if current else name
        if current and len(prefix) + len(candidate) > CHAT_LIMIT:
            lines.append(prefix + current)
            candidate = name
        current = candidate
    if current:
        lines.append(prefix + current)
    return lines


def moved_private_line(to_team: int, why: str, kept: bool) -> str:
    """What a player moved by an automatic pick is told, to them only, in colour."""
    reason = "to even the teams on skill" if why == "skill" else "to even the numbers"
    line = (f"<c{TELL_HEAD}>Auto-balance: <c{TELL_MOVE}>you were moved to {TEAM_NAMES[to_team]} "
            f"<c{TELL_QUIET}>{reason}.")
    return line + (" Your score is kept." if kept else "")


def volunteer_line(name: str, to_team: int) -> str:
    return fit(f"{name} volunteered to join {TEAM_NAMES[to_team]}")


class Balancer:
    """Feed ``tick`` every player poll and ``volunteer`` for each ``!1``.
    Both return the Say / Move / Tell actions to carry out.

    For the balance by rating the owner (auto_balance_panel) sets these sources:
    ``rating_of(name)`` -> the player's rating for balancing, None = no ratings;
    ``round_now()`` -> (round id, seconds since it started) or None = not known;
    ``minutes_left()`` -> minutes left in the round, None = no timer / not known;
    ``round_state()`` -> ((kills, kills), (zones, zones)) by side, None = not known;
    ``arrived_at(name)`` -> when the player was first seen on the server, None = not known;
    ``score_kept()`` -> True when a moved player keeps their score (Keep stats on team change);
    ``joining(name)`` -> (seconds since they took their slot, True once they are playing,
    the slot's key, the slot's state[, True once the slot has a body]) for a player who joined
    in the last minute, else None;
    ``start_delay()`` -> the server's Start Delay in seconds, None = not known.

    A move is said ("Moved to ...", the private line) and a rating swap counted only once the
    server's player list shows the player on the new side (review 2026-12-15 B5).  A move the
    list has not shown after CONFIRM_SECONDS is tried once more; if that fails too it is
    written to the log, the player may be picked again, and the balance looks again at once
    (a half-made swap is then evened out by the head-count rule, with its warning).

    ``place_on``: a joining player is put on the side that needs them (only with ``auto``).

    ``auto`` (set by every tick) = balancing by rating is on AND there are ratings: WolfRAT
    picks who moves and nobody is asked to volunteer.  Otherwise it is the old way."""

    def __init__(self, gap: int = DEFAULT_GAP, clock: Callable[[], float] = time.time,
                 rng: Optional[random.Random] = None) -> None:
        self.gap = gap
        self.skill_on = True
        self.trigger = DEFAULT_TRIGGER
        self.rating_of: Optional[Callable[[str], Optional[float]]] = None
        self.round_now: Callable[[], Optional[tuple]] = lambda: None
        self.minutes_left: Callable[[], Optional[float]] = lambda: None
        self.round_state: Callable[[], Optional[tuple]] = lambda: None
        self.arrived_at: Callable[[str], Optional[float]] = lambda _name: None
        self.score_kept: Callable[[], bool] = lambda: False
        self.joining: Callable[[str], Optional[tuple]] = lambda _name: None
        self.start_delay: Callable[[], Optional[float]] = lambda: None
        self.place_on = True
        self.last_join = ""                  # what was done with the last player who joined
        self._join_done: dict = {}           # slot key -> when it was decided
        self._clock = clock
        self._rng = rng or random.Random()
        self._round_key = None
        self._swaps = 0                      # rating swaps made this round
        self._moved: set = set()             # lower names moved by an automatic pick this round
        self._pending: list = []             # moves asked for, not yet seen in the player list
        self._batch: Optional[dict] = None   # the balance those moves belong to
        self._connected_at: Optional[float] = None    # the last new connection (the round is not known)
        self.last_result = ""                # what came of the last balance, for the status line
        self.auto = False
        self.reset()

    def reset(self) -> None:
        self.state = "idle"
        self.why = "count"                  # what the warning is for: "count" or "skill"
        self._since = 0.0
        self.deadline = 0.0
        self._cooldown_until = 0.0
        self.volunteers: dict = {}          # lower name -> display name
        self._players: list = []
        self.bigger: Optional[int] = None
        self.score: Optional[float] = None  # the last score worked out (None = no ratings)
        self.held = ""                      # why a wanted rating swap is not being made

    # ---- connection, hold, manual moves (review 2026-12-15 B2, B8, B11) ---------------
    def new_connection(self) -> None:
        """A new admin connection (WolfRAT reconnects after every map change): a warning or a
        move still waiting from before it is dropped, and while the round's start is not known
        nobody is moved for ``hold_seconds()`` after it."""
        self.reset()
        self._pending, self._batch = [], None
        self._connected_at = self._clock()

    def hold_seconds(self) -> float:
        """How long into a round nobody is moved: START_HOLD_SECONDS, or the server's Start Delay
        plus START_MARGIN when that is longer (a player moved while the game still counts down
        spawns at the wrong base)."""
        try:
            delay = self.start_delay()
            delay = float(delay) if delay is not None else None
        except (TypeError, ValueError, Exception):
            delay = None
        if delay is None or not math.isfinite(delay) or delay < 0:
            return float(START_HOLD_SECONDS)
        return max(float(START_HOLD_SECONDS), delay + START_MARGIN)

    def _held_early(self, info, now) -> bool:
        """True while it is too early in the round to move anybody.  The round known: its age.
        Not known (another PC, no records, between rounds): the time since the connection."""
        hold = self.hold_seconds()
        if info is not None:
            early = info[1] < hold
        else:
            early = self._connected_at is not None and now - self._connected_at < hold
        if early:
            self.held = "waiting for the round's first seconds to pass"
        return early

    def manual_moves(self, names) -> None:
        """The owner (or a moderator) has just moved these players with Balance Teams / Mix
        Teams: they count as moved this round, a warning still running is dropped, and the
        balance waits COOLDOWN_SECONDS before it looks again."""
        names = [str(name).lower() for name in names or [] if str(name).strip()]
        if not names:
            return
        self._moved |= set(names)
        self.state, self.volunteers = "cooldown", {}
        self._cooldown_until = self._clock() + COOLDOWN_SECONDS
        self.last_result = f"{len(names)} moved by hand"

    def pending(self) -> int:
        return len(self._pending)

    # ---- confirmation of the moves asked for (review 2026-12-15 B5) ------------------
    def _where(self, wanted) -> Optional[int]:
        """The team the same player (same id and name) is on now, or None when he has gone."""
        key = (str(wanted.get("id", "")), _name(wanted).lower())
        for player in self._players:
            if (str(player.get("id", "")), _name(player).lower()) == key:
                try:
                    return int(str(player.get("team", "")))
                except ValueError:
                    return 0
        return None

    def _check_pending(self, now) -> list:
        if not self._pending:
            return []
        actions, confirmed, keep = [], [], []
        batch = self._batch or {"why": "count", "ok": 0, "failed": 0}
        for item in self._pending:
            player, to_team = item["player"], item["to"]
            team = self._where(player)
            who = shown(_name(player))
            if team == to_team:
                confirmed.append(item)
                batch["ok"] += 1
            elif team is None:
                batch["failed"] += 1
                actions.append(Note(f"Move of {who} not made: he has left the server"))
            elif now < item["deadline"]:
                keep.append(item)
            elif not item["retried"]:
                item["retried"], item["deadline"] = True, now + CONFIRM_SECONDS
                keep.append(item)
                actions.append(Move(player, to_team))
                actions.append(Note(f"Move of {who} to {TEAM_NAMES[to_team]} not seen yet - trying once more"))
            else:
                batch["failed"] += 1
                self._moved.discard(_name(player).lower())
                actions.append(Note(f"Move of {who} to {TEAM_NAMES[to_team]} failed - "
                                    "the player list still shows him on his old side"))
        if confirmed:
            auto = confirmed[0]["auto"]
            colour = MOVED_COLOUR if auto else None
            for team in (2, 1):
                names = [shown(_name(i["player"])) if i["auto"] else _name(i["player"])
                         for i in confirmed if i["to"] == team]
                actions += [Say(line, colour) for line in moved_lines(names, team)]
            if any(i["auto"] for i in confirmed):
                try:
                    kept = bool(self.score_kept())
                except Exception:
                    kept = False
                for item in confirmed:
                    if item["auto"]:
                        actions.append(Tell(_name(item["player"]),
                                            moved_private_line(item["to"], item["why"], kept)))
        self._pending = keep
        if not keep:
            if batch["why"] == "skill" and batch["failed"] == 0 and batch["ok"] > 0:
                self._swaps += 1                        # counted once both halves are on their new side
            if batch["failed"]:
                self._cooldown_until = now              # look again at once: the teams may be uneven now
                self.last_result = f"{batch['failed']} move(s) failed"
            elif batch["ok"]:
                self.last_result = f"{batch['ok']} moved"
            self._batch = None
        return actions

    # ---- the rating side ---------------------------------------------------------
    def _round(self) -> Optional[tuple]:
        try:
            info = self.round_now()
        except Exception:
            info = None
        if info is not None and info[0] != self._round_key:
            self._round_key, self._swaps, self._moved = info[0], 0, set()
        return info

    def _leader(self) -> int:
        try:
            return round_leader(self.round_state())
        except Exception:
            return 0

    def _eligible(self, sides, ratings) -> dict:
        """{1: indexes, 2: indexes} an automatic pick may move: not a side's top players, and
        nobody it has already moved this round."""
        out = {}
        for team in (1, 2):
            top = protected(ratings[team])
            out[team] = [i for i, player in enumerate(sides[team])
                         if i not in top and _name(player).lower() not in self._moved]
        return out

    def _arrivals(self, sides) -> dict:
        out = {}
        for team in (1, 2):
            times = []
            for player in sides[team]:
                try:
                    times.append(float(self.arrived_at(_name(player)) or 0.0))
                except Exception:
                    times.append(0.0)
            out[team] = times
        return out

    def _pick_swap(self, sides, ratings) -> Optional[tuple]:
        return best_swap(ratings, self._eligible(sides, ratings), self._arrivals(sides))

    def _skill_case(self, sides, ratings, info, level: float, starting: bool) -> bool:
        """True when a rating swap is wanted now: the score is at ``level`` or more, the sides'
        averages are really apart, the side it would help is not already winning the round,
        and one swap of players who may be moved would bring the score at least MIN_GAIN
        nearer zero."""
        self.held = ""
        if not self.auto or self.score is None:
            return False
        if self._swaps >= 1:                           # a second swap is only ever a correction
            level = max(level, CORRECTION_SCORE if starting else CORRECTION_SCORE - CANCEL_MARGIN)
        if abs(self.score) < level:
            if self._swaps >= 1 and abs(self.score) >= self.trigger:
                self.held = "one rating swap already made this round"
            return False
        gap = average_gap(ratings)
        if gap * self.score <= 0 or abs(gap) < (MIN_AVERAGE_GAP if starting else MIN_AVERAGE_GAP / 2.0):
            self.held = "the ratings are close, only the numbers differ"
            return False
        if len(ratings[1]) < MIN_SIDE or len(ratings[2]) < MIN_SIDE:
            self.held = "too few players for a swap"
            return False
        if info is None:
            self.held = "the round is not known yet"
            return False
        if self._swaps >= MAX_SWAPS:
            self.held = "two rating swaps already made this round"
            return False
        if starting:
            try:
                left = self.minutes_left()
            except Exception:
                left = None
            if left is not None and left < END_HOLD_MINUTES:
                self.held = "the round is nearly over"
                return False
        if self._leader() == (2 if self.score > 0 else 1):     # the side a swap would make stronger
            self.held = "the lower-rated side is winning the round"
            return False
        swap = self._pick_swap(sides, ratings)
        if swap is None or abs(swap[0]) > abs(self.score) - MIN_GAIN:
            self.held = "no swap would make it fairer"
            return False
        return True

    # ---- a player who is joining ----------------------------------------------------
    def _place_joiners(self, sides, ratings, now) -> list:
        """Place and Note actions for the players who are still loading in (the module
        docstring has the rule).  One move a look at most: the next one is weighed against
        the teams as that move leaves them."""
        self._join_done = {key: when for key, when in self._join_done.items() if now - when < JOIN_FORGET}
        same_name: dict = {}
        for player in self._players:
            if str(player.get("id", "")) != "0":
                lower = _name(player).lower()
                same_name[lower] = same_name.get(lower, 0) + 1
        fresh, actions = [], []
        for team in (1, 2):
            for index, player in enumerate(sides[team]):
                try:
                    info = self.joining(_name(player))
                except Exception:
                    info = None
                if not info or info[2] in self._join_done:
                    continue
                # The joiner by slot number, not by name (review 2026-12-15 B7): the match
                # records' key starts with the slot, the player list's # is the slot's own id
                # (kong.c 38948 prints slot dword 5; PLAYER n looks it up, kong.c 39003; on our
                # wire logs and records of 13-14 Dec every name/# pair matched its slot, 65 of 65).
                slot = slot_of(info[2])
                row = str(player.get("id", ""))
                if slot is not None and row.isdigit():
                    if int(row) != slot:
                        continue                       # another row with this name: not the joiner
                elif same_name.get(_name(player).lower(), 0) > 1:
                    self._join_done[info[2]] = now     # two rows, no slot to tell them apart: leave both
                    actions.append(Note(f"Join: two players called {shown(_name(player))} - nobody placed"))
                    continue
                fresh.append((team, index, player, info))
        if not fresh:
            return actions
        if len(fresh) > JOIN_MAX_AT_ONCE:              # a map loading, not people joining
            for _team, _index, _player, info in fresh:
                self._join_done[info[2]] = now
            return actions + [Note(f"Join: {len(fresh)} players appeared at once - nobody placed")]
        fresh.sort(key=lambda item: -item[3][0])       # the one who has waited longest first
        for team, index, player, info in fresh:
            age, playing, key = float(info[0]), bool(info[1]), info[2]
            state = info[3] if len(info) > 3 else "?"
            body = info[4] if len(info) > 4 else None    # None = the records do not say
            if age < JOIN_MIN_AGE:
                continue                               # the next look
            if body is False and not playing:
                # The server's PLAYER SWAPTEAM / KILL read the slot's body with no check
                # (kong.c 39047-39048, 39071) and Server_PlayerAdd gives a slot its body only
                # under a condition (kong.c 271775-271793): nobody is placed without one
                # (review 2026-12-15 B14; a crash there is unverified, this removes the question).
                if age <= JOIN_WINDOW:
                    continue                           # the next look
                self._join_done[key] = now
                self.last_join = f"{shown(_name(player))} left on {TEAM_NAMES[team]} (not in the game yet)"
                actions.append(Note(f"Join: {shown(_name(player))} not placed - the slot had no body "
                                    f"by {JOIN_WINDOW:.0f}s - left on {TEAM_NAMES[team]}"))
                continue
            self._join_done[key] = now
            rest = {1: list(ratings[1]), 2: list(ratings[2])}
            mine = rest[team].pop(index)
            who = f"{shown(_name(player))} (rating {mine:.0f}, {age:.0f}s after joining, state {state})"
            numbers = f"{len(rest[1])} v {len(rest[2])}"
            if playing or age > JOIN_WINDOW:
                why = "already in the game" if playing else "seen too late"
                self.last_join = f"{shown(_name(player))} left on {TEAM_NAMES[team]} ({why})"
                actions.append(Note(f"Join: {who} not placed, {why} - left on {TEAM_NAMES[team]}"))
                continue
            side, scores = join_side(rest, mine, team, self._leader())
            if scores is None:
                self.last_join = f"{shown(_name(player))} left on {TEAM_NAMES[team]} (numbers were {numbers})"
                actions.append(Note(f"Join: {who} left on {TEAM_NAMES[team]} - the numbers were {numbers}"))
                continue
            both = (f"score {scores[team]:+.0f} on {TEAM_NAMES[team]}, "
                    f"{scores[3 - team]:+.0f} on {TEAM_NAMES[3 - team]}")
            if side == team:
                self.last_join = f"{shown(_name(player))} left on {TEAM_NAMES[team]} (the fairer side)"
                actions.append(Note(f"Join: {who} stays on {TEAM_NAMES[team]} - {both}"))
                continue
            self._moved.add(_name(player).lower())
            self.last_join = f"{shown(_name(player))} put on {TEAM_NAMES[side]} while loading in"
            actions.append(Place(player, side))
            actions.append(Note(f"Join: {who} put on {TEAM_NAMES[side]} while loading - {both}"))
            break                                      # the others at the next look, against the new teams
        return actions

    def _say(self, lines) -> list:
        """Lines for everybody: in colour when WolfRAT is picking (the old way's lines stay
        as they were)."""
        return [Say(line, NOTICE_COLOUR if self.auto else None) for line in lines]

    # ---- polling ---------------------------------------------------------------
    def tick(self, players, allowed: bool) -> list:
        now = self._clock()
        self._players = list(players or [])
        if not allowed:
            if self.state != "cooldown":
                self.state, self.volunteers = "idle", {}
            if self._pending:                           # moves already made: nothing more is said now
                self._pending, self._batch = [], None
                return [Note("Balance paused before the moves were confirmed - nothing said about them")]
            return []
        confirmed = self._check_pending(now)
        sides = teams(self._players)
        gap = abs(len(sides[1]) - len(sides[2]))
        bigger = 1 if len(sides[1]) > len(sides[2]) else 2
        uneven = gap >= self.gap
        info = self._round()
        ratings = side_ratings(sides, self.rating_of) if self.skill_on else None
        self.auto = ratings is not None
        if self.auto:
            # Ties go at random, not by the player list's order (review 2026-12-15 R3/B1): the
            # picks and the "top players" below take the first of equals.
            for team in (1, 2):
                order = list(range(len(sides[team])))
                self._rng.shuffle(order)
                sides[team] = [sides[team][i] for i in order]
                ratings[team] = [ratings[team][i] for i in order]
        self.score = score_of(ratings[1], ratings[2]) if ratings is not None else None
        if self._pending:
            return confirmed                            # moves still on their way: look again after them
        placed = self._place_joiners(sides, ratings, now) if self.auto and self.place_on else []
        if any(isinstance(action, Place) for action in placed):
            return confirmed + placed                   # the teams are changing: look again at the next poll
        return confirmed + placed + self._watch(sides, ratings, info, now, gap, bigger, uneven)

    def _watch(self, sides, ratings, info, now, gap, bigger, uneven) -> list:
        """The balance of the players already on: settle, warn, move."""
        if self.state == "cooldown":
            if now < self._cooldown_until:
                return []
            self.state = "idle"
        if self.state == "idle":
            if uneven:
                self.state, self.why, self._since = "settling", "count", now
            elif self._skill_case(sides, ratings, info, self.trigger, starting=True):
                self.state, self.why, self._since = "settling", "skill", now
            return []
        if self.state == "settling":
            if self.why == "skill" and uneven:          # the numbers went uneven: that rule first
                self.why, self._since = "count", now
                return []
            wanted = (uneven if self.why == "count"
                      else self._skill_case(sides, ratings, info, self.trigger, starting=True))
            if not wanted:
                self.state = "idle"
                return []
            if now - self._since < SETTLE_SECONDS:
                return []
            self.state, self.bigger = "countdown", bigger
            self.deadline, self.volunteers = now + COUNTDOWN_SECONDS, {}
            if self.why == "skill":
                return self._say(skill_warning_lines())
            return self._say(auto_warning_lines(bigger, gap) if self.auto else warning_lines(bigger, gap))
        # countdown
        if self.why == "skill" and uneven:
            self.why = "count"                          # balanced by the numbers (and by rating) at the deadline
        if self.why == "count":
            if not uneven:
                self.state, self.volunteers = "idle", {}
                return self._say([CANCEL_LINE])
        elif not self._skill_case(sides, ratings, info, max(FAIR_SCORE, self.trigger - CANCEL_MARGIN),
                                  starting=False):
            self.state, self.volunteers = "idle", {}
            return self._say([CANCEL_LINE])
        self.bigger = bigger
        if now < self.deadline:
            return []
        if self._held_early(info, now):
            return []                                   # moved too early they spawn at the wrong base
        if self.why == "count":
            return self._balance(sides, bigger, gap, now, ratings)
        return self._swap(sides, ratings, now)

    def _moved_actions(self, moves: list, why: str) -> list:
        """Move each (player, to team).  "Moved to ..." for everybody and - when WolfRAT
        picked - the private line to each moved player follow once the player list shows
        the move (``_check_pending``)."""
        deadline = self._clock() + CONFIRM_SECONDS
        self._pending = [{"player": dict(player), "to": to_team, "why": why, "auto": self.auto,
                          "deadline": deadline, "retried": False} for player, to_team in moves]
        self._batch = {"why": why, "ok": 0, "failed": 0} if moves else None
        if self.auto:
            for player, _to_team in moves:
                self._moved.add(_name(player).lower())
        return [Move(player, to_team) for player, to_team in moves]

    def _balance(self, sides, bigger, gap, now, ratings=None) -> list:
        needed = gap // 2
        pool = sides[bigger]
        if not self.auto:                               # the old way: volunteers first, then at random
            keen = [p for p in pool if _name(p).lower() in self.volunteers]
            rest = [p for p in pool if p not in keen]
            chosen = self._rng.sample(keen, min(needed, len(keen)))
            if len(chosen) < needed:
                chosen += self._rng.sample(rest, min(needed - len(chosen), len(rest)))
        else:                                           # WolfRAT picks, by rating
            allowed = list(self._eligible(sides, ratings)[bigger])
            if len(allowed) < needed:                   # too few who may move: the numbers still have to be evened
                top = protected(ratings[bigger])
                spare = sorted((i for i in range(len(pool)) if i not in allowed),
                               key=lambda i: (i in top, ratings[bigger][i]))
                allowed += spare[:needed - len(allowed)]
            picked = best_movers(ratings, bigger, needed, allowed=allowed,
                                 arrived=self._arrivals(sides)[bigger],
                                 weakest=self._leader() == 3 - bigger)     # the bigger side is losing the round
            chosen = [pool[i] for i in picked]
        self.state, self._cooldown_until, self.volunteers = "cooldown", now + COOLDOWN_SECONDS, {}
        return self._moved_actions([(p, 3 - bigger) for p in chosen], "count")

    def _swap(self, sides, ratings, now) -> list:
        swap = self._pick_swap(sides, ratings) if self.auto else None
        self.volunteers = {}
        if swap is None or abs(swap[0]) > abs(self.score) - MIN_GAIN:
            self.state = "idle"
            return self._say([CANCEL_LINE])
        _after, i, j = swap
        self.state, self._cooldown_until = "cooldown", now + COOLDOWN_SECONDS
        return self._moved_actions([(sides[1][i], 2), (sides[2][j], 1)], "skill")   # counted on confirmation

    # ---- chat --------------------------------------------------------------------
    def volunteer(self, name: str) -> list:
        """A player typed !1.  Only the old way asks for volunteers: during a countdown, from
        the bigger team, once each.  When WolfRAT picks by rating it is ignored."""
        if self.auto or self.state != "countdown" or self.bigger is None:
            return []
        key = name.strip().lower()
        player = next((p for p in teams(self._players)[self.bigger] if _name(p).lower() == key), None)
        if player is None or key in self.volunteers:
            return []
        self.volunteers[key] = display = _name(player)
        return [Say(volunteer_line(display, 3 - self.bigger))]

    def seconds_left(self) -> int:
        return max(0, int(round(self.deadline - self._clock()))) if self.state == "countdown" else 0
