"""Which of the jo-server-patches the game server's exe carries.  No Qt.

Reads the server's jointops.exe FILE (the one the running server was started
from) and game.cfg.  Every check looks at the same bytes the patch scripts in
github.com/BadgerLove/jo-server-patches assert, and answers on / off / "cannot
tell" (a build WolfRAT does not know).  Read-only: nothing is ever written.

Two answers also read the RUNNING server when WolfRAT has it open: the speed
and the mission memory.  A hook DLL (binkw32.dll) can set the memory at
start-up without touching the exe, and a swapped file only counts after a
restart, so the live value is the one in use.  Rows never name the DLL: an
admin only needs the number.

Dale 2026-09-26: "even I sometimes think 'are we on 125 hertz?'" - and most
admins are missing the admin-port crash fix.  2026-09-27: the FMJ server had
quietly dropped from 1 GB to 512 MB after a binkw32.dll swap.
"""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass
from typing import Callable, Optional

# read(address, size) -> bytes, or None / an exception when it cannot
LiveRead = Callable[[int, int], Optional[bytes]]

DOCS = "https://github.com/BadgerLove/jo-server-patches/blob/main/docs/patches/"

GOOD, BAD, WARN, INFO, UNKNOWN = "good", "bad", "warn", "info", "unknown"


@dataclass(frozen=True)
class Finding:
    key: str
    title: str
    level: str          # GOOD / BAD / WARN / INFO / UNKNOWN
    detail: str         # one short line, the admin's words
    doc: str = ""       # "What is this?" page
    short: str = ""     # the headline's words, e.g. "125 Hz"


# The build stamp (PE TimeDateStamp) of Joint Ops 1.7.5.7: every exe copy on the
# FMJ box carries it, the Steam copy too (review 2026-12-15, 13 copies).
BUILD_STAMP_1757 = 0x4A692D23
CUT_SHORT = "the file is cut short - a broken download or an interrupted copy?"


class Exe:
    """Byte reads by virtual address, from the PE section table."""

    def __init__(self, data: bytes):
        self.data = data
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            raise ValueError("not a Windows exe")
        self.stamp = struct.unpack_from("<I", data, pe + 8)[0]
        count = struct.unpack_from("<H", data, pe + 6)[0]
        first = pe + 24 + struct.unpack_from("<H", data, pe + 20)[0]
        base = struct.unpack_from("<I", data, pe + 24 + 28)[0]
        self.characteristics = struct.unpack_from("<H", data, pe + 22)[0]
        self._sections = []
        for i in range(count):
            vs, va, rs, ro = struct.unpack_from("<IIII", data, first + i * 40 + 8)
            if ro + rs > len(data):
                # review 2026-12-15 (01-server 36): a cut-short exe raised IndexError /
                # ValueError deep in the checks; every real copy's sections fit the file.
                raise ValueError(CUT_SHORT)
            self._sections.append((base + va, max(vs, rs), ro, rs))

    def read(self, va: int, size: int) -> Optional[bytes]:
        for start, span, raw_off, raw_size in self._sections:
            if start <= va and va + size <= start + span:
                rel = va - start
                if rel + size > raw_size:
                    return None
                data = self.data[raw_off + rel: raw_off + rel + size]
                return data if len(data) == size else None
        return None

    def is_(self, va: int, hex_bytes: str) -> bool:
        want = bytes.fromhex(hex_bytes)
        return self.read(va, len(want)) == want

    def inside(self, va: int) -> bool:
        """True when ``va`` is in one of the exe's own sections.  A jump or call
        that leaves them goes into code a hook DLL put in memory at start-up."""
        return any(start <= va < start + span for start, span, _o, _s in self._sections)


def read_cfg(folder: str) -> dict:
    """game.cfg as {lower-case key: value text}; {} if missing."""
    try:
        with open(os.path.join(folder, "game.cfg"), encoding="latin-1") as handle:
            text = handle.read()
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*([A-Za-z_][\w]*)\s*=\s*\"?([^\"\r\n]*?)\"?\s*$", line)
        if m:
            out[m.group(1).lower()] = m.group(2).strip()
    return out


def _cfg_int(cfg: dict, key: str) -> Optional[int]:
    try:
        return int(float(cfg[key]))
    except (KeyError, ValueError, OverflowError, TypeError):
        return None


def cfg_not_a_number(cfg: dict, key: str) -> str:
    """The line's text when game.cfg has the key but not a usable number
    ('seven', 'inf'); '' when it is a number or not there at all."""
    if key in cfg and _cfg_int(cfg, key) is None:
        return cfg[key]
    return ""


def _live(read: Optional[LiveRead], va: int, size: int) -> Optional[bytes]:
    if read is None:
        return None
    try:
        data = read(va, size)
    except Exception:
        return None
    return data if data is not None and len(data) == size else None


def _branch_target(code: Optional[bytes], at: int) -> Optional[int]:
    """Where a 5-byte E8 call / E9 jmp at ``at`` goes; None if it is neither."""
    if not code or len(code) < 5 or code[0] not in (0xE8, 0xE9):
        return None
    return (at + 5 + struct.unpack("<i", code[1:5])[0]) & 0xFFFFFFFF


def _hooked(exe: "Exe", live: Optional[LiveRead], va: int) -> bool:
    """The running server's call / jmp at ``va`` goes outside the exe: a hook
    DLL (onHook) took that spot over when the server started."""
    target = _branch_target(_live(live, va, 5), va)
    return target is not None and not exe.inside(target)


def _now_and_next(now: Optional[str], on_disk: Optional[str]) -> tuple:
    """(detail, value in use): the running server wins; files only count
    after a restart, so say so when they differ."""
    if now is None:
        return on_disk, on_disk
    if on_disk is None or on_disk == now:
        return now, now
    return f"{now} now - {on_disk} after the next server restart", now


# ---- the checks --------------------------------------------------------------

def _two_way(exe: Exe, va: int, off: str, on: str) -> Optional[bool]:
    if exe.is_(va, on):
        return True
    if exe.is_(va, off):
        return False
    return None


ADMIN_FIX_VA, ADMIN_FIX_ON = 0x4056E6, bytes.fromhex("c1e00690")


def admin_fix_live(live: Optional[LiveRead]) -> bool:
    """True when the running server has the fix in memory (a hook DLL can add
    it at start-up to an exe that does not carry it)."""
    return _live(live, ADMIN_FIX_VA, 4) == ADMIN_FIX_ON


def check_admin_crash(exe: Exe, live: Optional[LiveRead] = None) -> Finding:
    state = _two_way(exe, ADMIN_FIX_VA, "03c003c0", "c1e00690")
    doc = DOCS + "01-admin-port-crash-fix.md"
    title = "Admin-port crash fix"
    if state:
        return Finding("admin_crash", title, GOOD, "In. The server no longer crashes when admin tools connect.", doc)
    if state is False and admin_fix_live(live):
        return Finding("admin_crash", title, GOOD,
                       "In (added when the server starts). The server no longer crashes when "
                       "admin tools connect.", doc)
    if state is False:
        return Finding("admin_crash", title, BAD,
                       "MISSING. WolfRAT talks to this port all day; without the fix the server "
                       "can crash (the empty-server SYSDUMP).", doc)
    return Finding("admin_crash", title, UNKNOWN, "Cannot tell on this build.", doc)


