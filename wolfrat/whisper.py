"""Private replies: "unknown command" and "not allowed for your rank" go to
the one player who typed it, not the whole server (Dale, 2026-09-23).

Joint Ops has no whisper command, but its script language does: inside
``PLOOP ... END`` (once per player) ``ptext("...")`` sends a chat line to that
player only.  The text is fixed when the script compiles, so the lines live in
server.wac; WolfRAT only pulls the trigger.

The trigger is the game's own per-player script flags, ``pisvar(i)`` /
``psetvar(i)`` (i <= 16; psetvar can only set 1).  WolfRAT sets the "say" flag
on the player's slot; the script whispers and sets the "done" flag; WolfRAT
sees "done" and clears both.  The flags are wiped with the whole slot on
every map change, so nothing lingers.

G249 is this block's "are you there?" slot (WolfRAT writes 3, the block
answers 4), the same handshake the lightning add-on uses on G250.  Until the
block answers on the current map - it is compiled when a map loads - and
whenever the server is not on this PC, the caller falls back to public chat.

Addresses and how each was found: WolfRAT vault, Systems/Memory Map.md.

Fixed private lines (2026-12-16, !mycmd silent on NY).  When the private-line
helper (rank_tone.py) cannot go into the server - on NY the TAC mod's onHook
holds the game call it needs - !mycmd, !mmr and the private welcome fall back
to lines written into this same block.  ``ptext`` only takes text fixed when
the script compiles (OpenNova src/formats/mission/wac.cpp:169: one Text
parameter), so WolfRAT writes the answers it may need as a small table: each
entry its own say flag (TABLE_SAY_FLAGS), one shared done flag.  The script
forms are exactly the ones above (two-term ``if pisvar .. and not pisvar``,
``ptext``, ``psetvar``, ``if eq(G249, n) then set(G249, m)``), each ptext at
most 63 characters (server_wac.WAC_STRING_MAX).  The block says which table
it compiled (G249 = TABLE_ASK -> TABLE_BASE + its number), and WolfRAT only
whispers an entry whose text is exactly what it wants to say now, in the
table the server has running: a table changed mid-map waits for the next map
and never sends old text.  No table is written while the helper works.
Flags 5-12: no per-player flag is used by any of the 69 map scripts in the
London server folder (checked 2026-12-16; maps packed in .pff: unverified).
"""

from __future__ import annotations

import re
import struct
import time
import zlib
from typing import Callable, Iterable, Optional

from wolfrat import server_wac

BEGIN = "// >>> WolfRAT whispers (written by WolfRAT - change it in WolfRAT, not here)"
END = "// <<< WolfRAT whispers"
_SECTION_RE = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END) + r"[^\n]*\n?", re.DOTALL)

UNKNOWN, DENIED = "unknown", "denied"
# kind -> (say flag, done flag, colour, text).  Flags 13-16: the top of the
# game's 0-16 range, clear of the low numbers map scripts use.
MESSAGES = {
    UNKNOWN: (13, 14, "ff8000", "That command does not exist on this server."),
    DENIED: (15, 16, "ff4040", "Your rank is not allowed to use that command."),
}

PING_VAR = 0x00C6BA40 + 4 * 249          # G249
PING, PONG = 3, 4

# The fixed-line table (see the module text).
TABLE_SAY_FLAGS = (5, 6, 7, 8, 9, 10, 11)
TABLE_DONE = 12
TABLE_ASK, TABLE_BASE = 5, 1000           # G249: 5 -> 1000 + the table's number
TABLE_LINES = 3                           # lines per entry (the chat shows three)
LINE_LIMIT = server_wac.WAC_STRING_MAX    # 63, colour codes count
_TABLE_NO_RE = re.compile(r"^// table (\d+)$", re.M)
_ENTRY_KEY_RE = re.compile(r"^// fixed lines (\d+): (.*)$", re.M)
_ENTRY_LINE_RE = re.compile(
    r'^if pisvar\((\d+)\) and not pisvar\(' + str(TABLE_DONE) + r'\) then\nptext\("([^"\n]*)"\)$',
    re.M)
CAPACITY_VA, SLOTPTR_VA, SLOT_STRIDE = 0x24C0CA4, 0x24C0CA8, 0x188E8
NAME_OFFSET, NAME_LEN, FLAGS_OFFSET = 40, 32, 0x188
PROBE_SECONDS = 3.0
GIVE_UP_SECONDS = 20.0                   # dead in the spawn screen: the loop skips them


def entry_problem(lines: Iterable[str]) -> Optional[str]:
    """Why these lines cannot be a table entry, or None."""
    lines = list(lines)
    if not lines:
        return "no lines"
    if len(lines) > TABLE_LINES:
        return f"more than {TABLE_LINES} lines"
    for line in lines:
        problem = server_wac.text_problem(line)
        if problem:
            return problem
    return None


