"""Every line WolfRAT says to players: its colour and its way out.  No Qt.

Review 2026-12-15, 17-core pattern 3: most public lines went out plain white,
because there was no shared send path that put a colour on them.  Now every
public line goes through ``app.say_public`` (which uses this module), and
every private line through ``coloured`` before the helper queues it.

The rules (the same as SpreeTab._say had, now for every line):

1. A line with no colour code of its own gets its tone's colour (``TONES``).
   A line that has codes is sent as written.  ``KEEP`` = send exactly as
   written, coloured or not: owner-typed lines (Chat Send box, phone) and
   lines Dale approved exactly as they are (white included).
2. Through the chat helper when it is loaded (``route``): colour and 118
   characters on any server, stock or long-chat.  Only for a line that fits
   one helper line; a longer one goes the admin way and is split.
3. Otherwise admin CHAT SEND: in colour on a long-chat server (codes count
   towards the 118, settled 2026-11-19), the plain words on a stock one (a
   stock server drops the codes: chat_markup).  The splitter keeps the 59 /
   118 characters and 23 words a line and carries the colour onto a second
   piece (protocol._split_chat_message).

A stock server with WolfRAT on another PC cannot show colour at all (no
helper there): that is the game's limit, not a fault.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional

from wolfrat import announce_lines, chat_markup, wire_text

# ---- tones: the colour a line gets when it has none of its own ------------------
INFO = "info"          # timed messages, server news, weather / sky, lists
WELCOME = "welcome"    # welcomes, where-from
VOTE = "vote"          # map votes, skip votes
REPLY = "reply"        # answers to players' chat commands, moderator lines
WARN = "warn"          # warnings: idle, bad words, filters, auto-moderation
PUNISH = "punish"      # removed: kicked, banned
ADMIN = "admin"        # what an admin did by hand (kick / ban / swap / mix)
BALANCE = "balance"    # team balance
KEEP = None            # exactly as written

TONES = {
    INFO: "40c0ff",      # light blue
    WELCOME: "00ff00",   # green
    VOTE: "ffff00",      # yellow
    REPLY: "00ffff",     # cyan
    WARN: "ff8000",      # orange (auto_balance.NOTICE_COLOUR)
    PUNISH: "ff3030",    # red
    ADMIN: "ff80c0",     # pink
    BALANCE: "ff8000",   # orange, as the auto-balance warnings already are
}

HELPER_LIMIT = announce_lines.HELPER_LIMIT


def has_colour(text: str) -> bool:
    """True when some words of the line are in a colour.  A code at the very
    end, or only <co>, colours nothing (review-1215 verify C3: such a line
    counted as coloured and went out white)."""
    return any(colour and part.strip()
               for colour, part in chat_markup.segments(str(text or "")))


def coloured(text: str, tone: Optional[str] = INFO) -> str:
    """``text`` with its tone's colour in front when it has no colour code of
    its own.  ``KEEP`` (None) or a line with codes: unchanged."""
    text = str(text or "")
    if tone is KEEP or not text.strip() or has_colour(text):
        return text
    colour = TONES.get(tone, TONES[INFO])
    return f"<c{colour}>{text}"


def for_admin(text: str, extended: bool, keep: bool = False) -> str:
    """What goes to admin CHAT SEND: the coloured line on a long-chat server,
    the plain words on a stock one.  ``keep``: exactly as written."""
    if keep:
        return text
    if extended:
        return announce_lines.tidy(text)
    return chat_markup.visible(text)          # the splitter squeezes the spaces


def for_helper(text: str) -> Optional[str]:
    """The line for the chat helper (one line, colour kept), or None when it
    is longer than one helper line (it then goes the admin way, split)."""
    line = announce_lines.tidy(wire_text.fold(text))
    if not chat_markup.visible(line).strip() or len(line) > HELPER_LIMIT:
        return None
    return line


class Route:
    """The chat helper, as the main window wires it (rank_tone.RankTone).
    Not wired (tests, server on another PC) = admin chat only."""

    def __init__(self) -> None:
        self.ready: Callable[[], bool] = lambda: False
        self.line: Callable[[str, str, bool], bool] = lambda _name, _text, _everyone: False
        self.players: Callable[[], Iterable[str]] = lambda: ()

    def reset(self) -> None:
        self.__init__()

    def helper_ready(self) -> bool:
        try:
            return bool(self.ready())
        except Exception:
            return False

    def to_everyone(self, text: str, about: Optional[str] = None) -> Optional[str]:
        """Send ``text`` to every player through the helper.  The line sent, or
        None (not ready, too long, nobody to send it through: use admin chat).
        The helper sends through a player on the server: ``about`` first."""
        if not self.helper_ready():
            return None
        line = for_helper(text)
        if line is None:
            return None
        try:
            names = [str(n) for n in self.players() or () if str(n).strip()]
        except Exception:
            names = []
        anchors = ([about] if about else []) + [n for n in names if n != about]
        for anchor in anchors[:3]:
            try:
                if self.line(anchor, line, True):
                    return line
            except Exception:
                continue
        return None


route = Route()