KILL_LIST_VA, KILL_LIST_ON = 0x504C2B, bytes.fromhex("80e200")


def check_kill_list(exe: Exe, live: Optional[LiveRead] = None) -> Finding:
    state = _two_way(exe, KILL_LIST_VA, "80e201", "80e200")
    doc = DOCS + "14-spectator-chat-server.md"
    title = "Kill List crash fix"
    if state:
        return Finding("kill_list", title, GOOD, "In. Players do not crash when a spectator leaves.", doc)
    if state is False and _live(live, KILL_LIST_VA, 3) == KILL_LIST_ON:
        # onHook's SpectatorHost writes the same byte at start-up ("row flags @0x504C2B")
        return Finding("kill_list", title, GOOD, "In (added when the server starts). Players do not "
                       "crash when a spectator leaves.", doc)
    if state is False:
        return Finding("kill_list", title, WARN,
                       "Missing. Players with the Kill List open can crash when a spectator leaves.", doc)
    return Finding("kill_list", title, UNKNOWN, "Cannot tell on this build.", doc)


SPEED_VA = 0x4C4B13
RATES = {0x01: 125, 0x02: 64, 0x04: 32}
SPEED_WORDS = {125: "125 Hz", 64: "64 Hz", 32: "32 Hz"}   # no "normal speed": admins do not need it (Dale)


def server_speed(exe: Exe) -> Optional[int]:
    value = exe.read(SPEED_VA, 1)
    return RATES.get(value[0]) if value else None


def speed_site_ok(exe: Exe) -> bool:
    """The speed is `mov eax, N` (N = send hold-off) in every build.  True for
    any sane N, so an exe on a setting WolfRAT has no name for is still patchable."""
    site = exe.read(SPEED_VA - 1, 5)
    return bool(site) and site[0] == 0xB8 and site[2:] == bytes(3) and 1 <= site[1] <= 16


def hole_skip(exe: Exe) -> Optional[bool]:
    hook = exe.read(0x626954, 6)
    if hook is None:
        return None
    if hook == bytes.fromhex("8b8fb8070000"):
        return False
    if hook[0] == 0xE9:
        target = 0x626954 + 5 + struct.unpack("<i", hook[1:5])[0]
        # A jump anywhere else is someone else's code (review 2026-12-15, 01-server 32):
        # "cannot tell", never "MISSING".
        return True if 0x794000 <= target < 0x795000 else None
    return None


# The setting is one branch of NapiNPServer_GetSendHoldoffTicks @0x4C4AB0 (kong.c):
# a game hosted in LAN mode takes its rate from lanmode in game.cfg, NovaWorld mode
# uses 12, and only the other network modes use this byte (review 2026-12-15,
# 01-server 15).  Which mode the running server is in is not read (it lives on a
# per-session struct, not at a fixed address), so the row says so.
SPEED_SCOPE = "Not used when the server is hosted as a LAN or NovaWorld game (those set their own rate)."


def _speed_words(byte: Optional[bytes]) -> Optional[str]:
    """'125 Hz' etc.; a value read but with no name is said as it is
    (review 2026-12-15, 01-server 33), never swapped for the file's."""
    if byte is None:
        return None
    hz = RATES.get(byte[0])
    return SPEED_WORDS[hz] if hz else f"Unknown (send hold-off {byte[0]})"


def check_speed(exe: Exe, live: Optional[LiveRead] = None) -> Finding:
    """Always one of 32 / 64 / 125 Hz or Unknown (Dale 2026-09-27)."""
    doc = DOCS + "07-packet-send-rate.md"
    now = _speed_words(_live(live, SPEED_VA, 1))
    on_disk = SPEED_WORDS.get(server_speed(exe))
    detail, hz = _now_and_next(now, on_disk)
    if hz is None:
        return Finding("speed", "Server speed", UNKNOWN, "Unknown.", doc, "Unknown Hz")
    if hz.startswith("Unknown"):
        return Finding("speed", "Server speed", INFO, detail + ".", doc, "Unknown Hz")
    level = GOOD if hz == SPEED_WORDS[125] else INFO
    return Finding("speed", "Server speed", level, f"{detail}. {SPEED_SCOPE}", doc, hz.split(" (")[0])


# Spaghetti's cave has two settings: queued packets before a skip, and how far
# behind the missing one must be.  8 / 64 is his original (the 64 Hz version);
# 6 / 32 is the FMJ tuning for 125 Hz (2026-07-11), where 64 packets is a 512 ms stall.
HOLE_REORDER_VA, HOLE_LAG_VA = 0x794E0A, 0x794E1A
HOLE_VERSIONS = {(8, 64): 64, (6, 32): 125}


def hole_skip_version(exe: Exe) -> Optional[tuple]:
    """(reorder, lag) settings of the hole-skip cave, None if it is not in."""
    if not hole_skip(exe):
        return None
    reorder, lag = exe.read(HOLE_REORDER_VA, 1), exe.read(HOLE_LAG_VA, 1)
    return (reorder[0], lag[0]) if reorder and lag else None


# ---- Smart Resend: the JOTAC network patch in onHook (2026-10-28) -------------
# Three hooks, all added when the server starts (onHook's NetResend):
#   the reorder-queue walk  0x626954  stale-head guard (OpenNova D-NET-810)
#   the resend call         0x6239B6  resend de-dup (one resend per packet per 80 ms)
#   the NACK call           0x6269CE  NACK pacing (off by default)
# It replaces what hole-skip was for: on the 125 Hz test the cave fired ~20 times a
# minute, 80% of them on stale copies, and froze the host for 15 s; with the guard
# on it fired 0-2 times and the worst stall was under 1 s (RESULTS-125Hz.md).
RESEND_WALK_VA, RESEND_CALL_VA, RESEND_NACK_VA = 0x626954, 0x6239B6, 0x6269CE
_RESEND_LOG = re.compile(r"NetResend: StaleHeadGuard (\d+), ResendDedup (\d+), NackPace (\d+)")


def smart_resend_hooks(exe: Exe, live: Optional[LiveRead]) -> Optional[bool]:
    """True = the running server has the Smart Resend hooks, False = it has not,
    None = WolfRAT cannot read the running server.

    Only the walk hook counts (review 2026-12-15, 01-server 23): the stale-head
    guard lives there, and a foreign hook at one of the two call sites alone is
    not Smart Resend."""
    if _live(live, RESEND_WALK_VA, 5) is None:
        return None
    return _hooked(exe, live, RESEND_WALK_VA)


