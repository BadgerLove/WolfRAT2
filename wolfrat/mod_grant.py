"""!mod and !unmod: giving somebody a rank, or taking it away, from the game chat.

    !mod Badger Moderator        Badger gets the Moderator rank
    !mod Badger                  the same (the default rank when none is typed)
    !unmod Badger                Badger holds no rank any more

Pure rules, no Qt (same idea as mod_ranks.py and mod_entrance.py).  The Mods
tab asks here who was meant, whether the person typing may do it, and what to
say; it does the saving, the chat and the lightning itself.

The rules, in the order they matter:

* One lock: the tick-box "!mod / !unmod" on the Ranks page ("mod" in
  mod_ranks.py).  No rank has it, Admin included, until the owner ticks it.
  (The first test build also had a main switch in this box; with Admin an
  ordinary rank it was one switch too many, Dale 2026-12-06.)
* Nobody hands out more than they hold: the rank given may only have commands
  the person typing has too, and a moderator who holds commands the typer
  does not have cannot be changed or removed by them.  The owner (the phone
  page) may do anything.
* The player is found by what was typed: the whole name, the start of it, a
  piece of it, the same without dashes and dots, or a near miss ("bager").
  Two players who fit equally well are both named and nothing is done.
* The last word is the rank when it names one ("Moderator", or the start of
  exactly one rank name).
"""

from __future__ import annotations

import difflib
import random
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from wolfrat import chat_markup, wire_text
from wolfrat.admin_commands import MAX_CHAT_TOKENS, chat_limit, extended_chat
from wolfrat.mod_ranks import MODERATOR, ModRoster

# In colour, every word of it and never white (Dale, 2026-12-06: "these
# messages need colour ... never white").  Colour codes only show on a server
# with the long chat patch; on a stock server the plain words are sent, and
# those fit its 59 characters.
DEFAULT_LINE = "<cFFFF00>{player} <c00FFFF>has been granted <cFF8000>{rank} <c00FFFF>powers!"
SHORT_LINE = "<cFFFF00>{player} <c00FFFF>is now <cFF8000>{rank}."
GONE_LINE = "<cFFFF00>{player} <c00FFFF>is no longer <cFF8000>{rank}."
# One is said after the announcement, picked at random.  Film lines.
DEFAULT_SAYINGS = (
    "<c8080FF>UNLIMITED <cFFFF00>POWER!",                                   # Revenge of the Sith
    "<cFF3030>With great power <cFFFF00>comes great responsibility.",       # Spider-Man
    "<c00FF00>The Force is strong <c00FFFF>with this one.",                 # Star Wars
    "<cFF8000>By the power of <cFFFF00>Grayskull!",                         # Masters of the Universe
    "<c40C0FF>I am <cFF3030>the law!",                                      # Judge Dredd
    "<cFFFF00>There's a new sheriff <cFF8000>in town.",                     # 48 Hrs.
    "<cFF3030>You shall not <cFFFF00>pass!",                                # The Fellowship of the Ring
    "<c00FFFF>Welcome to the party, <cFF8000>pal!",                         # Die Hard
    "<c8080FF>I'm the king <cFFFF00>of the world!",                         # Titanic
    "<c40C0FF>May the Force <cFFFF00>be with you.",                         # Star Wars
)
# The first test build's plain ones: a settings file that still holds exactly
# these was never edited, so it gets the coloured ones.
PLAIN_LINE = "{player} has been granted {rank} powers!"
PLAIN_SAYINGS = (
    "Unlimited power!", "With great power comes great responsibility.",
    "The Force is strong with this one.", "By the power of Grayskull!", "I am the law!",
    "There's a new sheriff in town.", "You shall not pass!",
)
MAX_SAYINGS = 60
NEAR_MISS = 0.72          # how alike a typed name must be to count as a near miss
NEAR_TIE = 0.05           # two near misses this close together: ask which one
RANK_PREFIX_MIN = 3       # letters of a rank name that are enough to mean it


@dataclass
class GrantConfig:
    announce: bool = True             # say it in chat when somebody is given a rank
    lightning: bool = True            # ...after a crack of lightning
    line: str = DEFAULT_LINE
    sayings: list = field(default_factory=lambda: list(DEFAULT_SAYINGS))

    @classmethod
    def from_dict(cls, data) -> "GrantConfig":
        data = data if isinstance(data, dict) else {}
        cfg = cls()
        cfg.announce = bool(data.get("announce", cfg.announce))
        cfg.lightning = bool(data.get("lightning", cfg.lightning))
        line = data.get("line")
        if isinstance(line, str) and line.strip():
            cfg.line = " ".join(line.split())
            if cfg.line == PLAIN_LINE:
                cfg.line = DEFAULT_LINE
        sayings = data.get("sayings")
        if isinstance(sayings, list):
            # An empty list is a choice: the announcement with no saying after it.
            cfg.sayings = [" ".join(str(row).split()) for row in sayings
                           if str(row).strip()][:MAX_SAYINGS]
            if cfg.sayings == list(PLAIN_SAYINGS):
                cfg.sayings = list(DEFAULT_SAYINGS)
        return cfg

    def to_dict(self) -> dict:
        return {
            "announce": self.announce,
            "lightning": self.lightning,
            "line": self.line,
            "sayings": list(self.sayings),
        }


