"""Text on the admin link: what the game accepts, one place (review 2026-12-15,
17-core pattern 10).  No Qt.

What the game does with the bytes (sources):

* CHAT SEND copies the bytes as they are, no check on their values:
  ``CAdminServer_HandleChatCommand @0x404AC0`` (Kong.c 39465-39487).
* The admin tokenizer breaks words on the code page's space class only:
  ``CAdminServer_DispatchCommand @0x406720`` (Kong.c 40627-40652), ``isspace``
  under ``setlocale(".ACP")``; on a single-byte page that is 0x09-0x0D, 0x20
  and 0xA0 (OpenNova ``net/novaworld-net-re.md`` D-NET-382, D-NET-478).
  Unverified at that exact call site.
* A player's name arrives as his code page's bytes, one byte a letter
  (D-NET-661): a Polish "l with stroke" is cp1250 0xB3, a French e-acute cp1252 0xE9.
* The font draws by unsigned byte (``fonts/fnt-re.md`` D-FNT-4).  Which
  picture each byte from 0x80 up shows is UNVERIFIED (the font art was not
  checked): whatever it is, it is the same picture the scoreboard shows for
  a name holding that byte.

So WolfRAT reads every server byte as one Latin-1 character (Latin-1 is the
one Python code page that maps all 256 bytes and back exactly), and sends
text as Latin-1 bytes.  A name read from the server goes back byte for byte.

Text people type (owner lines, moderator lines pasted from Word / ChatGPT) can
hold characters with no byte at all: curly quotes, long dashes, "...", the
Polish l-stroke typed as Unicode.  ``fold`` turns those into the nearest plain
form ('Dale’s' -> "Dale's", '—' -> '-', 'ł' -> 'l') so the line is
sent instead of refused.  Typed curly quotes are NOT sent as cp1252 bytes
0x91-0x94, because what the font draws there is unverified.

Only NUL, CR and LF are still refused (the wire's own terminators).
"""
from __future__ import annotations

import re
import unicodedata

CODEC = "latin-1"

# Typed typography -> its plain form.  Everything here is outside Latin-1
# except the no-break space, which the game's tokenizer treats as a space.
_FOLD = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
    "ʼ": "'", "ʹ": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
    "―": "-", "−": "-", "⁃": "-",
    "…": "...",
    "•": "*", "‣": "*", "●": "*",
    "€": "EUR", "™": "TM",
    " ": " ", " ": " ", " ": " ", " ": " ", " ": " ",
    " ": " ", " ": " ", " ": " ", " ": " ", " ": " ",
    " ": " ", " ": " ", "　": " ",
    "​": "", "‌": "", "‍": "", "⁠": "", "﻿": "",
    # Letters with no Unicode decomposition (NFKD leaves them as they are).
    "Ł": "L", "ł": "l", "Đ": "D", "đ": "d",
    "Ħ": "H", "ħ": "h", "ı": "i", "Œ": "OE", "œ": "oe",
    "Ŧ": "T", "ŧ": "t", "Ŋ": "N", "ŋ": "n",
    "ĸ": "k", "ŉ": "n", "ſ": "s",
    # An unknown letter from an older WolfRAT's saved name (U+FFFD).
    "�": "?",
}

# The game's word breaks (see the module docstring): Python's own split()
# also breaks on 0x1C-0x1F and 0x85, which the game keeps inside a word.
_GAME_SPACE = " \t\n\x0b\x0c\r\xa0"
_GAME_SPLIT_RE = re.compile("[" + re.escape(_GAME_SPACE) + "]+")

FORBIDDEN = "\x00\r\n"


def from_wire(raw: bytes) -> str:
    """Server bytes as text: one character per byte, exact both ways."""
    return bytes(raw).decode(CODEC)


def _fold_char(ch: str) -> str:
    mapped = _FOLD.get(ch)
    if mapped is not None:
        return mapped
    if ord(ch) <= 0xFF:
        return ch
    decomposed = "".join(c for c in unicodedata.normalize("NFKD", ch)
                         if not unicodedata.combining(c))
    out = "".join(_FOLD.get(c, c) for c in decomposed)
    try:
        out.encode(CODEC)
    except UnicodeEncodeError:
        return "?"
    return out


def fold(text: str) -> str:
    """``text`` with every character the game has no byte for replaced by its
    nearest plain form.  Latin-1 characters (names read from the server,
    e-acute, u-umlaut typed) are left exactly as they are, except the no-break
    space, which becomes a plain space."""
    text = str(text)
    try:
        text.encode(CODEC)
    except UnicodeEncodeError:
        return "".join(_fold_char(ch) for ch in text).replace(" ", " ")
    return text.replace(" ", " ") if " " in text else text


def to_wire(text: str) -> bytes:
    """``text`` folded and encoded for the admin link.  Never raises on a
    character; ValueError only for NUL / CR / LF."""
    folded = fold(text)
    if any(ch in folded for ch in FORBIDDEN):
        raise ValueError("text for the server cannot contain NUL or line breaks")
    return folded.encode(CODEC)


def check(text: str) -> bytes:
    """The wire bytes of ``text`` WITHOUT folding: the last gate before a
    packet.  ValueError naming the first character the game has no byte for."""
    try:
        return str(text).encode(CODEC)
    except UnicodeEncodeError as error:
        bad = str(text)[error.start]
        raise ValueError(
            f"the game cannot take the character {bad!r} (U+{ord(bad):04X}); "
            "WolfRAT changes such characters to plain ones before sending"
        ) from error


def words(text: str) -> list:
    """``text`` split the way the game's admin tokenizer splits it."""
    return [part for part in _GAME_SPLIT_RE.split(str(text)) if part]


def changed(text: str) -> bool:
    """True when ``fold`` would change ``text`` (worth a warning)."""
    return fold(text) != str(text)


def problem(text: str) -> str:
    """'' when ``text`` goes to the game exactly as typed; else one plain
    sentence for the owner saying what will be sent instead."""
    text = str(text or "")
    if any(ch in text for ch in FORBIDDEN):
        return "A line can't hold a line break."
    folded = fold(text)
    if folded == text:
        return ""
    swaps = []
    for ch in dict.fromkeys(text):
        new = fold(ch)
        if new != ch:
            shown = "a space" if new == " " else (f"'{new}'" if new else "nothing")
            swaps.append(f"'{ch}' -> {shown}" if ch.strip() else f"a special space -> {shown}")
    detail = ", ".join(swaps[:6]) + (" ..." if len(swaps) > 6 else "")
    return (f"The game has no letter for some characters, so they will be sent as plain "
            f"ones ({detail}). It will be sent as: {folded}")


def lines(text: str) -> list:
    """A server reply split into lines on CR / LF only.  ``str.splitlines``
    would also break on 0x85 and 0x1C-0x1E, which a Latin-1 name can hold."""
    return re.split(r"\r\n|\r|\n", str(text))
