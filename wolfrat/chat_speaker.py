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
3. Names are compared exactly, letter for letter, accents and case included
   (review-1215 verify N-B3: ``Josè`` is never ``José``).  The admin
   port and the server's memory both read a name as Latin-1, one byte a
   letter (review pattern 10, ``wire_text.CODEC``; ``jo_players`` /
   ``memory_feed`` name reads), so the same player always arrives spelled the
   same way.  When two different names fit a line equally well, the line has
   no speaker.

The core (``ServerManager._apply_chat``) applies this once per line and puts
``speaker`` / ``said`` / ``continued`` on every chat message; readers use those
and never split the text themselves.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence

CONTINUATION = "  "      # the game's mark for the wrapped part of a long line
# A player name is at most 31 bytes: the slot's 32-byte name field with its
# NUL (jo_players NAME_LEN; OpenNova docs divergence-ledger D-NET-1299, the
# name copied 31 bytes deep).
MAX_NAME = 31


def is_continuation(line: str) -> bool:
    """True for the wrapped tail of the line before it."""
    return str(line).startswith(CONTINUATION)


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
    on_server = {str(name) for name in names}
    best = None
    tie = False
    for name in list(names) + [c for c in candidates if c not in names]:
        key = str(name)
        if not key.strip() or not text.startswith(key):
            continue
        rest = text[len(key):]
        gap = len(rest) - len(rest.lstrip(" "))
        if not rest[gap:gap + 1] == ":":
            continue
        if best is None or len(key) > len(best[0]):
            best, tie = (key, len(key) + gap + 1), False
        elif len(key) == len(best[0]) and key != best[0]:
            tie = True                # two different names fit equally: nobody's
    if best is None or tie:
        return None, text
    key, end = best
    if key not in on_server:
        return None, text            # the longest fit is someone who has left
    return key, text[end:].strip()


def looks_spoken(line: str) -> bool:
    """True when a line could be a player's (a name and a colon in front).

    Lines without a colon are console / WolfRAT lines: they never need the
    player list to be read.  Nor does a line whose first colon comes later
    than any name can end (verify C7: it held the chat behind it for a list)."""
    text = str(line or "")
    if is_continuation(text) or ":" not in text:
        return False
    front = text.split(":", 1)[0]
    return bool(front.strip()) and len(front.rstrip(" ")) <= MAX_NAME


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
