"""The rank-up sound, heard only by the player who ranked up (Dale, 2026-11-16).

Joint Ops still has a sound code in its chat: a line that starts with a hidden
control character and two digits plays a sound on every stock client (00 = the
"stat message" sound, 01/02 = the promotion sound), and the code never shows.
Nothing in the game sends one any more.  The admin port can only send a line to
everybody, so WolfRAT loads a small helper (``wolfrat_ranktone.dll``, bundled)
into the running server, the same way as lag compensation.  The helper sends a
line to one player at a time, the way the game sends team chat.

On a rank up the promoted player gets the line with the sound; every other
player gets the same line without it.  One line each, as before.  When the
helper is not available (server on another PC, an exe it does not know, the
call already taken by something else), the caller falls back to the normal
chat announcement.

Works on retail and TAC servers; players need nothing.  Addresses and how each
was found: WolfRAT vault, Development/Rank Tone.md.  No Qt here.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import struct
import sys
import threading
import time
from typing import Callable, Optional

from wolfrat import lag_comp

DLL_NAME = "wolfrat_ranktone.dll"
LOADED_PREFIX = "wolfrat_ranktone_"
EXPORT_NAME = b"WolfRatTone"
MAGIC = 0x31545257
QUEUE = 16
TEXT = 128

FREE, QUEUED, SENT, GONE = 0, 1, 2, 3
TONE_STAT, TONE_PROMOTION, NO_TONE = 0, 1, -1

CAPACITY_VA, SLOTPTR_VA, SLOT_STRIDE = 0x24C0CA4, 0x24C0CA8, 0x188E8
ACTIVE_OFFSET, NAME_OFFSET, NAME_LEN = 4, 40, 32
ARM_RETRY_SECONDS = 30.0

# The helper's thunk, as built (ranktone.c Thunk; read from the bundled
# wolfrat_ranktone_de5a8dc1.dll at rva 0x14DC): pushfd; pushad; call WrtDrain;
# popad; popfd; jmp dword [WolfRatTone+92].  The jump's address leads to the
# copy's own shared block, so a copy of OUR helper is known from the call
# alone, whatever its file is called and wherever it was loaded from
# (2026-12-16, !mycmd: the old check went by module name only).
THUNK_HEAD = b"\x9c\x60\xe8"
THUNK_TAIL = b"\x61\x9d\xff\x25"
THUNK_SIZE = 15

# The TAC mod's onHook DLL.  Its light switch sync replaces this same call with
# its own ServerTick (onHook TAC source: hooks/lightswitch_sync_hook.c 563/575,
# kLsTicks + 54 = the E8 at 0x5266B6); on by default in the JOTAC build
# (config.c 127, not turned off in the JOTAC profile at 238).  Read on the NY
# server 2026-12-16: 0x5266B6 -> binkw32.dll rva 0x73A94.
# 2026-12-20 (Dale): onHook 0.6.0 (TAC 18.12) installs that hook whenever its
# reload sync is on (hooks.c 438: LightSwitchSyncEnabled OR ReloadEmptyEnabled),
# so LightSwitchSyncEnabled 0 no longer frees the call and every private line
# stopped.  WolfRAT now goes in front of the TAC DLL's hook and jumps on to it:
# the thunk keeps every register, the flags and the stack, so onHook's ServerTick
# runs exactly as before (it calls the game's own tick itself); onHook writes
# its calls once at start and never checks them while the game runs, and at
# shutdown it leaves a call another writer changed alone (lightswitch_sync_hook.c
# InitHooksLightSwitchSync / DestroyHookLightSwitchSync).  Only the TAC DLL:
# any other program's hook is still left alone.
TAC_DLL = "binkw32.dll"


class _Entry(ctypes.LittleEndianStructure):
    _pack_ = 4
    _fields_ = [("state", ctypes.c_int32), ("slot", ctypes.c_int32),
                ("tone", ctypes.c_int32), ("everyone", ctypes.c_int32),
                ("seq", ctypes.c_uint32), ("delivered", ctypes.c_uint32),
                ("name", ctypes.c_char * 32), ("text", ctypes.c_char * TEXT)]


class _Shared(ctypes.LittleEndianStructure):
    _pack_ = 4
    _fields_ = [("magic", ctypes.c_uint32), ("version", ctypes.c_uint32),
                ("size", ctypes.c_uint32), ("status", ctypes.c_int32),
                ("error", ctypes.c_char * 64),
                ("call", ctypes.c_uint32), ("func", ctypes.c_uint32), ("wrap", ctypes.c_uint32),
                ("next", ctypes.c_uint32),
                ("heartbeat", ctypes.c_uint32), ("frames", ctypes.c_uint32),
                ("sent", ctypes.c_uint32), ("gone", ctypes.c_uint32),
                ("queue", _Entry * QUEUE)]


SHARED_SIZE = ctypes.sizeof(_Shared)
ENTRY_SIZE = ctypes.sizeof(_Entry)
QUEUE_OFFSET = _Shared.queue.offset
NEXT_OFFSET = _Shared.next.offset          # the thunk jumps through it (ranktone.c: 92)
_E = {name: getattr(_Entry, name).offset for name, _ in _Entry._fields_}


class RankToneError(Exception):
    pass


# --------------------------------------------------------------- the DLL file
def bundled_dll_path() -> Optional[str]:
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        if base:
            p = os.path.join(base, "wolfrat", DLL_NAME)
            if os.path.exists(p):
                return p
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), DLL_NAME)
    return p if os.path.exists(p) else None


_bundled_bytes: Optional[bytes] = None   # read once: the temp folder can vanish later


def _helper_bytes() -> bytes:
    global _bundled_bytes
    if _bundled_bytes is None:
        src = bundled_dll_path()
        if not src:
            raise RankToneError("the rank sound helper is missing from this build")
        try:
            with open(src, "rb") as fh:
                _bundled_bytes = fh.read()
        except OSError as exc:
            raise RankToneError("WolfRAT could not read its own rank sound helper "
                                f"({exc.strerror or exc})") from exc
    return _bundled_bytes


def materialize_dll(data_dir: str) -> tuple[str, str]:
    """Copy the bundled helper to data_dir/wolfrat_ranktone_<sha8>.dll.

    A copy Windows refuses (an antivirus, a folder WolfRAT may not write to)
    is a RankToneError in plain words (review 2026-12-15, Server 1)."""
    data = _helper_bytes()
    name = LOADED_PREFIX + hashlib.sha256(data).hexdigest()[:8] + ".dll"
    dest = os.path.join(data_dir, name)
    try:
        if not os.path.exists(dest):
            os.makedirs(data_dir, exist_ok=True)
            tmp = dest + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, dest)
    except OSError as exc:
        raise RankToneError(f"Windows would not let WolfRAT write {name} into its folder "
                            f"({exc.strerror or exc}); an antivirus may have blocked it") from exc
    return dest, name


# ------------------------------------------------------------------ helpers
def call_target(mem, site: int) -> Optional[int]:
    b = mem.read(site, 5)
    if b[0] != 0xE8:
        return None
    return (site + 5 + struct.unpack("<i", b[1:])[0]) & 0xFFFFFFFF


def call_bytes(site: int, target: int) -> bytes:
    return b"\xe8" + struct.pack("<i", target - (site + 5))


def read_block(mem, address: int) -> _Shared:
    return _Shared.from_buffer_copy(mem.read(address, SHARED_SIZE))


def own_hook_at(mem, target: Optional[int], site: int) -> Optional[tuple[int, _Shared]]:
    """(block address, block) when ``target`` is the thunk of a copy of OUR
    helper that holds the frame call at ``site``; None for anything else.

    All of it must match: the thunk's code, the WRT1 block it jumps through,
    the block's size, and the block naming this call and this thunk.  Another
    program's hook never passes, so it is never taken over."""
    if not target:
        return None
    try:
        code = mem.read(target, THUNK_SIZE)
        if code[:3] != THUNK_HEAD or code[7:11] != THUNK_TAIL:
            return None
        address = struct.unpack("<I", code[11:15])[0] - NEXT_OFFSET
        block = read_block(mem, address)
    except Exception:
        return None
    if (block.magic != MAGIC or block.size != SHARED_SIZE or block.call != site
            or block.wrap != target):
        return None
    return address, block


