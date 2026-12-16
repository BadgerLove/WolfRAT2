"""Killing spree, spree ended and lead lines in colour (Dale, 2026-11-29).  No Qt.

Dale: the same spree messages, "a hell of a lot better" to look at, and the
lead announcer too ("pretty boring as well, all white").

How a line reaches the players (SpreeTab._say):

* WolfRAT on the server's PC with the helper loaded (rank_tone.py, the same one
  the Sett notices, the private welcome and !mycmd use): the line goes to every
  player through the helper.  That path skips the game's 59-character cut and
  its colour strip (vault Chat System.md, "Private lines from WolfRAT's helper"),
  so colour and 118 characters work on any server, stock or TAC.
* Otherwise the old way, admin CHAT SEND: 118 with colour when the Long chat
  box is ticked (a long-chat server), else the plain words cut to 59.

Colour codes count towards the 118 (Dale, 2026-11-19, settled): ``<cRRGGBB>``
is 9 characters, ``<co>`` 4.  A line that does not fit loses colour codes from
its end first, then is cut.

Plain lines (every default, and admins' own lines like Dale's 7 steps) are
coloured as they are sent (auto_spree / auto_lead); a line with colour codes of
its own goes out as written.  ``{player}``, ``{killer}`` and ``{team}`` take
their team's colour (Joint Ops light blue, Rebels red, no team cyan).  Any
``<`` / ``>`` in a player name becomes ``(`` / ``)`` (chat_markup.safe_name).
"""

from __future__ import annotations

import random
import re
from typing import Iterable, Optional

from wolfrat import chat_markup

HELPER_LIMIT = 118            # the client keeps 119 a line (Chat_AddMessageChannel1 0x4985D0)

BASE = "c0c0c0"               # the words
TEAM_COLOURS = {1: "40c0ff", 2: "ff3030"}   # Joint Ops, Rebels
NO_TEAM = "00ffff"            # a name with no team known (Deathmatch, co-op bots)
NUMBER = "ffff00"             # scores and zone names in lead lines
CALLOUT = "ff8000"            # "Lead change!", "first zone!"
ENDED = "ff3030"              # spree ended


def c(hex_colour: str) -> str:
    return f"<c{hex_colour}>"


_B = c(BASE)

# ---- Killing sprees ----------------------------------------------------------------
# The saved lines stay the plain words (the settings file is shared with older
# WolfRATs, which send them as typed: a coloured line there is cut at 59 with the
# codes counted).  Colour goes on as a line is sent (auto_spree / auto_lead);
# a line with colour codes of its own is sent exactly as written.
SPREE_DEFAULTS = {
    3: ">>> {player} is on a KILLING SPREE! (3 Kills) <<<",
    5: ">>> {player} is on a RAMPAGE! (5 Kills) <<<",
    7: ">>> {player} is UNSTOPPABLE! (7 Kills) <<<",
    10: ">>> {player} is GODLIKE! (10 Kills) <<<",
}
SPREE_ADD = ">>> {player} is LEGENDARY! <<<"
# The spree word's colour climbs with the step (Dale's server has 7 steps, 3..25).
STEP_COLOURS = ("00ff00", "ffff00", "ff8000", "ff3030", "ff40ff", "8080ff", "00ffff")

# ---- Spree ended (new in 2.10.33; only new WolfRATs read these keys) ----------------
SPREE_END_WITH_KILLER = "{killer} ended {player}'s {kills}-kill spree"
SPREE_END_WITHOUT = "{player}'s {kills}-kill spree is over"
SPREE_END_MIN = 3

# ---- Advance and Secure lines (they were in app.py) --------------------------------
# Fits 59 with a 15-letter name, Charlie and 'Joint Ops' on a stock server (10 #19).
ZONE_LINE_PLAYER = "{player} takes {zone} for {team}: first zone!"
ZONE_LINE_TEAM = "{team} take {zone} - first zone of the map!"
LEAD_LINES = [
    "{team} take the lead! ({owned} of {total} zones)",
    "The {team} are now in front - {owned} of {total} zones",
    "Lead change! {team} hold {owned} of {total}",
    "{team} push ahead - {owned} zones to their name",
]

_CAPS_RE = re.compile(r"\b[A-Z][A-Z'!]+(?:\s+[A-Z][A-Z'!]+)*(?![a-z])")
_NUMBER_RE = re.compile(r"\{(?:owned|total|score|other|zone)\}(?:-\{(?:other)\})?"
                        r"(?: (?:of \{total\}(?: zones\b)?|(?:flags?|goals?|kills?|zones?)\b))?")
_CALLOUT_RE = re.compile(r"Lead change!|New leader:|take the lead!|first (?:flag|goal|zone)\b(?: of the map)?!?",
                         re.IGNORECASE)
_ENDED_RE = re.compile(r"\{kills\}-kill spree")


def _no_brackets(text: str) -> str:
    return text.replace("<", "(").replace(">", ")")


def auto_spree(template: str, step: int = 0) -> str:
    """A plain spree line in colour: the arrows round it go, the words grey, the
    CAPITAL words in the step's colour (``step`` 0 = the first step).  A line
    with colour codes comes back as it is."""
    if has_colour(template):
        return template
    text = _no_brackets(re.sub(r"^[\s<>]+|[\s<>]+$", "", template))
    colour = c(STEP_COLOURS[min(max(step, 0), len(STEP_COLOURS) - 1)])
    return _B + _CAPS_RE.sub(lambda m: f"{colour}{m.group(0)}{_B}", text)