def smart_resend_settings(folder: str) -> Optional[tuple]:
    """(stale-head guard, resend de-dup, NACK pacing) as onHook logged them when
    this server started (onhook.log in the server folder); None if not logged."""
    try:
        with open(os.path.join(folder, "onhook.log"), encoding="latin-1", errors="replace") as handle:
            found = _RESEND_LOG.findall(handle.read())
    except OSError:
        return None
    return tuple(int(v) for v in found[-1]) if found else None


def check_smart_resend(exe: Exe, folder: str = "", live: Optional[LiveRead] = None) -> Optional[Finding]:
    """None when WolfRAT has no running server to look at (the hooks only exist there)."""
    hooks = smart_resend_hooks(exe, live)
    if not hooks:
        # No row at all on a server without it (review 2026-12-15, 01-server 47):
        # a retail owner has nothing to do with a TAC network patch.
        return None
    title = "Smart Resend (JOTAC network patch)"
    settings = smart_resend_settings(folder) if folder else None
    if settings and not settings[0]:
        return Finding("smart_resend", title, WARN,
                       "In, but the stale-head guard is off (onhook.cfg NetStaleHeadGuardEnabled 0): "
                       "players can freeze when a packet is lost. Set it to 1 and restart the server.")
    if settings:
        dedup = "on" if settings[1] else "off"
        return Finding("smart_resend", title, GOOD,
                       f"In (added when the server starts): stale-head guard on, resend de-dup {dedup}. "
                       "Players do not freeze when a packet is lost.")
    return Finding("smart_resend", title, GOOD,
                   "In (added when the server starts). Players do not freeze when a packet is lost.")


def _live_hole_settings(exe: Exe, live: Optional[LiveRead]) -> Optional[tuple]:
    """The hole-skip cave's settings in the running server when a hook DLL put the
    cave there at start-up (onHook's NetHoleSkip); None if there is no cave."""
    if exe.read(0x794DF0, 6) == bytes.fromhex("8b8fb8070000"):
        return None                                 # the exe carries it: the file answers
    head = _live(live, 0x794DF0, 6)
    reorder, lag = _live(live, HOLE_REORDER_VA, 1), _live(live, HOLE_LAG_VA, 1)
    if head != bytes.fromhex("8b8fb8070000") or not reorder or not lag:
        return None
    return reorder[0], lag[0]


def check_hole_skip(exe: Exe, live: Optional[LiveRead] = None, resend: Optional[bool] = None) -> Finding:
    """Dale 2026-09-27: 64 Hz does not work without it, 125 Hz needs the 125 version.
    Dale 2026-11-22: Smart Resend replaced it - with Smart Resend in, hole-skip is
    not needed and must never show red.  ``resend`` is True only when the Smart
    Resend row is green (its guard on): with the guard off this row judges
    hole-skip on its own (review 2026-12-15, 01-server 23)."""
    state = hole_skip(exe)
    hz = server_speed(exe)
    doc = DOCS + "09-nwu-hole-skip.md"
    title = "Hole-skip (players do not freeze on a lost packet)"
    if resend:
        backup = " Hole-skip is still on as a backup." if state or _live_hole_settings(exe, live) else ""
        return Finding("hole_skip", title, GOOD,
                       "Not needed: Smart Resend handles lost packets." + backup, doc)
    if not state:
        settings = _live_hole_settings(exe, live)
        if settings:
            made_for = HOLE_VERSIONS.get(settings)
            words = (f"{made_for} Hz version" if made_for else "custom settings %d / %d" % settings)
            if made_for and hz in (64, 125) and made_for != hz:
                return Finding("hole_skip", title, WARN,
                               f"In (added when the server starts), but the {made_for} Hz version on a "
                               f"{hz} Hz server.", doc)
            return Finding("hole_skip", title, GOOD, f"In (added when the server starts, {words}).", doc)
    if state:
        settings = hole_skip_version(exe)
        made_for = HOLE_VERSIONS.get(settings)
        if made_for is None:
            return Finding("hole_skip", title, GOOD, "In (custom settings %d / %d)." % settings
                           if settings else "In.", doc)
        if hz in (64, 125) and made_for != hz:
            return Finding("hole_skip", title, WARN,
                           f"In, but the {made_for} Hz version on a {hz} Hz server. "
                           f"The Patcher can switch it to the {hz} Hz version.", doc)
        return Finding("hole_skip", title, GOOD, f"In ({made_for} Hz version).", doc)
    if state is False:
        if hz in (64, 125):
            return Finding("hole_skip", title, BAD,
                           f"MISSING at {hz} Hz. Players can freeze in place when a packet is lost.", doc)
        return Finding("hole_skip", title, INFO, "Not in - not needed at 32 Hz.", doc)
    return Finding("hole_skip", title, UNKNOWN, "Cannot tell on this build.", doc)


_FPS_ON = (
    (0x52B85E, "a1440755028935081f4e02909090909090"),
    (0x52B89F, "c1e004"),
    (0x52B8CA, "c1e204"),
    (0x52B75C, "ff1554047c00"), (0x52B798, "ff1554047c00"), (0x52B8B8, "ff1554047c00"),
    (0x52BA7E, "ff1554047c00"), (0x52BA95, "8b1d54047c00"),
)
_FPS_OFF = (
    (0x52B85E, "33c0390544075502" "8935081f4e02" "0f95c0"),
    (0x52B89F, "c1e008"),
    (0x52B8CA, "c1e208"),
)


KNOWN_FPS = {7: "~125 FPS", 8: "~112 FPS", 16: "62.5 FPS"}     # measured, patch 11's table


def fps_for(ms: int) -> str:
    if ms <= 0:
        return "no limit"
    return KNOWN_FPS.get(ms) or f"about {round(1000 / (ms + 0.9))} FPS"


# The game's own frame counter (Game_MainLoop @0x52B630, kong.c): the average FPS
# over the last ~2 s, refreshed by the main loop.  The game's accounting rounds to
# 4 ms steps, so it is an "about" figure.
FPS_AVG_VA = 0x24E1F10


def live_fps(live: Optional[LiveRead]) -> Optional[int]:
    raw = _live(live, FPS_AVG_VA, 4)
    fps = struct.unpack("<I", raw)[0] if raw else 0
    return fps if 0 < fps < 2000 else None


def check_fps(exe: Exe, cfg: dict, live: Optional[LiveRead] = None) -> Finding:
    found = _check_fps(exe, cfg)
    fps = live_fps(live)
    if fps is None or found.level == UNKNOWN:
        return found
    # The figure is in live_stamp, so the page re-checks when it changes and "now"
    # stays true (review 2026-12-15, 01-server 33).
    return Finding(found.key, found.title, found.level,
                   found.detail.rstrip(".") + f". The server runs at about {fps} FPS now.", found.doc)


