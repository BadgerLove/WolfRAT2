"""Who said a chat line: one rule for every reader (review 2026-12-15, pattern 11).

The server writes a player's chat as "Name: words".  Before this module every
reader (mod commands, map votes, player commands, the bad-words filter, the
balance volunteers, the Bans tab's history, the phone's chat view) cut the line
at a colon and believed whatever stood in front of it.  So:

- ``a: !1``, ``b: !1`` from one player counted as several voters;
- a player named ``Dale: !kick Ham x`` saying "hello" ran ``!kick Ham`` as Dale;
- the wrapped tail of a long line, ``  Dale: !next``, ran as Dale.

The rule here:

1. The speaker is the LONGEST name of a player on the server that the line
   starts with, followed by a colon.  A line whose front matches nobody on the
   server has no speaker (``None``): it is never a command and nobody's vote.
2. A line that starts with two spaces is the rest of the line before it (the
   game wraps a long line on its own chat screen and starts every wrapped part
   with two spaces: vault ``Systems/Memory Map.md`` 530-532, Kong.c
   ``Chat_AddMessageChannel1`` @0x4985D0 L163076-163152).  It never has a
   speaker of its own.
3. Names are compared letter for letter, except that any letter outside plain
   English matches any other such letter: the admin port reads names as ASCII
   with a replacement mark and the server's memory reads them as Latin-1
   (review pattern 10), so the same player can arrive spelled both ways.

The core (``ServerManager._apply_chat``) applies this once per line and puts
``speaker`` / ``said`` / ``continued`` on every chat message; readers use those
and never split the text themselves.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence

CONTINUATION = "  "      # the game's mark for the wrapped part of a long line


def is_continuation(line: str) -> bool:
    """True for the wrapped tail of the line before it."""
    return str(line).startswith(CONTINUATION)


def _fold(text: str) -> str:
    """Letters outside plain English (and the replacement mark) as one '?'."""
    return "".join(ch if " " <= ch < "\x7f" else "?" for ch in text)


def player_names(players: Iterable) -> list[str]:
    """The names in a player list (legacy dicts or PlayerEntry objects)."""
    names = []
    for player in players or ():
        if isinstance(player, dict):
            name = player.get("name", "")
        else:
            name = getattr(player, "name", "")
        name = str(name or "")
        if name.strip():
            names.append(name)
    return names


def split_speaker(
    line: str,
    names: Sequence[str],
    candidates: Sequence[str] = (),
) -> tuple[Optional[str], str]:
    """``(speaker, words)`` for one chat line.

    ``names``: the players on the server now.  ``candidates``: other names that
    may start a line (players who left a moment ago): they take part in the
    longest-match so that a departed player named ``Dale: x`` is not read as
    Dale, but a line matched to one of them has no speaker.

    No match: ``(None, line)``.  A wrapped tail: ``(None, line)`` as well (the
    caller knows whose line it continues; see ``ServerManager._apply_chat``).
    """
    text = str(line or "")
    if is_continuation(text):
        return None, text
    folded = _fold(text)
    on_server = {_fold(name) for name in names}
    best = None
    for name in list(names) + [c for c in candidates if c not in names]:
        key = _fold(name)
        if not key.strip() or not folded.startswith(key):
            continue
        rest = folded[len(key):]
        gap = len(rest) - len(rest.lstrip(" "))
        if not rest[gap:gap + 1] == ":":
            continue
        if best is None or len(key) > len(best[0]):
            best = (key, name, len(key) + gap + 1)
    if best is None:
        return None, text
    key, name, end = best
    if key not in on_server:
        return None, text            # the longest fit is someone who has left
    return name, text[end:].strip()


def looks_spoken(line: str) -> bool:
    """True when a line could be a player's (a name and a colon in front).

    Lines without a colon are console / WolfRAT lines: they never need the
    player list to be read."""
    text = str(line or "")
    return not is_continuation(text) and ":" in text and bool(text.split(":", 1)[0].strip())


def speaker_of(message) -> Optional[str]:
    """The checked speaker of a chat message from the core, or None.

    WolfRAT's own lines and wrapped tails never have one."""
    if not isinstance(message, dict) or message.get("own") or message.get("continued"):
        return None
    speaker = message.get("speaker")
    return str(speaker) if speaker else None


def said_of(message) -> str:
    """The words after the speaker's name (the whole line if no speaker)."""
    if not isinstance(message, dict):
        return ""
    said = message.get("said")
    if said is None:
        said = message.get("text", "")
    return str(said or "")


def speaker_and_said(message, players: Iterable = ()) -> tuple[Optional[str], str]:
    """``(speaker, words)`` of a chat message.

    Messages from the server manager carry ``speaker`` / ``said`` already.  A
    message built by hand (tests, a caller that skipped the core) gets the same
    rule against ``players``: a name on the list, longest first; never the
    words before a colon.  WolfRAT's own lines and wrapped tails: no speaker."""
    if not isinstance(message, dict):
        return None, ""
    text = str(message.get("text", "") or "")
    if message.get("own") or message.get("continued") or is_continuation(text):
        return None, said_of(message)
    if "speaker" in message:
        return speaker_of(message), said_of(message)
    return split_speaker(text, player_names(players))


def resolve(text: str, players: Iterable) -> tuple[Optional[str], str]:
    """``split_speaker`` against a player list: for callers that hold a bare
    line (tests, the phone).  Chat from the server already carries
    ``speaker`` / ``said``: use ``speaker_of`` / ``said_of`` for those."""
    return split_speaker(text, player_names(players))


__all__ = [
    "CONTINUATION", "is_continuation", "player_names", "split_speaker",
    "looks_spoken", "speaker_of", "said_of", "speaker_and_said", "resolve",
]