# ---------------------------------------------------------------- who was meant

@dataclass(frozen=True)
class NameMatch:
    name: Optional[str]               # the one that was meant, None when not settled
    choices: tuple = ()               # the names it could be, when there are several


def _folded(text) -> str:
    return " ".join(str(text or "").split()).casefold()


_NO_DECOMPOSE = {"ł": "l", "ø": "o", "đ": "d", "æ": "ae", "œ": "oe", "þ": "th", "ð": "d",
                 "ı": "i"}


def _unaccented(text) -> str:
    """Accented letters as their plain letter ('Renée' -> 'renee', 'ł' -> 'l'), so a loose
    match never drops them (verify round 2: 'Rene' hit Renée with Renee online)."""
    folded = unicodedata.normalize("NFKD", _folded(text))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return "".join(_NO_DECOMPOSE.get(ch, ch) for ch in folded)


def _plain(text) -> str:
    """Letters and digits only: "FMJ-BadgerLove" and "fmj badgerlove" read the same;
    accented letters count as their plain letter."""
    return re.sub(r"[^0-9a-z]+", "", _unaccented(text))


def _pieces(name) -> list:
    return [piece for piece in re.split(r"[^0-9a-z]+", _unaccented(name)) if piece]


def _only(hits: Sequence[str]) -> Optional[NameMatch]:
    if len(hits) == 1:
        return NameMatch(hits[0])
    if hits:
        return NameMatch(None, tuple(hits))
    return None


def match_name(typed, names: Iterable[str]) -> NameMatch:
    """Who ``typed`` means among ``names`` (as the server shows them)."""
    seen, pool = set(), []
    for name in names:
        name = " ".join(str(name or "").split())
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            pool.append(name)
    want, bare = _folded(typed), _plain(typed)
    if not want or not pool:
        return NameMatch(None)
    stages = [
        lambda name: _folded(name) == want,
        lambda name: bool(bare) and _plain(name) == bare,
        lambda name: _folded(name).startswith(want) or (bool(bare) and _plain(name).startswith(bare)),
        lambda name: bool(bare) and any(piece.startswith(bare) for piece in _pieces(name)),
        lambda name: want in _folded(name) or (bool(bare) and bare in _plain(name)),
    ]
    for fits in stages:
        found = _only([name for name in pool if fits(name)])
        if found is not None:
            return found
    if len(bare) < 3:
        return NameMatch(None)        # one or two letters are no near miss of anything
    scored = sorted(((_likeness(bare, name), name) for name in pool), reverse=True)
    best, runner_up = scored[0], (scored[1] if len(scored) > 1 else (0.0, ""))
    if best[0] < NEAR_MISS:
        return NameMatch(None)
    if best[0] - runner_up[0] < NEAR_TIE:
        return NameMatch(None, tuple(name for score, name in scored if best[0] - score < NEAR_TIE))
    return NameMatch(best[1])


def match_leading_words(words: Sequence[str], names: Iterable[str]) -> tuple:
    """(NameMatch, words used) for a command that names a player and may add a
    reason: '!kick Big Mod spamming'.  Rules (11-mods 3.5, verify round 2):

    1. EXACT names (any case, spaces folded) on any run of first words.  One
       player fits: that player.  Several (Big and Big Mod for 'Big Mod spam'):
       'Which one' - unless one of them is ALL the words typed, which is the
       name and nothing else.
    2. A loose fit (spaces / punctuation / accents ignored: 'Sniper 1' for
       Sniper-1) is only used when NO run fits exactly.  If a loose fit on a
       longer run points at somebody other than the exact one ('!kick Bob spam'
       with Bob and BobSpam on), it is 'Which one' - a reason word must never
       turn into another player's name.
    3. Nothing fits whole: what the first word means by match_name (the !mod
       matcher: start of a name, a part, a near miss).
    """
    pool, seen = [], set()
    for name in names:
        name = " ".join(str(name or "").split())
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            pool.append(name)
    words = [w for w in words if w]
    if not words or not pool:
        return NameMatch(None), 0
    exact, loose = {}, {}               # name -> the longest run of words it fits
    for count in range(len(words), 0, -1):
        typed = " ".join(words[:count])
        for name in pool:
            if _folded(name) == _folded(typed):
                exact.setdefault(name, count)
            elif _plain(typed) and _plain(name) == _plain(typed):
                loose.setdefault(name, count)
    if exact:
        whole = [n for n, c in exact.items() if c == len(words)]
        if len(whole) == 1:
            return NameMatch(whole[0]), len(words)
        longest = max(exact.values())
        shortest = min(exact.values())
        rivals = set(exact) | {n for n, c in loose.items() if c > shortest}
        if len(rivals) == 1:
            name = next(iter(rivals))
            return NameMatch(name), exact[name]
        order = sorted(rivals, key=lambda n: -(exact.get(n) or loose.get(n) or 0))
        return NameMatch(None, tuple(order)), longest
    if loose:
        if len(loose) == 1:
            name = next(iter(loose))
            return NameMatch(name), loose[name]
        return NameMatch(None, tuple(sorted(loose, key=lambda n: -loose[n]))), max(loose.values())
    return match_name(words[0], pool), 1