def auto_lead(template: str) -> str:
    """A plain lead / zone / spree-ended line in colour: words grey, scores and
    zones yellow, "Lead change!" and "first flag" orange, "{kills}-kill spree" red.
    A line with colour codes comes back as it is."""
    if has_colour(template):
        return template
    text = _no_brackets(template.strip())
    out, pos = [], 0
    spans = []
    for regex, colour in ((_ENDED_RE, ENDED), (_CALLOUT_RE, CALLOUT), (_NUMBER_RE, NUMBER)):
        for m in regex.finditer(text):
            if not any(m.start() < e and s < m.end() for s, e, _c in spans):
                spans.append((m.start(), m.end(), colour))
    for s, e, colour in sorted(spans):
        out.append(text[pos:s])
        out.append(f"{c(colour)}{text[s:e]}{_B}")
        pos = e
    out.append(text[pos:])
    return _B + "".join(out)


_TOKEN_RE = re.compile(r"<(c[0-9a-fA-F]{6}|co)>|\{(player|killer|team)\}", re.IGNORECASE)


def has_colour(text: str) -> bool:
    return bool(chat_markup.TAG_RE.search(text or ""))


def team_colour(team) -> str:
    try:
        return TEAM_COLOURS.get(int(team), NO_TEAM)
    except (TypeError, ValueError):
        return NO_TEAM


def colour_names(template: str, colours: dict) -> str:
    """Put ``{player}`` / ``{killer}`` / ``{team}`` in their colour (``colours``:
    placeholder name -> hex) and go back to the colour that was in force after
    each one.  A template with no colour codes of its own comes back unchanged."""
    if not has_colour(template) or not colours:
        return template
    out, pos, current = [], 0, None
    for match in _TOKEN_RE.finditer(template):
        out.append(template[pos:match.start()])
        pos = match.end()
        tag, name = match.group(1), match.group(2)
        if tag:
            tag = tag.lower()
            current = None if tag == "co" else tag[1:]
            out.append(match.group(0))
            continue
        hex_colour = colours.get(name.lower())
        if not hex_colour:
            out.append(match.group(0))
            continue
        back = c(current) if current else "<co>"
        out.append(f"{c(hex_colour)}{match.group(0)}{back}")
    out.append(template[pos:])
    return "".join(out)


def tidy(line: str) -> str:
    """Drop colour codes that do nothing: one followed straight by another, one
    that sets the colour already in force, one at the very end."""
    parts = []                          # (is_tag, text)
    pos = 0
    for match in chat_markup.TAG_RE.finditer(line):
        if match.start() > pos:
            parts.append((False, line[pos:match.start()]))
        parts.append((True, match.group(0)))
        pos = match.end()
    if pos < len(line):
        parts.append((False, line[pos:]))
    kept, current = [], None
    for index, (is_tag, text) in enumerate(parts):
        if not is_tag:
            kept.append(text)
            continue
        follows = parts[index + 1:]
        if not follows or follows[0][0]:
            continue                    # at the end, or straight before another code
        colour = None if text.lower() == "<co>" else text[2:-1].lower()
        if colour == current:
            continue
        current = colour
        kept.append(text)
    return "".join(kept)


def fit(line: str, limit: int) -> str:
    """``line`` within ``limit`` characters: colour codes go from the end first
    (the words keep the colour before them), then the words are cut."""
    line = tidy(line)
    while len(line) > limit:
        tags = list(chat_markup.TAG_RE.finditer(line))
        if not tags:
            return _cut_words(line, limit)
        last = tags[-1]
        line = tidy(line[:last.start()] + line[last.end():])
    return line


def _cut_words(text: str, limit: int) -> str:
    """``text`` within ``limit``, cut after a whole word when one ends in the
    second half (10 #19: 'first zon', 'KILLING SPREE! (3 K')."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rstrip().rfind(" ")
    if text[limit:limit + 1] != " " and space >= limit // 2:
        cut = cut[:space]
    return cut.rstrip()


def render(line: str, limit: int, colour: bool) -> str:
    """What is sent: in colour within ``limit``, or the plain words within it."""
    if colour:
        return fit(line, limit)
    return _cut_words(chat_markup.visible(line), limit)


def fits(line: str, limit: int, colour: bool) -> bool:
    shown = tidy(line) if colour else chat_markup.visible(line)
    return len(shown) <= limit


def choose(lines: Iterable[str], limit: int, colour: bool,
           rng: Optional[random.Random] = None) -> str:
    """A random one of the filled ``lines`` that fits as written; the shortest,
    made to fit, when none does.  '' when there are none."""
    lines = [line for line in lines if line and line.strip()]
    if not lines:
        return ""
    rng = rng or random.Random()
    whole = [line for line in lines if fits(line, limit, colour)]
    if whole:
        return render(rng.choice(whole), limit, colour)
    shortest = min(lines, key=lambda line: len(render(line, 10 ** 6, colour)))
    return render(shortest, limit, colour)


def fill(template: str, values: dict, colours: Optional[dict] = None) -> str:
    """Colour the names, then put the values in (names made chat-safe)."""
    line = colour_names(template, colours or {})
    for key, value in values.items():
        text = str(value)
        if key in ("player", "killer"):
            text = chat_markup.safe_name(text)
        line = line.replace("{" + key + "}", text)
    return line


__all__ = [
    "HELPER_LIMIT", "SPREE_DEFAULTS", "SPREE_ADD", "SPREE_END_WITH_KILLER", "SPREE_END_WITHOUT",
    "SPREE_END_MIN", "ZONE_LINE_PLAYER", "ZONE_LINE_TEAM", "LEAD_LINES", "auto_spree", "auto_lead",
    "colour_names", "tidy", "fit", "render", "fits", "choose", "fill", "team_colour",
]