def clean_table(table) -> tuple:
    """((key, (line, ...)), ...): entries that can go in the script, at most
    one per say flag, the first of any repeated text kept."""
    out, seen = [], set()
    for key, lines in table or ():
        lines = tuple(str(line) for line in lines)
        # a script comment: plain letters only (a rank name is the owner's)
        key = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in " ".join(str(key).split()))[:40]
        if lines in seen or entry_problem(lines):
            continue
        seen.add(lines)
        out.append((key, lines))
        if len(out) == len(TABLE_SAY_FLAGS):
            break
    return tuple(out)


def table_number(table) -> int:
    """1..899: which table a block holds (its text decides)."""
    text = "\n".join("\n".join(lines) for _key, lines in table)
    return 1 + zlib.crc32(text.encode("latin-1", "replace")) % 899


def build_section(table=()) -> str:
    table = clean_table(table)
    lines = [BEGIN,
             "// Replies only the player who typed the command sees.",
             "// G249: 3 = are you there? -> 4",
             "if eq(G249, 3) then",
             "set(G249, 4)",
             "endif"]
    if table:
        number = table_number(table)
        lines += ["// Fixed private lines, used while WolfRAT's private-line helper is not",
                  f"// in the server. G249: {TABLE_ASK} = which table? -> {TABLE_BASE} + its number",
                  f"// table {number}"]
        lines += [f"// fixed lines {flag}: {key}"
                  for flag, (key, _l) in zip(TABLE_SAY_FLAGS, table)]
        lines += [f"if eq(G249, {TABLE_ASK}) then",
                  f"set(G249, {TABLE_BASE + number})",
                  "endif"]
    lines.append("PLOOP")
    for say, done, colour, text in MESSAGES.values():
        lines += [f"if pisvar({say}) and not pisvar({done}) then",
                  f'ptext("<c{colour}>{text}")',
                  f"psetvar({done})",
                  "endif"]
    for flag, (_key, entry) in zip(TABLE_SAY_FLAGS, table):
        for i, text in enumerate(entry):
            lines += [f"if pisvar({flag}) and not pisvar({TABLE_DONE}) then",
                      f'ptext("{text}")']
            if i == len(entry) - 1:
                lines.append(f"psetvar({TABLE_DONE})")
            lines.append("endif")
    return "\n".join(lines + ["END", END]) + "\n"


def parse_table(section: str) -> tuple[int, tuple]:
    """(table number, table) of a block's text; (0, ()) when it has none."""
    found = _TABLE_NO_RE.search(section or "")
    if not found:
        return 0, ()
    keys = {int(flag): key for flag, key in _ENTRY_KEY_RE.findall(section)}
    lines: dict = {}
    for flag, text in _ENTRY_LINE_RE.findall(section):
        lines.setdefault(int(flag), []).append(text)
    table = tuple((keys.get(flag, str(flag)), tuple(lines[flag]))
                  for flag in TABLE_SAY_FLAGS if flag in lines)
    return int(found.group(1)), table


def read_table(server_dir) -> tuple[int, tuple]:
    """The table in server.wac's block now: (number, table), (0, ()) if none."""
    try:
        found = _SECTION_RE.search(server_wac._read(server_dir))
    except server_wac.ServerWacError:
        return 0, ()
    return parse_table(found.group(0)) if found else (0, ())


def install(server_dir, table=None) -> str:
    """Put (or refresh) our block in server.wac: "added", "updated" or "unchanged".
    Everything else in the file is kept.  ``table`` None keeps the fixed
    lines the block holds now; () takes them out."""
    body = server_wac._read(server_dir)
    if table is None:
        found = _SECTION_RE.search(body)
        table = parse_table(found.group(0))[1] if found else ()
    section = build_section(table)
    if _SECTION_RE.search(body):
        new = _SECTION_RE.sub(lambda _m: section, body, count=1)
        result = "updated"
    else:
        if body and not body.endswith("\n"):
            body += "\n"
        new = body + ("\n" if body else "") + section
        result = "added"
    if new == body:
        return "unchanged"
    server_wac._write(server_dir, new)
    return result


def installed(server_dir) -> bool:
    try:
        return bool(_SECTION_RE.search(server_wac._read(server_dir)))
    except server_wac.ServerWacError:
        return False