def _likeness(bare: str, name: str) -> float:
    """How alike what was typed is to a name, to one piece of it, or to the
    start of either (0-1): "bager" is a near miss of the start of
    "BadgerLove", not of the whole of it."""
    candidates = set()
    for whole in [_plain(name)] + _pieces(name):
        if whole:
            candidates.update({whole, whole[:len(bare)], whole[:len(bare) + 1]})
    return max((difflib.SequenceMatcher(None, bare, other).ratio()
                for other in candidates if other), default=0.0)


# ------------------------------------------------------------ what was typed

@dataclass(frozen=True)
class Request:
    player: str                       # what was typed for the name
    rank: Optional[str]               # the rank named, None when none was


def read_rank(word, rank_names: Iterable[str]) -> Optional[str]:
    """The rank one typed word (or several) names, or None."""
    want = _folded(word)
    if not want:
        return None
    names = list(rank_names)
    for name in names:
        if _folded(name) == want:
            return name
    if len(want) < RANK_PREFIX_MIN:
        return None
    hits = [name for name in names if _folded(name).startswith(want)]
    return hits[0] if len(hits) == 1 else None


def read_request(words: Sequence[str], rank_names: Iterable[str]) -> Optional[Request]:
    """``!mod`` followed by ``words``: the name typed and the rank, if one
    was named at the end.  None when there is no name."""
    words = [word for word in words if word]
    if not words:
        return None
    names = list(rank_names)
    # The longest run of last words that is a rank's whole name ("Super Moderator").
    for start in range(1, len(words)):
        tail = " ".join(words[start:])
        exact = next((name for name in names if _folded(name) == _folded(tail)), None)
        if exact is not None:
            return Request(" ".join(words[:start]), exact)
    if len(words) > 1:
        rank = read_rank(words[-1], names)
        if rank is not None:
            return Request(" ".join(words[:-1]), rank)
    return Request(" ".join(words), None)


# ----------------------------------------------------------- who may do what

def _powers(roster: ModRoster, name) -> Optional[frozenset]:
    """The commands ``name`` holds; None = the owner, who may do anything."""
    if name is None:
        return None
    rank = roster.rank_of(name)
    return rank.permissions if rank is not None else frozenset()


def give_problem(roster: ModRoster, giver, target: str, rank_name: str) -> Optional[str]:
    """Why ``giver`` may not give ``target`` that rank (None = they may).
    ``giver`` None is the owner (the phone page)."""
    rank = next((r for r in roster.ranks() if r.name == rank_name), None)
    if rank is None:
        return f"No rank called {rank_name}."
    mine = _powers(roster, giver)
    if mine is None:
        return None
    if not rank.permissions <= mine:
        return f"You can't give {rank.name}: it has commands you don't."
    return _above_problem(roster, mine, target)


def take_problem(roster: ModRoster, taker, target: str) -> Optional[str]:
    """Why ``taker`` may not take ``target``'s rank away (None = they may)."""
    mine = _powers(roster, taker)
    if mine is None:
        return None
    return _above_problem(roster, mine, target)


def _above_problem(roster: ModRoster, mine: frozenset, target: str) -> Optional[str]:
    held = roster.rank_of(target)
    if held is not None and not held.permissions <= mine:
        return f"{chat_markup.safe_name(target)} is {held.name}: above your rank."
    return None


# ---------------------------------------------------------------- what to say

def shown(text: str, colour: Optional[bool] = None) -> str:
    """What goes to the game: as written on a server with the long chat patch
    (colour codes show there), the plain words on a stock one."""
    colour = extended_chat() if colour is None else colour
    return text if colour else chat_markup.visible(text)


def _filled(template: str, player: str, rank: str, colour: Optional[bool]) -> str:
    text = template.replace("{player}", chat_markup.safe_name(player)).replace("{rank}", rank)
    return " ".join(shown(text, colour).split())