def _image_size(proc, base: int) -> int:
    head = proc.read(base, 0x400)
    pe = struct.unpack_from("<I", head, 0x3C)[0]
    if pe > 0x3C0 or head[pe:pe + 4] != b"PE\0\0":
        return 0
    return struct.unpack_from("<I", head, pe + 24 + 56)[0]


def holder_of(proc, mem, site: int, target: Optional[int]) -> str:
    """Who holds the frame call, in words for the log and the pages: the file
    the call now jumps into, or what the call was changed into."""
    if target is None:
        try:
            raw = mem.read(site, 5).hex(" ")
        except Exception:
            raw = "unreadable"
        return f"the call was changed into other code ({raw})"
    try:
        for name, base in proc.modules().items():
            try:
                size = _image_size(proc, base)
            except Exception:
                continue
            if size and base <= target < base + size:
                if name.lower() == TAC_DLL:
                    return (f"{name}, at 0x{target:08X}: the TAC mod's onHook (its light "
                            "switch / reload sync takes this call)")
                return f"{name}, at 0x{target:08X}"
    except Exception:
        pass
    return f"code at 0x{target:08X} that is not in any loaded file"


def tac_onhook_holds(proc, target: Optional[int]) -> Optional[str]:
    """The TAC DLL's file name when the frame call jumps into it, else None."""
    if not target:
        return None
    try:
        for name, base in proc.modules().items():
            if name.lower() != TAC_DLL:
                continue
            size = _image_size(proc, base)
            if size and base <= target < base + size:
                return name
    except Exception:
        return None
    return None


