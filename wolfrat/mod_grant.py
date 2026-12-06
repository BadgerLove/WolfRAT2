"""!mod and !unmod: giving somebody a rank, or taking it away, from the game chat.

    !mod Badger Moderator        Badger gets the Moderator rank
    !mod Badger                  the same (Moderator when no rank is typed)
    !unmod Badger                Badger holds no rank any more

Pure rules, no Qt (same idea as mod_ranks.py and mod_entrance.py).  The Mods
tab asks here who was meant, whether the person typing may do it, and what to
say; it does the saving, the chat and the lightning itself.

The rules, in the order they matter:

* Off until the owner switches it on (``GrantConfig.enabled``).  The command
  is also a tick-box on the Ranks page ("mod" in mod_ranks.py), off for every
  rank but Admin, which always has every command.
* Nobody hands out more than they hold: the rank given may only have commands
  the person typing has too, and a moderator who holds commands the typer
  does not have cannot be changed or removed by them.  The owner (the phone
  page) may do anything.
* The player is found by what was typed: the whole name, the start of it, a
  piece of it, the same without dashes and dots, or a near miss ("bager").
  Two players who fit equally well are both named and nothing is done.
* The last word is the rank when it names one ("Moderator", or the start of
  exactly one rank name).  Admin is never guessed from a few letters: it has
  to be typed in full.
"""

from __future__ import annotations

import difflib
import random
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from wolfrat import chat_markup
from wolfrat.admin_commands import MAX_CHAT_TOKENS, chat_limit
from wolfrat.mod_ranks import ADMIN, MODERATOR, ModRoster

DEFAULT_LINE = "{player} has been granted {rank} powers!"
# One is said after the announcement, picked at random.  Film lines, short
# enough for one chat line on a stock server (59 characters).
DEFAULT_SAYINGS = (
    "Unlimited power!",                                  # Revenge of the Sith
    "With great power comes great responsibility.",      # Spider-Man
    "The Force is strong with this one.",                # Star Wars
    "By the power of Grayskull!",                        # Masters of the Universe
    "I am the law!",                                     # Judge Dredd
    "There's a new sheriff in town.",                    # 48 Hrs.
    "You shall not pass!",                               # The Fellowship of the Ring
)
MAX_SAYINGS = 60
NEAR_MISS = 0.72          # how alike a typed name must be to count as a near miss
NEAR_TIE = 0.05           # two near misses this close together: ask which one
RANK_PREFIX_MIN = 3       # letters of a rank name that are enough to mean it


@dataclass
class GrantConfig:
    enabled: bool = False             # !mod / !unmod work at all
    announce: bool = True             # say it in chat when somebody is given a rank
    lightning: bool = True            # ...after a crack of lightning
    line: str = DEFAULT_LINE
    sayings: list = field(default_factory=lambda: list(DEFAULT_SAYINGS))

    @classmethod
    def from_dict(cls, data) -> "GrantConfig":
        data = data if isinstance(data, dict) else {}
        cfg = cls()
        cfg.enabled = bool(data.get("enabled", cfg.enabled))
        cfg.announce = bool(data.get("announce", cfg.announce))
        cfg.lightning = bool(data.get("lightning", cfg.lightning))
        line = data.get("line")
        if isinstance(line, str) and line.strip():
            cfg.line = " ".join(line.split())
        sayings = data.get("sayings")
        if isinstance(sayings, list):
            # An empty list is a choice: the announcement with no saying after it.
            cfg.sayings = [" ".join(str(row).split()) for row in sayings
                           if str(row).strip()][:MAX_SAYINGS]
        return cfg

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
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


def _plain(text) -> str:
    """Letters and digits only: "FMJ-BadgerLove" and "fmj badgerlove" read the same."""
    return re.sub(r"[^0-9a-z]+", "", _folded(text))


def _pieces(name) -> list:
    return [piece for piece in re.split(r"[^0-9a-z]+", _folded(name)) if piece]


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
    hits = [name for name in names
            if _folded(name).startswith(want) and _folded(name) != _folded(ADMIN)]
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

def render_line(template: str, player: str, rank: str, limit: Optional[int] = None) -> str:
    """The announcement with the name and the rank filled in, fit for one chat
    line.  The name is never cut; a line too long for this name becomes the
    short one."""
    limit = chat_limit() if limit is None else limit
    player = chat_markup.safe_name(player)
    text = (template or DEFAULT_LINE).replace("{player}", player).replace("{rank}", rank).strip()
    if len(text) <= limit and len(text.split()) <= MAX_CHAT_TOKENS:
        return text
    short = f"{player} is now {rank}."
    return short if len(short) <= limit else player[:limit]


def line_problem(template: str, longest_name: int = 16, longest_rank: int = 9,
                 limit: Optional[int] = None) -> Optional[str]:
    """Plain-words warning for the settings box, or None when the line is fine."""
    limit = chat_limit() if limit is None else limit
    template = (template or "").strip()
    if not template:
        return "Empty: the standard line will be used."
    if "{player}" not in template:
        return "No {player} in the line, so nobody will know who it is about."
    bad_tag = chat_markup.tag_problem(template.replace("{player}", "").replace("{rank}", ""))
    if bad_tag:
        return bad_tag
    worst = len(template.replace("{player}", "x" * longest_name).replace("{rank}", "x" * longest_rank))
    if worst > limit:
        return (f"Too long for one chat line with a {longest_name}-letter name "
                f"({worst} of {limit}); a short line will be sent instead.")
    if len(template.split()) > MAX_CHAT_TOKENS:
        return f"{len(template.split())} words - the server takes {MAX_CHAT_TOKENS} at most."
    return None


def saying_problem(text: str, limit: Optional[int] = None) -> Optional[str]:
    limit = chat_limit() if limit is None else limit
    text = (text or "").strip()
    if not text:
        return None
    bad_tag = chat_markup.tag_problem(text)
    if bad_tag:
        return bad_tag
    if len(text) > limit:
        return f"Too long for one chat line ({len(text)} of {limit}): it will not be said."
    if len(text.split()) > MAX_CHAT_TOKENS:
        return f"{len(text.split())} words - the server takes {MAX_CHAT_TOKENS} at most: it will not be said."
    return None


def pick_saying(sayings: Iterable[str], rng: Optional[random.Random] = None,
                last: Optional[str] = None, limit: Optional[int] = None) -> Optional[str]:
    """One saying that fits a chat line, not the one said last time when there
    is another; None when there is none."""
    usable = [" ".join(str(row).split()) for row in sayings]
    usable = [row for row in usable if row and saying_problem(row, limit) is None]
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
    "choices_line", "give_problem", "line_problem", "match_name", "pick_saying",
    "read_rank", "read_request", "render_line", "saying_problem", "take_problem",
]