def _fits(text: str, limit: int) -> bool:
    return len(text) <= limit and len(text.split()) <= MAX_CHAT_TOKENS


def render_line(template: str, player: str, rank: str, limit: Optional[int] = None,
                colour: Optional[bool] = None) -> str:
    """The announcement with the name and the rank filled in, fit for one chat
    line.  The name is never cut; a line too long for this name becomes the
    short one."""
    limit = chat_limit() if limit is None else limit
    text = _filled(template or DEFAULT_LINE, player, rank, colour)
    return text if _fits(text, limit) else now_line(player, rank, limit, colour)


def now_line(player: str, rank: str, limit: Optional[int] = None,
             colour: Optional[bool] = None) -> str:
    """"Badger is now Moderator": the short line (and the whole of it when the
    announcement is switched off)."""
    return _short(SHORT_LINE, player, rank, limit, colour)


def gone_line(player: str, rank: str, limit: Optional[int] = None,
              colour: Optional[bool] = None) -> str:
    """"Badger is no longer Moderator", after !unmod."""
    return _short(GONE_LINE, player, rank, limit, colour)


def _short(template: str, player: str, rank: str, limit: Optional[int],
           colour: Optional[bool]) -> str:
    limit = chat_limit() if limit is None else limit
    for in_colour in ((colour, False) if colour is not False else (False,)):
        text = _filled(template, player, rank, in_colour)
        if _fits(text, limit):
            return text
    return chat_markup.safe_name(player)[:limit]


def line_problem(template: str, longest_name: int = 16, longest_rank: int = 9,
                 limit: Optional[int] = None, colour: Optional[bool] = None) -> Optional[str]:
    """Plain-words warning for the settings box, or None when the line is fine."""
    limit = chat_limit() if limit is None else limit
    # Measured as sent: typed curly quotes / long dashes made plain (wire_text).
    template = wire_text.fold((template or "").strip())
    if not template:
        return "Empty: the standard line will be used."
    if "{player}" not in template:
        return "No {player} in the line, so nobody will know who it is about."
    bad_tag = chat_markup.tag_problem(template.replace("{player}", "").replace("{rank}", ""))
    if bad_tag:
        return bad_tag
    worst = len(_filled(template, "x" * longest_name, "x" * longest_rank, colour))
    if worst > limit:
        return (f"Too long for one chat line with a {longest_name}-letter name "
                f"({worst} of {limit}); a short line will be sent instead.")
    if len(template.split()) > MAX_CHAT_TOKENS:
        return f"{len(template.split())} words - the server takes {MAX_CHAT_TOKENS} at most."
    return None


def saying_problem(text: str, limit: Optional[int] = None,
                   colour: Optional[bool] = None) -> Optional[str]:
    limit = chat_limit() if limit is None else limit
    text = wire_text.fold((text or "").strip())
    if not text:
        return None
    bad_tag = chat_markup.tag_problem(text)
    if bad_tag:
        return bad_tag
    text = " ".join(shown(text, colour).split())      # codes count only where they are sent
    if len(text) > limit:
        return f"Too long for one chat line ({len(text)} of {limit}): it will not be said."
    if len(text.split()) > MAX_CHAT_TOKENS:
        return f"{len(text.split())} words - the server takes {MAX_CHAT_TOKENS} at most: it will not be said."
    return None


def pick_saying(sayings: Iterable[str], rng: Optional[random.Random] = None,
                last: Optional[str] = None, limit: Optional[int] = None,
                colour: Optional[bool] = None) -> Optional[str]:
    """One saying that fits a chat line, as it is sent (``shown``); not the
    one said last time when there is another; None when there is none."""
    usable = [" ".join(str(row).split()) for row in sayings]
    usable = [" ".join(shown(row, colour).split()) for row in usable
              if row and saying_problem(row, limit, colour) is None]
    usable = [row for row in usable if row]
    if not usable:
        return None
    choices = [row for row in usable if row != last] or usable
    return (rng or random).choice(choices)


def choices_line(names: Sequence[str], limit: Optional[int] = None) -> str:
    """"Which one: A, B?" for several players who fit what was typed."""
    limit = chat_limit() if limit is None else limit
    shown = [chat_markup.safe_name(name) for name in names]
    text = "Which one: " + ", ".join(shown) + "?"
    while len(text) > limit and len(shown) > 2:
        shown.pop()
        text = "Which one: " + ", ".join(shown) + ", ...?"
    return text if len(text) <= limit else "More than one player fits that name."


__all__ = [
    "DEFAULT_LINE", "DEFAULT_SAYINGS", "GrantConfig", "MODERATOR", "NameMatch", "Request",
    "choices_line", "give_problem", "gone_line", "line_problem", "match_name", "now_line",
    "pick_saying", "read_rank", "read_request", "render_line", "saying_problem", "shown",
    "take_problem",
]