def tone_line(text: str) -> bytes:
    """The chat text as the helper sends it: latin-1, at most TEXT-1 bytes."""
    raw = text.replace("\x07", "").encode("latin-1", "replace")
    return raw[:TEXT - 1]


def find_slot(mem, name: str) -> Optional[tuple[int, bytes]]:
    """(slot index, the slot's exact name bytes) of the player called ``name``.

    The exact spelling first; only when nobody has it, the same letters in
    another case (review 2026-12-15, 09 #17: with 'dale' and 'Dale' both on,
    'dale's line went to 'Dale')."""
    capacity = struct.unpack("<i", mem.read(CAPACITY_VA, 4))[0]
    base = struct.unpack("<I", mem.read(SLOTPTR_VA, 4))[0]
    if not base or not 0 < capacity <= 256:
        return None
    exact = name.strip()
    wanted = exact.lower()
    loose = None
    for index in range(capacity):
        head = mem.read(base + index * SLOT_STRIDE, NAME_OFFSET + NAME_LEN)
        if not head[ACTIVE_OFFSET]:
            continue
        raw = head[NAME_OFFSET:NAME_OFFSET + NAME_LEN].split(b"\0", 1)[0]
        text = raw.decode("latin-1", "replace").strip()
        if text == exact:
            return index, raw
        if loose is None and text.lower() == wanted:
            loose = (index, raw)
    return loose