class Whisperer:
    """``memory()`` returns a writable handle to the server, or None."""

    def __init__(self, memory: Callable[[], object], clock: Callable[[], float] = time.monotonic):
        self._memory = memory
        self._clock = clock
        self._answer: Optional[bool] = None       # None = not asked yet on this handle
        self._ping_pending = False
        self._table_pending = False
        self._next_probe = 0.0
        self._pending: list = []                  # (slot address, say, done, give up at)
        # The fixed-line table the server runs (0 = none / not known yet), and
        # every table WolfRAT knows: number -> {lines: say flag}.
        self.table_live = 0
        self._tables: dict = {}

    # ---- plumbing ------------------------------------------------------------
    def _dword(self, mem, address: int) -> int:
        return struct.unpack("<i", mem.read(address, 4))[0]

    def available(self) -> bool:
        return self._answer is True

    def learn_table(self, table) -> int:
        """Remember a table written to (or found in) server.wac; its number."""
        table = clean_table(table)
        if not table:
            return 0
        number = table_number(table)
        self._tables[number] = {lines: flag for flag, (_k, lines) in zip(TABLE_SAY_FLAGS, table)}
        return number

    def can_whisper_lines(self, lines) -> bool:
        """These exact lines are in the table the server runs now."""
        return (self.available() and tuple(lines)
                in self._tables.get(self.table_live, {}))

    def whisper_lines(self, name: str, lines) -> bool:
        """Whisper fixed lines from the table to ``name``.  False = not in the
        table the server runs, block not loaded, player not found, or a fixed
        whisper to that player still waiting."""
        lines = tuple(lines)
        if not self.can_whisper_lines(lines):
            return False
        flag = self._tables[self.table_live][lines]
        mem = self._memory()
        if mem is None:
            return False
        try:
            slot = self._slot_of(mem, name)
            if slot is None:
                return False
            if any(s == slot and d == TABLE_DONE for s, _say, d, _g in self._pending):
                return False                       # one fixed whisper at a time per player
            mem.write(slot + FLAGS_OFFSET + TABLE_DONE, b"\x00")
            mem.write(slot + FLAGS_OFFSET + flag, b"\x01")
        except Exception:
            return False
        self._pending.append((slot, flag, TABLE_DONE, self._clock() + GIVE_UP_SECONDS))
        return True

    def _slot_of(self, mem, name: str) -> Optional[int]:
        capacity = self._dword(mem, CAPACITY_VA)
        base = self._dword(mem, SLOTPTR_VA)
        if not base or not 0 < capacity <= 256:
            return None
        wanted = name.strip().lower()
        for index in range(capacity):
            slot = base + index * SLOT_STRIDE
            head = mem.read(slot, NAME_OFFSET + NAME_LEN)
            if not head[4]:
                continue
            slot_name = head[NAME_OFFSET:NAME_OFFSET + NAME_LEN].split(b"\0", 1)[0]
            if slot_name.decode("latin-1", "replace").strip().lower() == wanted:
                return slot
        return None

    # ---- the public side ---------------------------------------------------------
    def whisper_to(self, name: str, kind: str) -> bool:
        """Whisper ``kind`` to ``name``.  False = use public chat instead."""
        if kind not in MESSAGES or not self.available():
            return False
        mem = self._memory()
        if mem is None:
            return False
        say, done, _colour, _text = MESSAGES[kind]
        try:
            slot = self._slot_of(mem, name)
            if slot is None:
                return False
            mem.write(slot + FLAGS_OFFSET + done, b"\x00")
            mem.write(slot + FLAGS_OFFSET + say, b"\x01")
        except Exception:
            return False
        self._pending.append((slot, say, done, self._clock() + GIVE_UP_SECONDS))
        return True

    def tick(self) -> None:
        """Call often (every ~0.25 s): clears flags the script has answered and
        asks the block whether it is loaded on this map."""
        mem = self._memory()
        if mem is None:
            self._answer, self._ping_pending, self._pending = None, False, []
            self._table_pending, self.table_live = False, 0
            return
        now = self._clock()
        keep = []
        for slot, say, done, give_up in self._pending:
            try:
                answered = mem.read(slot + FLAGS_OFFSET + done, 1)[0] != 0
                if answered or now >= give_up:
                    mem.write(slot + FLAGS_OFFSET + say, b"\x00")
                    mem.write(slot + FLAGS_OFFSET + done, b"\x00")
                    continue
            except Exception:
                continue
            keep.append((slot, say, done, give_up))
        self._pending = keep
        if now < self._next_probe:
            return
        self._next_probe = now + PROBE_SECONDS
        try:
            value = self._dword(mem, PING_VAR)
            if self._table_pending:
                # Which fixed-line table did this map compile?  An older block
                # (or one without a table) leaves the question unanswered.
                self._table_pending = False
                self.table_live = (value - TABLE_BASE
                                   if TABLE_BASE < value < TABLE_BASE + 1000 else 0)
            if self._ping_pending:
                self._ping_pending = False
                if value == PONG:
                    self._answer = True
                    mem.write(PING_VAR, struct.pack("<i", TABLE_ASK))
                    self._table_pending = True
                    return
                if value == PING:
                    self._answer = False          # nobody picked it up: not loaded on this map
                    self.table_live = 0
            if value in (0, PING, PONG, TABLE_ASK) or TABLE_BASE <= value < TABLE_BASE + 1000:
                mem.write(PING_VAR, struct.pack("<i", PING))
                self._ping_pending = True
        except Exception:
            self._answer, self._ping_pending, self._table_pending = None, False, False
            self.table_live = 0