def fps_lock_needs_line(cfg: dict) -> bool:
    """With the frame rate lock in, game.cfg's lock_framerate is missing, not a
    number, 0 or 1: the server runs flat out on one CPU core.  8, 16 and the
    rest are real settings (patch 11's table) and are left alone."""
    lock = _cfg_int(cfg, "lock_framerate")
    return lock is None or lock <= 1


def _check_fps(exe: Exe, cfg: dict) -> Finding:
    doc = DOCS + "11-fps-lock-125.md"
    title = "Frame rate lock"
    lock = _cfg_int(cfg, "lock_framerate")
    odd = cfg_not_a_number(cfg, "lock_framerate")
    unlimited = exe.is_(0x52B8B0, "9090909090909090")
    if all(exe.is_(va, b) for va, b in _FPS_ON) and not unlimited:
        # The lock reads lock_framerate as milliseconds: missing, 0 or 1 = the
        # server runs flat out and keeps one CPU core at 100% (Dale 2026-09-27).
        if odd:
            return Finding("fps", title, WARN, f"Patched, but lock_framerate = {odd} in game.cfg is not "
                           "a number WolfRAT can read. Set lock_framerate = 7 (~125 FPS).", doc)
        if lock is None:
            return Finding("fps", title, WARN, "Patched, but game.cfg has no lock_framerate line: one CPU "
                           "core runs at 100%. Set lock_framerate = 7 (~125 FPS).", doc)
        if lock <= 1:
            return Finding("fps", title, WARN, f"lock_framerate = {lock} in game.cfg: one CPU core runs "
                           "at 100%. Set lock_framerate = 7 (~125 FPS).", doc)
        return Finding("fps", title, GOOD, f"lock_framerate = {lock} in game.cfg: {fps_for(lock)}.", doc)
    if unlimited:
        return Finding("fps", title, WARN,
                       "Old 'unlimited FPS' hack: no limit, and it keeps a whole CPU core busy.", doc)
    if all(exe.is_(va, b) for va, b in _FPS_OFF):
        if lock and lock > 1:
            return Finding("fps", title, INFO, f"Not patched: the game's normal 62.5 FPS at most. "
                           f"lock_framerate = {lock} in game.cfg only gives {fps_for(lock)} with this patch.", doc)
        return Finding("fps", title, INFO, "Not patched: the game's normal 62.5 FPS.", doc)
    return Finding("fps", title, UNKNOWN, "Cannot tell on this build.", doc)


ARENA_VA = 0x4A7CE3          # the exe's start-up size (patch 04)
ARENA_SIZE_VA = 0x03342E7C    # the size in use, written once at start-up
ARENA = {0x0C000000: "192 MB (the game's normal)", 0x20000000: "512 MB", 0x40000000: "1 GB"}
# A hook DLL that sets the size at start-up: mov [ebp-N], size; mov [esp+10h], size.
# The stack slot moves between builds (TAC/Super onHook: [ebp-128h]; TAC launcher
# onHook 0.1.34: [ebp-11Ch]), and the same instruction pair also stores other
# values, so only a size from ARENA counts (2026-11-22: the row said 192 MB after a
# restart while the TAC launcher's DLL sets 512 MB).
_HOOK_ARENA = re.compile(rb"\xc7\x85..\xff\xff(....)\xc7\x44\x24\x10\1", re.S)


def arena_matches(data: bytes) -> list:
    """The instruction pairs in a hook DLL that hold a real mission memory size
    (ARENA).  One = WolfRAT knows where the DLL sets it."""
    return [m for m in _HOOK_ARENA.finditer(data) if struct.unpack("<I", m.group(1))[0] in ARENA]


def arena_in_dll(data: bytes) -> Optional[int]:
    sizes = {struct.unpack("<I", m.group(1))[0] for m in arena_matches(data)}
    return sizes.pop() if len(sizes) == 1 else None