# --------------------------------------------------------------- the feature
class RankTone:
    """Owns the helper in one server.  ``server_tick`` (once a second, from the
    Weather tab's server loop) loads it and points the frame call at it;
    ``queue_line`` queues a line (not admin traffic: it goes through the helper).  ``enabled()`` says whether the admin wants it."""

    def __init__(self, data_dir: str, enabled: Callable[[], bool] = lambda: True,
                 quiet: Callable[[], bool] = lambda: False,
                 log: Callable[[str], None] = lambda _t: None,
                 clock: Callable[[], float] = time.monotonic,
                 process_factory=lag_comp.ServerProcess,
                 chain_foreign: bool = False):
        self._data_dir = data_dir
        self._enabled = enabled
        self._quiet = quiet
        self._log = log
        self._clock = clock
        self._process = process_factory
        # Test rigs only: go in front of another tool's hook on the call and
        # jump on to it.  WolfRAT itself leaves such a server alone.
        self._chain_foreign = chain_foreign
        # queue_line is called from the window and from the admin link's
        # thread (Balance / Mix lines, review-1215 verify C5): one at a time,
        # or two could take the same free queue entry.
        self._queue_lock = threading.Lock()
        self._memory = None
        self._pid: Optional[int] = None
        self._shared: Optional[int] = None
        self._block: Optional[_Shared] = None
        self._next_try = 0.0
        self._seq = 0
        self.problem = ""
        # The outcome is logged once for every server process: a new process
        # used to stay silent when it failed for the same reason as the last
        # one, and a hook found in place (a WolfRAT restart) was never logged
        # at all (2026-12-16, !mycmd on NY and London).
        self._said_ready = False
        # Why the last queue_line answered False, in plain words (09 #14).
        self.last_problem = ""

    # ---- the Weather tab's ticker contract ----------------------------------
    def wants_write(self) -> bool:
        return bool(self._enabled())

    def no_server(self, _text: str) -> None:
        self._memory, self._pid, self._shared, self._block = None, None, None, None

    def server_tick(self, memory, writable: bool) -> None:
        if not writable or memory is None:
            self._memory = None
            return
        pid = getattr(memory, "pid", None)
        if pid != self._pid:
            # A new server process: try at once, and say how it went again.
            self._pid, self._shared, self._block, self._next_try = pid, None, None, 0.0
            self.problem, self._said_ready = "", False
        self._memory = memory
        if self._enabled() and not self._quiet():
            self.arm()

    # ---- load + hook ----------------------------------------------------------
    def ready(self) -> bool:
        """The helper is in this server and the frame call points at it."""
        mem = self._memory
        if mem is None or self._shared is None or self._block is None:
            return False
        try:
            return call_target(mem, self._block.call) == self._block.wrap
        except Exception:
            return False

    def arm(self) -> bool:
        if self.ready():
            return True
        now = self._clock()
        if now < self._next_try or self._memory is None:
            return False
        self._next_try = now + ARM_RETRY_SECONDS
        where = f" in server process {self._pid}" if self._pid is not None else ""
        try:
            how = self._arm(self._memory)
        except Exception as exc:                      # never takes anything else down
            text = str(exc) or exc.__class__.__name__
            if text != self.problem:
                self._log(f"rank sound unavailable{where}: {text}")
            self.problem = text
            return False
        self.problem = ""
        if not self._said_ready:
            self._said_ready = True
            self._log(f"rank sound ready{where} ({how})")
        return True

    def _arm(self, mem) -> str:
        """Load + hook; returns how, for the log line."""
        with self._process(mem.pid) as proc:
            mine = self._find(proc)
            if mine is None:
                path, _name = materialize_dll(self._data_dir)
                proc.load_library(path)
                mine = self._find(proc)
                if mine is None:
                    raise RankToneError("the helper loaded but its block was not found")
            name, shared, block = mine
            if block.status != 1:
                why = block.error.split(b"\0")[0].decode("latin-1") or "unknown reason"
                raise RankToneError(f"this server exe does not fit ({why})")
            target = call_target(mem, block.call)
            how = f"{name}, already in place"
            if target != block.wrap:
                older = {b.wrap: b.next for _n, _s, b in self._all(proc) if b.wrap != block.wrap}
                own = None if target in (block.func, None) or target in older else \
                    own_hook_at(mem, target, block.call)
                if target == block.func:
                    after, how = block.func, name             # the game's own call
                elif target in older:
                    # an older copy of this helper: keep its chain
                    after, how = older[target], f"{name}, after an earlier WolfRAT's copy"
                elif own is not None:
                    # a copy of ours the module list did not show (another file
                    # name or folder): known by its own code, chain kept
                    after, how = own[1].next, f"{name}, after an earlier WolfRAT's copy"
                elif tac_onhook_holds(proc, target):
                    # the TAC mod's onHook (TAC_DLL note above): in front of it,
                    # then on to it
                    after, how = target, f"{name}, in front of the TAC mod's onHook"
                elif self._chain_foreign and target:
                    after = target
                else:
                    raise RankToneError(
                        "another program already uses the game's frame call that the "
                        f"helper needs ({holder_of(proc, mem, block.call, target)}) - left alone")
                if not after:
                    raise RankToneError("the older helper has nowhere to jump on to - left alone")
                if after == block.wrap:
                    raise RankToneError("the older helper already jumps on to this one - left alone")
                mem.write(shared + NEXT_OFFSET, struct.pack("<I", after))
                mem.write_code([(block.call, call_bytes(block.call, block.wrap))])
                if call_target(mem, block.call) != block.wrap:
                    raise RankToneError("the frame call did not change")
            self._shared, self._block = shared, block
            return how

    def status_text(self) -> str:
        """One plain line for the pages: is the private-line helper there, and
        if not, why (2026-12-16: the pages blamed 'not on the same PC' for
        every cause)."""
        if self.ready():
            return ("Private lines and the rank-up sound: ready (WolfRAT's helper is in "
                    f"server process {self._pid}).")
        if self._memory is None:
            return ("Private lines and the rank-up sound: waiting for the game server "
                    "(WolfRAT must run on the same PC as the server and be connected).")
        if self._quiet():
            return ("Private lines and the rank-up sound: paused - this WolfRAT is in Manual "
                    "mode, so it does not load its helper into the server.")
        if self.problem:
            return ("Private lines and the rank-up sound are not available on this server "
                    f"right now: {self.problem}. WolfRAT tries again every "
                    f"{int(ARM_RETRY_SECONDS)} s and whenever the server restarts.")
        return "Private lines and the rank-up sound: starting..."

    def _all(self, proc) -> list:
        out = []
        for name, base in proc.modules().items():
            if not name.startswith(LOADED_PREFIX):
                continue
            try:
                address = proc._remote_export(base, EXPORT_NAME)
                if not address:
                    continue
                size = struct.unpack("<I", proc.read(address + 8, 4))[0]
                if size != SHARED_SIZE:
                    continue
                block = _Shared.from_buffer_copy(proc.read(address, SHARED_SIZE))
                if block.magic == MAGIC:
                    out.append((name, address, block))
            except Exception:
                continue
        return out

    def _find(self, proc):
        _path, wanted = materialize_dll(self._data_dir)
        return next((h for h in self._all(proc) if h[0] == wanted), None)

    # ---- sending ----------------------------------------------------------------
    def queue_line(self, name: str, text: str, tone: int = TONE_STAT, everyone: bool = True) -> bool:
        """Queue ``text``: with the sound for ``name``, plain for everyone else
        (``everyone``).  False = not sent; use the normal chat instead, and
        ``last_problem`` says why."""
        self.last_problem = ""
        if not self._enabled() or not self.ready():
            if self._memory is None:
                self.last_problem = ("WolfRAT is not reading a game server on this PC "
                                     "(private lines need the server on this PC)")
            else:
                self.last_problem = ("the private-line helper is not loaded in the server yet"
                                     + (f" ({self.problem})" if self.problem else ""))
            return False
        with self._queue_lock:
            return self._queue_line(name, text, tone, everyone)

    def _queue_line(self, name: str, text: str, tone: int, everyone: bool) -> bool:
        mem = self._memory
        try:
            found = find_slot(mem, name)
            if found is None:
                self.last_problem = ("the player is not on the server any more "
                                     "(or his name there is spelt differently)")
                return False
            slot, raw_name = found
            for i in range(QUEUE):
                entry = self._shared + QUEUE_OFFSET + i * ENTRY_SIZE
                state = struct.unpack("<i", mem.read(entry, 4))[0]
                if state == QUEUED:
                    continue
                self._seq = (self._seq + 1) & 0xFFFFFFFF
                body = struct.pack("<iiiII", slot, int(tone), 1 if everyone else 0, self._seq, 0)
                mem.write(entry + _E["slot"], body)
                mem.write(entry + _E["name"], raw_name[:NAME_LEN - 1].ljust(NAME_LEN, b"\0"))
                mem.write(entry + _E["text"], tone_line(text).ljust(TEXT, b"\0"))
                mem.write(entry + _E["state"], struct.pack("<i", QUEUED))   # last: hands it over
                return True
            self.last_problem = f"the helper's queue of {QUEUE} lines is full"
            return False
        except Exception as exc:
            self._log(f"rank sound not sent: {exc}")
            self.last_problem = f"reading the server failed ({exc})"
            return False

    def stats(self) -> Optional[dict]:
        if not self.ready():
            return None
        try:
            block = read_block(self._memory, self._shared)
        except Exception:
            return None
        return {"sent": block.sent, "gone": block.gone, "frames": block.frames}
