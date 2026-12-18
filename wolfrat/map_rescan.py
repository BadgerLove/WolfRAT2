"""Rescan maps: let a running Joint Operations server find mission files that
were copied into its folder after it started (Dale, 2026-12-06).

The game reads its mission files once, at start-up, and MISSION ADD only looks
in that list, so a new map used to need a server restart.  WolfRAT loads a small
helper into the server (wolfrat_maprescan.dll, source
Jointops_64Hz/maprescan/payload) which makes the game run its own scan again on
its own thread and re-points the rotation to the same files.

For ONE frame the game's admin pump call is pointed at the helper; it is put
back before this returns, whatever happened.  Nothing else of the server's code
is changed.  The helper checks the server exe first and does nothing on one it
does not know.

Only works with WolfRAT on the server's own PC, and while the server is running
a game (the helper is called from the in-game frame).
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import struct
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from .map_names import MAX_FILE_NAME   # the one shared limit (31)

DLL_NAME = "wolfrat_maprescan.dll"
LOADED_PREFIX = "wolfrat_maprescan_"
EXPORT_NAME = b"WolfRatMapRescan"
MAGIC = 0x524D5257
VERSION = 1

SITE = 0x5268F1                 # call CAdminServer_ProcessFrame in Game_ProcessMainFrame
ADMIN_PUMP = 0x406F50
MISSION_EXTENSIONS = (".bms", ".npj", ".npz")
NAMES, NAME_SHOW = 16, 64

OK, NOT_THIS_EXE, NO_CATALOGUE, SCAN_FAILED, PLAYING_GONE, BAD_ROTATION = 1, 2, 3, 4, 5, 6
_WHY = {
    NOT_THIS_EXE: "This server exe is not one WolfRAT can rescan. Nothing was changed.",
    NO_CATALOGUE: "The server has no map list yet. Nothing was changed.",
    SCAN_FAILED: "The server's own scan found nothing. Nothing was changed.",
    PLAYING_GONE: ("The file of the map being played (or one in the rotation that is playing) "
                   "is no longer in the server folder. Put it back or wait for the next map. "
                   "Nothing was changed."),
    BAD_ROTATION: "The server's rotation did not read as expected. Nothing was changed.",
}


class _Shared(ctypes.LittleEndianStructure):
    _fields_ = [("magic", ctypes.c_uint32), ("version", ctypes.c_uint32), ("size", ctypes.c_uint32),
                ("ready", ctypes.c_uint32), ("hook", ctypes.c_uint32), ("request", ctypes.c_uint32),
                ("result", ctypes.c_uint32), ("runs", ctypes.c_uint32),
                ("old_count", ctypes.c_int32), ("new_count", ctypes.c_int32),
                ("added", ctypes.c_int32), ("removed", ctypes.c_int32), ("rows_moved", ctypes.c_int32),
                ("rot_count", ctypes.c_int32), ("rot_dropped", ctypes.c_int32),
                ("scan_micros", ctypes.c_uint32), ("leaked_bytes", ctypes.c_uint32),
                ("loose_flag", ctypes.c_int32), ("hook_calls", ctypes.c_uint32),
                ("failed_guard", ctypes.c_uint32),
                ("added_names", (ctypes.c_char * NAME_SHOW) * NAMES),
                ("removed_names", (ctypes.c_char * NAME_SHOW) * NAMES)]


SHARED_SIZE = ctypes.sizeof(_Shared)
REQUEST_OFFSET = _Shared.request.offset
assert SHARED_SIZE == 80 + 2 * NAMES * NAME_SHOW, SHARED_SIZE     # maprescan.c: MrShared


class MapRescanError(Exception):
    """Could not rescan; the message is for the admin."""


@dataclass
class Result:
    old_count: int = 0
    new_count: int = 0
    added: list = field(default_factory=list)       # file names (the first 16)
    added_total: int = 0
    removed: list = field(default_factory=list)
    removed_total: int = 0
    rotation_dropped: int = 0
    rows_moved: int = 0
    scan_ms: float = 0.0
    too_long: list = field(default_factory=list)    # files in the list a load would crash on

    def line(self) -> str:
        parts = []
        if self.added_total:
            names = ", ".join(self.added)
            more = self.added_total - len(self.added)
            parts.append(f"{self.added_total} new: {names}" + (f" and {more} more" if more > 0 else ""))
        else:
            parts.append("no new maps found")
        if self.removed_total:
            names = ", ".join(self.removed)
            more = self.removed_total - len(self.removed)
            parts.append(f"{self.removed_total} no longer there: {names}"
                         + (f" and {more} more" if more > 0 else ""))
        if self.rotation_dropped:
            parts.append(f"{self.rotation_dropped} taken out of the rotation (file gone)")
        text = "Maps rescanned (%d maps): %s." % (self.new_count, "; ".join(parts))
        if self.too_long:
            text += (" DO NOT ADD " + ", ".join(self.too_long) + ": a file name over "
                     f"{MAX_FILE_NAME} characters crashes the server when the map loads. Rename it.")
        return text

    def chat_line(self) -> str:
        """The !reload answer in game chat (Dale, 2026-12-18): short, the
        first new names only; the full line goes to the log."""
        if self.added_total:
            shown = ", ".join(self.added[:CHAT_NAMES])
            more = self.added_total - min(len(self.added), CHAT_NAMES)
            text = f"Map list reloaded: {self.added_total} new ({shown}" + (
                f" +{more} more)" if more > 0 else ")")
        else:
            text = "Map list reloaded: no new maps"
        if self.removed_total:
            text += f", {self.removed_total} gone"
        if self.too_long:
            text += (". DO NOT ADD " + ", ".join(self.too_long[:2])
                     + ": file name too long")
        return text


CHAT_NAMES = 3          # new map names named in the !reload chat line


def failed_chat_line(reason) -> str:
    """The !reload answer when the rescan did not run (the reason cut short)."""
    reason = " ".join(str(reason or "").split()) or "no reason given"
    if len(reason) > 80:
        reason = reason[:77].rstrip() + "..."
    return f"Map reload failed: {reason}"


# ------------------------------------------------------------ the helper DLL
def bundled_dll_path() -> Optional[str]:
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        if base:
            p = os.path.join(base, "wolfrat", DLL_NAME)
            if os.path.exists(p):
                return p
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), DLL_NAME)
    return p if os.path.exists(p) else None


_bundled_bytes: Optional[bytes] = None    # read once: the temp folder can vanish later


def materialize_dll(data_dir: str) -> tuple[str, str]:
    """Copy the bundled helper to data_dir/wolfrat_maprescan_<sha8>.dll.

    A copy Windows refuses (an antivirus, a folder WolfRAT may not write to)
    is a MapRescanError in plain words, not a raw PermissionError (review
    2026-12-15, Server 1)."""
    global _bundled_bytes
    if _bundled_bytes is None:
        src = bundled_dll_path()
        if not src:
            raise MapRescanError("WolfRAT's map rescan helper is missing from this build.")
        try:
            with open(src, "rb") as fh:
                _bundled_bytes = fh.read()
        except OSError as exc:
            raise MapRescanError("WolfRAT could not read its own map rescan helper "
                                 f"({exc.strerror or exc}).") from exc
    name = LOADED_PREFIX + hashlib.sha256(_bundled_bytes).hexdigest()[:8] + ".dll"
    dest = os.path.join(data_dir, name)
    try:
        if not os.path.exists(dest):
            os.makedirs(data_dir, exist_ok=True)
            tmp = dest + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(_bundled_bytes)
            os.replace(tmp, dest)
    except OSError as exc:
        raise MapRescanError(
            f"Not rescanned: Windows would not let WolfRAT write {name} into its folder "
            f"({exc.strerror or exc}). An antivirus may have blocked it; allow that file, "
            "or the WolfRAT folder, and try again.") from exc
    return dest, name


def call_bytes(site: int, target: int) -> bytes:
    return b"\xe8" + struct.pack("<i", target - (site + 5))


def call_target(raw: bytes, site: int) -> Optional[int]:
    if len(raw) != 5 or raw[0] != 0xE8:
        return None
    return (site + 5 + struct.unpack("<i", raw[1:])[0]) & 0xFFFFFFFF


# ------------------------------------------------------------ the server folder
def server_folder(pid: int) -> str:
    """The folder the server exe runs from ('' when Windows will not say)."""
    if sys.platform != "win32":
        return ""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k.QueryFullProcessImageNameW.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p,
                                             ctypes.POINTER(ctypes.c_uint32))
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_uint32(1024)
        if not k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return os.path.dirname(buf.value)
    finally:
        k.CloseHandle(handle)


def mission_files(folder: str) -> list:
    try:
        return sorted(n for n in os.listdir(folder)
                      if os.path.splitext(n)[1].lower() in MISSION_EXTENSIONS
                      and os.path.isfile(os.path.join(folder, n)))
    except OSError:
        return []


def too_long(names: Iterable[str]) -> list:
    return sorted(n for n in names if len(n) > MAX_FILE_NAME)


# ------------------------------------------------------------ the rescan
def _read_block(proc, address: int) -> _Shared:
    return _Shared.from_buffer_copy(proc.read(address, SHARED_SIZE))


def _text(row) -> str:
    return bytes(row).split(b"\0", 1)[0].decode("latin-1", "replace")


def rescan(pid: int, data_dir: str, known_files: Iterable[str] = (), *, timeout: float = 6.0,
           open_process: Optional[Callable] = None, open_memory: Optional[Callable] = None,
           folder_of: Callable[[int], str] = server_folder,
           clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep) -> Result:
    """Make the server (process ``pid``) read its mission files again.

    ``known_files``: the file names WolfRAT already lists for this server.  A NEW
    file whose name is over 31 characters stops the rescan before anything is
    touched (that map would crash the server the moment it loaded)."""
    if open_process is None or open_memory is None:
        from wolfrat import lag_comp, weather
        open_process = open_process or (lambda p: lag_comp.ServerProcess(p))
        open_memory = open_memory or (lambda p: weather.ProcessMemory(p, writable=True))

    folder = folder_of(pid)
    known = {str(n).casefold() for n in known_files}
    on_disk = mission_files(folder) if folder else []
    new_long = [n for n in too_long(on_disk) if n.casefold() not in known]
    if new_long:
        raise MapRescanError(
            "Not rescanned: " + ", ".join(new_long) + f" has a file name over {MAX_FILE_NAME} "
            "characters (with the extension). The server crashes when such a map loads. "
            "Rename the file, then rescan.")

    path, name = materialize_dll(data_dir)
    try:
        proc = open_process(pid)
    except Exception as exc:
        raise MapRescanError(f"WolfRAT could not open the server process ({exc}).") from exc
    try:
        try:
            base = proc.modules().get(name.lower())
            if not base:
                base = proc.load_library(path)
            shared = proc._remote_export(base, EXPORT_NAME)
        except MapRescanError:
            raise
        except Exception as exc:
            raise MapRescanError("WolfRAT could not load its map rescan helper into the server "
                                 f"({exc}).") from exc
        if not shared:
            raise MapRescanError("The map rescan helper loaded but did not answer.")
        block = _read_block(proc, shared)
        if block.magic != MAGIC or block.version != VERSION or block.size != SHARED_SIZE:
            raise MapRescanError("The map rescan helper in the server is not this WolfRAT's.")
        if not block.ready:
            raise MapRescanError(_WHY[NOT_THIS_EXE] + f" (check {block.failed_guard})")

        raw = proc.read(SITE, 5)
        target = call_target(raw, SITE)
        ours = {block.hook}
        if target != ADMIN_PUMP and target not in ours:
            # A copy of the helper from another WolfRAT build may have been left on it.
            other = False
            for mod_name, mod_base in proc.modules().items():
                if mod_name.startswith(LOADED_PREFIX) and mod_base != base:
                    try:
                        addr = proc._remote_export(mod_base, EXPORT_NAME)
                        other = other or (addr and _read_block(proc, addr).hook == target)
                    except Exception:
                        pass
            if not other:
                raise MapRescanError("Another tool has changed the server at the place the "
                                     "rescan needs. Nothing was changed.")
        stock = call_bytes(SITE, ADMIN_PUMP)
        memory = open_memory(pid)
        try:
            proc.write(shared + REQUEST_OFFSET, struct.pack("<I", 0))
            memory.write_code([(SITE, call_bytes(SITE, block.hook))], restore=[(SITE, raw)])
            state = 0
            try:
                def request() -> int:
                    return struct.unpack("<I", proc.read(shared + REQUEST_OFFSET, 4))[0]

                def wait(while_states: tuple) -> int:
                    deadline = clock() + timeout
                    now = request()
                    while now in while_states and clock() < deadline:
                        sleep(0.005)
                        now = request()
                    return now

                proc.write(shared + REQUEST_OFFSET, struct.pack("<I", 1))
                state = wait((1,))
                if state == 1:
                    # Never picked up: take the request back before the call is
                    # restored, then look once more (the game may have taken it
                    # in the same instant).
                    proc.write(shared + REQUEST_OFFSET, struct.pack("<I", 0))
                    sleep(0.05)
                    state = request()
                    state = 1 if state == 0 else state
                if state == 2:                      # it has started: let it finish
                    state = wait((2,))
            finally:
                memory.write_code([(SITE, stock)])
        finally:
            close = getattr(memory, "close", None)
            if close:
                close()
        if state != 3:
            raise MapRescanError("The server did not take the rescan (it only works while the "
                                 "server is running a game, and is not frozen). Nothing was changed."
                                 if state != 2 else
                                 "The server started the rescan and did not finish it. "
                                 "Check the server.")
        block = _read_block(proc, shared)
        if block.result != OK:
            raise MapRescanError(_WHY.get(block.result, f"The rescan failed (code {block.result})."))
        added = [t for t in (_text(r) for r in block.added_names) if t][:max(0, block.added)]
        removed = [t for t in (_text(r) for r in block.removed_names) if t][:max(0, block.removed)]
        return Result(block.old_count, block.new_count, added, block.added, removed, block.removed,
                      block.rot_dropped, block.rows_moved, block.scan_micros / 1000.0,
                      too_long(on_disk))
    finally:
        close = getattr(proc, "close", None)
        if close:
            close()


__all__ = ["rescan", "Result", "MapRescanError", "failed_chat_line", "server_folder", "mission_files", "too_long",
           "materialize_dll", "MAX_FILE_NAME"]