def hook_arena(folder: str) -> Optional[int]:
    """The mission memory binkw32.dll sets when the server starts, None if it sets none."""
    try:
        with open(os.path.join(folder, "binkw32.dll"), "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    return arena_in_dll(data)


# onHook's arena hook names itself in its log text ("FATAL: Could not find FastMem
# Arena via pattern scan!", onhook hooks.c), and a proxy binkw32.dll loads the real
# one renamed binkw32_.dll (bink_proxy.c).  Every onHook build on the FMJ box has
# the text, the real Bink DLL has neither (review 2026-12-15, 01-server 2).
_HOOK_TEXT = b"FastMem Arena"


def hook_dll_present(folder: str) -> bool:
    """A hook DLL (onHook or a build of it) sits in the server folder.  It scans
    the exe for the game's own 192 MB at start-up and refuses to start the server
    if the exe's value was changed (public note 04, 'onHook users')."""
    if not folder:
        return False
    if os.path.exists(os.path.join(folder, "binkw32_.dll")):
        return True
    try:
        with open(os.path.join(folder, "binkw32.dll"), "rb") as handle:
            return _HOOK_TEXT in handle.read()
    except OSError:
        return False


def check_memory(exe: Exe, folder: str = "", live: Optional[LiveRead] = None) -> Finding:
    """192 MB / 512 MB / 1 GB or Unknown, from the running server when WolfRAT
    has it, else what the server folder will start with."""
    doc = DOCS + "04-memory-2gb.md"
    title = "Mission memory"
    raw = _live(live, ARENA_SIZE_VA, 4)
    now = struct.unpack("<I", raw)[0] if raw else None
    raw = exe.read(ARENA_VA, 4)
    on_disk = (folder and hook_arena(folder)) or (struct.unpack("<I", raw)[0] if raw else None)
    # A size read from the running server but without a name is said as it is
    # (review 2026-12-15, 01-server 33); 0 = not set yet, the files answer.
    now_words = ARENA.get(now) or (f"{now / 0x100000:g} MB" if now else None)
    detail, size = _now_and_next(now_words, ARENA.get(on_disk))
    if size is None:
        return Finding("memory", title, UNKNOWN, "Unknown.", doc, "Unknown memory")
    short = size.split(" (")[0]
    if size == ARENA[0x40000000] and not exe.characteristics & 0x20:
        return Finding("memory", title, WARN,
                       f"{detail}. 1 GB needs Large Address Aware, which this exe is missing.", doc, short)
    level = INFO if size == ARENA[0x0C000000] else GOOD
    return Finding("memory", title, level, detail + ".", doc, short)


# The withdrawn first version of patch 04 ("2 GB memory") raised four values that
# are not memory at all: a D3DX shader flag, an event-trigger constant, a camera
# angle clamp and a minimap colour.  Public note 04 / scripts/revert_memory_2gb.py:
# each holds 0x80000000 after it and 0x20000000 in retail 1.7.5.7.
OLD_2GB_SITES = (0x69813B, 0x453CC6, 0x4DE56E, 0x5D1332)
OLD_2GB_ON, OLD_2GB_OFF = bytes.fromhex("00000080"), bytes.fromhex("00000020")


def old_2gb_patch(exe: Exe) -> Optional[bool]:
    """True = all four old values are there (the revert can run), False = all four
    are retail, None = anything else (WolfRAT leaves them alone)."""
    found = [exe.read(va, 4) for va in OLD_2GB_SITES]
    if all(v == OLD_2GB_ON for v in found):
        return True
    if all(v == OLD_2GB_OFF for v in found):
        return False
    return None


OLD_2GB_WORDS = ("This exe still carries the old, withdrawn '2 GB' patch: four values it changed are "
                 "not memory at all (a shader flag, an event value, a camera angle limit, a minimap "
                 "colour). The real memory setting is separate.")


def check_old_2gb(exe: Exe) -> Optional[Finding]:
    """A row only when the old values are there (review 2026-12-15, 01-server 26)."""
    if not old_2gb_patch(exe):
        return None
    return Finding("old_2gb", "Old '2 GB' patch", INFO,
                   OLD_2GB_WORDS + " The Server patcher can put them back.", DOCS + "04-memory-2gb.md")


def check_laa(exe: Exe) -> Finding:
    doc = DOCS + "05-large-address-aware.md"
    if exe.characteristics & 0x20:
        return Finding("laa", "Large Address Aware", GOOD, "In. The server can use more than 2 GB.", doc)
    return Finding("laa", "Large Address Aware", WARN, "Missing. The server is limited to 2 GB of memory.", doc)


SPAWN_VA = 0x516BBA

# Patch 12 (spawn protection from game.cfg), public note 12: the six stores call a
# stub, the stub calls GET, GET reads the seconds game.cfg's e_spawn_protection
# put in the global at 0x2550844 (a repurposed int key) and turns them into ticks.
SPAWN_GLOBAL, SPAWN_GET, SPAWN_STUB = 0x2550844, 0x726015, 0x7472C9
SPAWN_STORE = {"eax": "89b824010000", "ecx": "89b924010000", "edx": "89ba24010000"}


def _rel32(src: int, dst: int, length: int = 5) -> bytes:
    return struct.pack("<i", dst - (src + length))


def spawn12_code() -> tuple:
    """(GET routine, {register: (address, stub)}) exactly as patch 12 writes them."""
    get = (bytes.fromhex("6b3d") + struct.pack("<I", SPAWN_GLOBAL) + bytes([62])
           + bytes.fromhex("85ff7f05") + b"\xbf" + struct.pack("<I", 620) + b"\xc3")
    stubs, at = {}, SPAWN_STUB
    for reg in ("eax", "ecx", "edx"):
        stub = b"\x57\xe8" + _rel32(at + 1, SPAWN_GET) + bytes.fromhex(SPAWN_STORE[reg]) + b"\x5f\xc3"
        stubs[reg] = (at, stub)
        at += len(stub)
    return get, stubs


def spawn_config_in(exe: Exe) -> Optional[bool]:
    """True = patch 12 is in (the call at the first site AND the code it runs),
    False = the stock store, None = anything else.  One byte used to decide
    (review 2026-12-15, 01-server 31)."""
    site = exe.read(SPAWN_VA, 10)
    if site is None:
        return None
    if site[:6] == bytes.fromhex("c78124010000"):
        return False
    get, stubs = spawn12_code()
    at, stub = stubs["ecx"]                       # the first site stores through ecx
    if (site == b"\xe8" + _rel32(SPAWN_VA, at) + b"\x90" * 5 and exe.read(at, len(stub)) == stub
            and exe.read(SPAWN_GET, len(get)) == get):
        return True
    return None


def spawn_live_seconds(live: Optional[LiveRead]) -> Optional[int]:
    """The e_spawn_protection seconds the running server loaded (patch 12's global)."""
    raw = _live(live, SPAWN_GLOBAL, 4)
    return struct.unpack("<i", raw)[0] if raw else None


def _spawn_words(secs: Optional[int]) -> str:
    return f"{secs} seconds" if secs and secs > 0 else "not set (the game's normal ~10 s)"


def spawn_live_ticks(live: Optional[LiveRead]) -> Optional[int]:
    """The running server's spawn protection when something other than the
    exe set it at start-up (a hook DLL rewrites the stock 620); None if not."""
    site = _live(live, SPAWN_VA, 10)
    if site is None or site[:6] != bytes.fromhex("c78124010000"):
        return None
    ticks = struct.unpack("<i", site[6:10])[0]
    return ticks if ticks != 620 and ticks > 0 else None


def check_spawn(exe: Exe, cfg: dict, live: Optional[LiveRead] = None) -> Finding:
    site = exe.read(SPAWN_VA, 10)
    title = "Spawn protection"
    if site is None:
        return Finding("spawn", title, UNKNOWN, "Cannot tell on this build.", DOCS + "03-spawn-protection.md")
    if spawn_config_in(exe):
        secs = _cfg_int(cfg, "e_spawn_protection")
        doc = DOCS + "12-spawn-protection-config.md"
        # game.cfg is read at start-up: an edit counts after a restart, so say what the
        # running server loaded when it differs (review 2026-12-15, 01-server 43).
        loaded = spawn_live_seconds(live)
        set_now = secs if secs and secs > 0 else 0
        if loaded is not None and max(loaded, 0) != set_now:
            return Finding("spawn", title, GOOD if loaded > 0 else INFO,
                           f"Set in game.cfg: {_spawn_words(loaded)} now - {_spawn_words(secs)} after "
                           "the next server restart.", doc)
        if not secs or secs <= 0:
            return Finding("spawn", title, INFO, "Set in game.cfg (e_spawn_protection), not set: the game's normal ~10 s.", doc)
        return Finding("spawn", title, GOOD, f"Set in game.cfg: e_spawn_protection = {secs} seconds.", doc)
    if site[:6] == bytes.fromhex("c78124010000"):
        ticks = struct.unpack("<i", site[6:10])[0]
        doc = DOCS + "03-spawn-protection.md"
        if ticks == 620:
            now = spawn_live_ticks(live)
            if now:
                return Finding("spawn", title, GOOD,
                               f"About {now * 16 / 1000:.1f} seconds (set when the server starts).", doc)
            return Finding("spawn", title, INFO, "Not patched: the game's normal ~10 seconds.", doc)
        return Finding("spawn", title, INFO, f"Fixed in the exe: about {ticks * 16 / 1000:.1f} seconds.", doc)
    return Finding("spawn", title, UNKNOWN, "Cannot tell on this build.", DOCS + "03-spawn-protection.md")


SPECTATOR_VA = 0x5137C7
SPECTATOR_STOCK = bytes.fromhex("80bed788010000740d833d28194c02000f8488090000")
# Patch 14 S (public note 14): the chat gate jumps to stubs at 0x7BFA20.
SPEC_CAVE = 0x7BFA20
SPEC_STUBS = bytes.fromhex(
    "80bed7880100007439833d28194c0200753083bc243c050000017c2b8a073c0174163c0275218b0685c0"
    "741b8a8062010000fec83c01760fc705f0fc7b0001000000e9763dd5ffe9f946d5ff00000000"
    "833df0fc7b00007405c644240cff8b44240855e91d4dd4ff0000000000000000"
    "833df0fc7b00007405c6442404ff0fb6442404e96dbec6ff0000000000000000"
    "c705f0fc7b00000000005f31e1e8b9affaffe9ae46d5ff"
)
assert len(SPEC_STUBS) == 0xA7
SPECTATOR_ON = (b"\xe9" + _rel32(SPECTATOR_VA, SPEC_CAVE)).ljust(22, b"\x90")


def spectator_chat(exe: Exe) -> Optional[bool]:
    """True = patch 14 S in (the gate's jump AND its stubs), False = the stock gate
    (first byte 0x80, as before), None = anything else (review 2026-12-15, 01-server 31)."""
    site = exe.read(SPECTATOR_VA, 22)
    if site is None:
        return None
    if site == SPECTATOR_ON and exe.read(SPEC_CAVE, len(SPEC_STUBS)) == SPEC_STUBS:
        return True
    if site[:1] == b"\x80":
        return False
    return None


def check_spectator(exe: Exe, live: Optional[LiveRead] = None) -> Finding:
    doc = DOCS + "14-spectator-chat-server.md"
    state = spectator_chat(exe)
    if state:
        return Finding("spectator", "Spectator chat", GOOD, "In. Spectators' chat reaches the players.", doc)
    if state is False and _hooked(exe, live, SPECTATOR_VA):
        # onHook's SpectatorHost ("chat gate @0x5137C7"): its own version, not patch 14's cave
        return Finding("spectator", "Spectator chat", GOOD, "In (the server's hook DLL adds its own "
                       "version when the server starts). Spectators' chat reaches the players.", doc)
    if state is False:
        return Finding("spectator", "Spectator chat", INFO, "Not in (optional).", doc)
    return Finding("spectator", "Spectator chat", UNKNOWN, "Cannot tell on this build.", doc)


# Patch 15 (public note 15): two calls into a flood check and a colour strip in the
# zero tail of `_text`, and the send's buffer push.
CHAT_FLOOD = bytes.fromhex(
    "56538b74240c89f1803900740341ebf829f183f9777604c646770031db83f93b76058a5e3b"
    "b70156e83392cdff83c40484ff7403885e3b5b5ec3"
)
CHAT_STRIP = bytes.fromhex(
    "56578b442410506800fe7b00e89f86cdff83c408be00fe7b008b7c240cb93f0000008a0688"
    "0784c0740846474975f3c607005f5ec3"
)
assert len(CHAT_FLOOD) == 58 and len(CHAT_STRIP) == 53
CHAT_FLOOD_VA, CHAT_STRIP_VA, CHAT_SEND_VA = 0x7BFD00, 0x7BFD40, 0x49A9DC
CHAT_PLAIN, CHAT_COLOUR = bytes.fromhex("6800fe7b00"), bytes.fromhex("5690909090")


def long_chat(exe: Exe) -> Optional[str]:
    """'colour', 'plain', 'off' or None (cannot tell).  'plain' / 'colour' only when
    both calls, both code blocks and the send bytes are patch 15's own (review
    2026-12-15, 01-server 31: anything but the colour bytes used to read 'plain')."""
    state = _two_way(exe, 0x49A93B, "e820e6ffff", "e8c0533200")
    if state is None:
        return None
    if not state:
        return "off"
    if not (exe.is_(0x49A971, "e8ca533200") and exe.read(CHAT_FLOOD_VA, len(CHAT_FLOOD)) == CHAT_FLOOD
            and exe.read(CHAT_STRIP_VA, len(CHAT_STRIP)) == CHAT_STRIP):
        return None
    send = exe.read(CHAT_SEND_VA, 5)
    return "colour" if send == CHAT_COLOUR else "plain" if send == CHAT_PLAIN else None


def check_long_chat(exe: Exe) -> Finding:
    doc = DOCS + "15-long-chat-server.md"
    state = long_chat(exe)
    words = {"colour": ("In, with colours: 118 characters.", GOOD),
             "plain": ("In, without colours: 118 characters.", GOOD),
             "off": ("Not in (optional): chat stops at 59 characters, no colours.", INFO)}
    if state is None:
        return Finding("long_chat", "Long chat", UNKNOWN, "Cannot tell on this build.", doc)
    text, level = words[state]
    return Finding("long_chat", "Long chat", level, text, doc)


# Keep claymores / AT mines after a respawn (19 / 20).  Each one turns a type
# test in the redeploy clean-up into a jump to a cave in the zero tail of
# `_text`: the device stays when its owner redeploys, and still goes when they
# leave the server.  (device: site, stock test, cave, cave bytes, doc, words)
KEEP_DEPLOY_CALL, KEEP_SWEEP = 0x5178D8, 0x546E00
KEEP = {
    "claymore": (0x546E8B, "3b15d07d4e02", 0x7BFF00,
                 "3b15d07d4e020f85906fd8ff817c2410dd7851000f84826fd8ffe9746fd8ff",
                 "19-keep-claymores.md", "claymores"),
    "at_mine": (0x546EAE, "3b05c07d4e02", 0x7BFF20,
                "3b05c07d4e020f85f46ed8ff817c2410dd7851000f84e66ed8ffe97b6fd8ff",
                "20-keep-at-mines.md", "AT mines"),
}
KEEP_TITLES = {"claymore": "Keep claymores", "at_mine": "Keep AT mines"}


def keep_device(exe: Exe, device: str) -> Optional[bool]:
    """True = patch 19/20 in, False = stock with room for it, None = it cannot go in
    (something else at the site, or the cave space used, as on client exes)."""
    site, stock, cave, code = KEEP[device][:4]
    here = exe.read(site, 6)
    if here == bytes.fromhex(stock):
        return False if exe.read(cave, len(code) // 2) == bytes(len(code) // 2) else None
    if (here and here[0] == 0xE9 and here[5] == 0x90
            and site + 5 + struct.unpack("<i", here[1:5])[0] == cave and exe.is_(cave, code)):
        return True
    return None


def keep_by_hook(live: Optional[LiveRead]) -> bool:
    """The running server's redeploy no longer calls the stock clean-up: a hook
    DLL (onHook's KeepClaymoresOnRespawn / KeepAvMinesOnRespawn) took it over."""
    call = _live(live, KEEP_DEPLOY_CALL, 5)
    return (call is not None and call[0] == 0xE8
            and (KEEP_DEPLOY_CALL + 5 + struct.unpack("<i", call[1:5])[0]) & 0xFFFFFFFF != KEEP_SWEEP)


def check_keep(exe: Exe, device: str, live: Optional[LiveRead] = None) -> Finding:
    doc, words = DOCS + KEEP[device][4], KEEP[device][5]
    key, title = "keep_" + device, KEEP_TITLES[device]
    state = keep_device(exe, device)
    if state:
        return Finding(key, title, GOOD, f"In. A player's {words} stay when they redeploy.", doc)
    if state is False and keep_by_hook(live):
        return Finding(key, title, INFO, f"Not in the exe. The server's hook DLL handles the redeploy "
                       f"clean-up, so its own setting decides about {words}.", doc)
    if state is False:
        return Finding(key, title, INFO, f"Not in (optional): {words} go when their owner redeploys.", doc)
    if exe.read(KEEP[device][0], 6) == bytes.fromhex(KEEP[device][1]):
        return Finding(key, title, INFO, f"Not in: {words} go when their owner redeploys. This exe has "
                       "no room for it (another patch uses the space).", doc)
    return Finding(key, title, UNKNOWN, "Cannot tell on this build.", doc)


# Revive after a fall (21).  One byte: fall damage also skips a body that is
# already dead, so a body that lands hard after death is not recorded as its
# own killer, which the medic revive refuses.
REVIVE_VA, REVIVE_OFF, REVIVE_ON = 0x4B7D43, "f7462400000004", "f7462402000004"


def revive_after_fall(exe: Exe) -> Optional[bool]:
    return _two_way(exe, REVIVE_VA, REVIVE_OFF, REVIVE_ON)


def check_revive(exe: Exe) -> Finding:
    state = revive_after_fall(exe)
    doc = DOCS + "21-revive-after-fall.md"
    title = "Revive after a fall"
    if state:
        return Finding("revive_fall", title, GOOD,
                       "In. Medics can revive a player whose body fell after death.", doc)
    if state is False:
        return Finding("revive_fall", title, INFO,
                       "Not in: a player whose body falls a long way after death (off a roof, "
                       "thrown by a blast) cannot be revived.", doc)
    return Finding("revive_fall", title, UNKNOWN, "Cannot tell on this build.", doc)


# First person in vehicles from game.cfg (22).  The game saves
# mp_3rdperson_driver but never uses it.  The host's rules-word load at each
# map start jumps to a cave that sets the "force first person" bit when the
# game.cfg value is 0, and every stock client obeys it.
FP_SITE, FP_STOCK, FP_CAVE = 0x51E94D, "a1040a5502", 0x7BFF40
FP_CODE = "a1040a550283e0bf833da00c550200750383c840e9f9e9d5ff"
FP_KEY = "mp_3rdperson_driver"


def first_person_driver(exe: Exe) -> Optional[bool]:
    """True = patch 22 in, False = stock with room for it, None = it cannot go in."""
    here = exe.read(FP_SITE, 5)
    if here == bytes.fromhex(FP_STOCK):
        return False if exe.read(FP_CAVE, len(FP_CODE) // 2) == bytes(len(FP_CODE) // 2) else None
    if (here and here[0] == 0xE9 and FP_SITE + 5 + struct.unpack("<i", here[1:5])[0] == FP_CAVE
            and exe.is_(FP_CAVE, FP_CODE)):
        return True
    return None


def first_person_by_hook(live: Optional[LiveRead]) -> bool:
    """A hook DLL (onHook's ThirdPersonDriver) took over the same load at start-up."""
    here = _live(live, FP_SITE, 5)
    return (here is not None and here[0] == 0xE9
            and (FP_SITE + 5 + struct.unpack("<i", here[1:5])[0]) & 0xFFFFFFFF != FP_CAVE)


def check_first_person(exe: Exe, cfg: dict, live: Optional[LiveRead] = None) -> Finding:
    doc = DOCS + "22-first-person-driver.md"
    title = "First person lock in vehicles"
    value = _cfg_int(cfg, FP_KEY)
    locked = value == 0                     # missing = 1, the game's normal
    said = f"game.cfg: {FP_KEY} = {value if value is not None else '1 (not set)'}"
    state = first_person_driver(exe)
    if state or (state is False and first_person_by_hook(live)):
        who = "In" if state else "In (the server's hook DLL adds it at start-up)"
        if locked:
            return Finding("first_person", title, GOOD,
                           f"{who}. {said}: players are locked to first person in vehicles.", doc)
        return Finding("first_person", title, INFO,
                       f"{who}. {said}: third person allowed. Set it to 0 (server stopped) to lock "
                       "first person from the next map.", doc)
    if state is False and locked:
        return Finding("first_person", title, WARN,
                       f"Not in: {said}, but the game ignores it without this patch - players can "
                       "still use third person in vehicles.", doc)
    if state is False:
        return Finding("first_person", title, INFO,
                       f"Not in (optional): {FP_KEY} in game.cfg does nothing without it.", doc)
    if exe.read(FP_SITE, 5) == bytes.fromhex(FP_STOCK):
        return Finding("first_person", title, INFO, "Not in. This exe has no room for it "
                       "(another patch uses the space).", doc)
    return Finding("first_person", title, UNKNOWN, "Cannot tell on this build.", doc)


# ---- live patches: in the RUNNING server, not the exe (Dale 2026-10-09) ---------

class _LiveMemory:
    """``read`` that raises instead of returning None (what the live-patch
    checks expect)."""

    def __init__(self, live: LiveRead):
        self._live = live

    def read(self, address: int, size: int) -> bytes:
        data = self._live(address, size)
        if data is None or len(data) != size:
            raise OSError("cannot read the server")
        return data


LIVE_MARK = "⚡ LIVE"


def check_live_parachute(live: Optional[LiveRead]) -> Optional[Finding]:
    """None when WolfRAT has no running server to look at."""
    from wolfrat import live_patches as lp
    if live is None or _live(live, lp.CHUTE_SITE, 1) is None:
        return None
    title = "Spacebar parachute"
    state = lp.chute_state(_LiveMemory(live))
    if state.on:
        return Finding("parachute", title, GOOD,
                       f"{LIVE_MARK}: players open it with space. "
                       "Gone when the server restarts (Live patches page).")
    if state.kind == lp.STOCK:
        return Finding("parachute", title, INFO,
                       "Not on (optional): the game's normal parachute. A live patch - "
                       "see the Live patches page.")
    return Finding("parachute", title, INFO,
                   "Changed by something else in this server (a hook DLL?) - WolfRAT leaves it alone.")


def check_live_sharks(exe: Exe, live: Optional[LiveRead]) -> Optional[Finding]:
    """'Berserk sharks ignore each other': in the exe file, or added live."""
    from wolfrat import wildlife
    if live is None or _live(live, wildlife.KIN_LEG, 1) is None:
        return None
    title = "Sharks ignore each other"
    state = wildlife.kin_state(_LiveMemory(live))
    in_file = exe.is_(wildlife.KIN_LEG, wildlife.KIN_LEG_FIXED.hex())
    if state == wildlife.KIN_FIXED:
        if in_file:
            return Finding("sharks", title, GOOD, "In the exe.")
        return Finding("sharks", title, GOOD,
                       f"{LIVE_MARK}: added by the Wildlife sharks. Gone when the server restarts.")
    if state == wildlife.KIN_ONHOOK:
        return Finding("sharks", title, GOOD, "In (added by the server's hook DLL).")
    if state == wildlife.KIN_RETAIL:
        return Finding("sharks", title, INFO,
                       "Not in (only needed for hunting sharks; the Wildlife page adds it live).")
    return Finding("sharks", title, UNKNOWN, "Cannot tell on this build.")


# ---- the whole report ----------------------------------------------------------

@dataclass(frozen=True)
class Report:
    exe_path: str
    known: bool
    findings: tuple
    headline: str


def live_stamp(live: Optional[LiveRead]) -> tuple:
    """The live values check() reads, so a restart is noticed without a file change."""
    from wolfrat import live_patches as lp, wildlife
    return (_live(live, SPEED_VA, 1), _live(live, ARENA_SIZE_VA, 4),
            _live(live, ADMIN_FIX_VA, 4), _live(live, SPAWN_VA, 10),
            _live(live, lp.CHUTE_SITE, 5), _live(live, wildlife.KIN_LEG, 8),
            _live(live, KEEP_DEPLOY_CALL, 5), _live(live, FP_SITE, 5),
            _live(live, KILL_LIST_VA, 3), _live(live, SPECTATOR_VA, 5),
            _live(live, RESEND_WALK_VA, 5), _live(live, RESEND_CALL_VA, 5),
            _live(live, RESEND_NACK_VA, 5), _live(live, HOLE_REORDER_VA, 1),
            # shown as "now" on the rows: a change must re-check (review 2026-12-15, 01-server 33, 43)
            _live(live, FPS_AVG_VA, 4), _live(live, SPAWN_GLOBAL, 4))


def os_reason(exc: OSError) -> str:
    """A Windows file error in plain words, without Python's doubled backslashes
    (review 2026-12-15, 01-server 59)."""
    import errno
    if isinstance(exc, FileNotFoundError):
        return "the file is not there any more"
    if isinstance(exc, PermissionError):
        return "Windows refused access (the file is in use, or the folder needs administrator rights)"
    if getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "winerror", None) in (39, 112):
        return "the disk is full"
    return exc.strerror or str(exc)


STEAM_COPY = ("This looks like a protected (Steam) copy of the Joint Ops 1.7.5.7 exe: its code is "
              "scrambled on disk, so WolfRAT cannot read it. WolfRAT needs the plain 1.7.5.7 exe.")
# The patcher's rename leaves the exe the server was started from under this name
# while the new one waits as jointops.exe (Windows reports the renamed path).
RENAMED_PREFIX = "jointops_before_wolfrat"


def _next_start(exe_path: str, cfg: dict) -> Optional[Finding]:
    """The server runs a file the Patcher steps renamed to the backup name, and a
    different jointops.exe waits beside it: say what that one brings after a
    restart (review 2026-12-15, 01-server 45)."""
    if not os.path.basename(exe_path).lower().startswith(RENAMED_PREFIX):
        return None
    waiting = os.path.join(os.path.dirname(exe_path), "jointops.exe")
    try:
        with open(exe_path, "rb") as a, open(waiting, "rb") as b:
            if a.read() == b.read():
                return None
    except OSError:
        return None
    after = check(waiting, None, cfg)
    if not after.known:
        return None
    return Finding("next_start", "After the next server restart", INFO,
                   f"The server is running {os.path.basename(exe_path)} (renamed while it ran). "
                   f"jointops.exe beside it is different and starts next time: {after.headline}.")


def check(exe_path: str, live: Optional[LiveRead] = None, cfg: Optional[dict] = None) -> Report:
    """Everything for the Server tab. Never raises on a bad file - says so.
    ``live`` reads the running server (speed + memory); None = files only.
    ``cfg`` stands in for game.cfg (the Patcher checks a copy with the lines
    the admin is about to set)."""
    try:
        with open(exe_path, "rb") as handle:
            exe = Exe(handle.read())
    except OSError as exc:
        return Report(exe_path, False, (), f"Could not read the server exe: {os_reason(exc)}.")
    except (ValueError, struct.error) as exc:
        why = CUT_SHORT if str(exc) == CUT_SHORT else "it is not a Windows exe"
        return Report(exe_path, False, (), f"Could not read the server exe: {why}.")
    try:
        return _check(exe, exe_path, live, cfg)
    except (IndexError, ValueError, TypeError, OverflowError, struct.error) as exc:
        # the promise above holds even for a file no check was written for
        return Report(exe_path, False, (), f"Could not read the server exe ({type(exc).__name__}).")


def _check(exe: Exe, exe_path: str, live: Optional[LiveRead], cfg: Optional[dict]) -> Report:
    folder = os.path.dirname(exe_path)
    cfg = read_cfg(folder) if cfg is None else cfg
    resend = check_smart_resend(exe, folder, live)
    resend_on = resend is not None and resend.level == GOOD
    findings = (
        check_admin_crash(exe, live), check_speed(exe, live),
        check_hole_skip(exe, live, resend_on)) + ((resend,) if resend else ()) + (
        check_fps(exe, cfg, live),
        check_kill_list(exe, live), check_long_chat(exe), check_spectator(exe, live),
        check_spawn(exe, cfg, live),
        check_memory(exe, folder, live), check_laa(exe),
        check_keep(exe, "claymore", live), check_keep(exe, "at_mine", live), check_revive(exe),
        check_first_person(exe, cfg, live),
    )
    known = sum(f.level != UNKNOWN for f in findings) >= 6
    if not known:
        # no rows under "not recognised": a lone confident row (Large Address Aware)
        # read as a finding about a file WolfRAT does not know (review 2026-12-15, 01-server 46)
        steam = exe.stamp == BUILD_STAMP_1757
        return Report(exe_path, False, (), STEAM_COPY if steam else headline((), False))
    findings += tuple(f for f in (check_old_2gb(exe), _next_start(exe_path, cfg)) if f)
    # what was written into the running server (shown only when WolfRAT can read it)
    findings += tuple(f for f in (check_live_parachute(live), check_live_sharks(exe, live)) if f)
    return Report(exe_path, known, findings, headline(findings, known))


def headline(findings, known: bool = True) -> str:
    if not known:
        return "This is not a Joint Ops server exe WolfRAT recognises, so it cannot say which patches it has."
    by = {f.key: f for f in findings}
    parts = [by[key].short for key in ("speed", "memory") if key in by and by[key].short]
    fps = by.get("fps")
    if fps and fps.level == GOOD:
        parts.append(fps.detail.split(": ", 1)[-1].rstrip("."))
    bad = [f.title for f in findings if f.level == BAD]
    if bad:
        parts.append("MISSING: " + ", ".join(bad))
    elif by.get("admin_crash") and by["admin_crash"].level == GOOD:
        parts.append("crash fixes in")
    return " · ".join(parts)
