"""The Update button's last steps: check what was downloaded, then swap it in
(review 2026-12-15, 17-core faults 7, 8, 19 and 28).

Before:
* a download cut short, or a web page (hotel Wi-Fi, an ISP block page) served
  as "200 OK", was swapped in over WolfRAT2.exe, and the old exe was thrown
  away: WolfRAT would not start again and had to be downloaded by hand;
* the swap batch had the paths pasted into its text. cmd reads a batch in the
  OEM code page and expands every %, so a folder or Windows user name with
  u-umlaut, l-stroke or a % made the swap silently never happen;
* when the old exe stayed locked, the log still said "Update complete".

Now:
* the download is checked before anything is touched: the full length the
  server announced, the size and SHA-256 published in version.json
  (``exe_size`` / ``exe_sha256``, when the release adds them), an exe header
  ("MZ") and a sane minimum size;
* it is saved next to the exe (same drive, and no user name in the path);
* the batch is plain ASCII and reads every path from an environment variable
  (WR_NEW, WR_EXE, WR_OLD, WR_LOG, WR_FAIL), which cmd takes as Unicode and
  never expands again;
* the old exe is kept as ``<exe name>.old``;
* a failed swap says so in ``_update.log`` and leaves ``_update_failed.txt``,
  which the next start reads out to the owner.
"""

from __future__ import annotations

import hashlib
import os
import re

UPDATE_FILE = "WolfRAT2_update.exe"
FAILED_MARKER = "_update_failed.txt"
BATCH_NAME = "_update.bat"
LOG_NAME = "_update.log"
OLD_SUFFIX = ".old"
MIN_EXE_BYTES = 5_000_000          # the real exe is ~70 MB; a web page is a few KB
SWAP_TRIES = 150                   # about 2.5 minutes for the old WolfRAT to close


class BadDownload(Exception):
    """What arrived is not the update. The message is for the owner."""


def expected_from(wolfrat_data) -> tuple:
    """(size or None, lower-case sha256 or None) from version.json's wolfrat block.
    Missing or malformed values count as not published."""
    data = wolfrat_data if isinstance(wolfrat_data, dict) else {}
    size = data.get("exe_size")
    try:
        size = int(size) if size is not None and not isinstance(size, bool) else None
    except (TypeError, ValueError):
        size = None
    if size is not None and size <= 0:
        size = None
    digest = data.get("exe_sha256")
    digest = str(digest).strip().lower() if isinstance(digest, str) else None
    if digest is not None and not re.fullmatch(r"[0-9a-f]{64}", digest):
        digest = None
    return size, digest


def _mb(count: int) -> str:
    return f"{count / 1_000_000:.1f} MB"


def check_download(*, head: bytes, got: int, content_length: int = 0,
                   expected_size=None, expected_sha256=None, sha256_hex: str = "") -> None:
    """Raise BadDownload (plain words) unless this is a whole, real exe."""
    nothing = "Nothing was changed: you are still on the version you had."
    if content_length and got != content_length:
        raise BadDownload(
            f"The download stopped early ({_mb(got)} of {_mb(content_length)}). "
            f"{nothing} Try the update again.")
    if head[:2] != b"MZ":
        raise BadDownload(
            "What arrived is not a program (it may be a web page from your network, "
            "for example a hotel or public Wi-Fi sign-in page). "
            f"{nothing} Try again on another connection.")
    if expected_size is not None and got != expected_size:
        have, want = _mb(got), _mb(expected_size)
        if have == want:                 # a near miss: the bytes say it (verify C17)
            have, want = f"{got:,} bytes", f"{expected_size:,} bytes"
        raise BadDownload(
            f"The download is the wrong size ({have}, the update is {want}). "
            f"{nothing} Try the update again.")
    if got < MIN_EXE_BYTES:
        raise BadDownload(
            f"The download is far too small to be WolfRAT ({_mb(got)}). "
            f"{nothing} Try the update again.")
    if expected_sha256 and sha256_hex.lower() != expected_sha256:
        raise BadDownload(
            "The download does not match the published update (its fingerprint is "
            f"different). {nothing} Try the update again.")


def sha256_of(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_update_batch(tries: int = SWAP_TRIES) -> str:
    """The swap batch. Plain ASCII, no paths in it: every path comes from the
    environment (see ``update_env``).

    It waits until the old exe can be opened for writing, which fails while
    it is still running (rename alone is not enough: Windows lets a running
    exe be renamed). That tests the real file, so a renamed exe or another
    WolfRAT elsewhere cannot confuse it. Then: old exe -> .old, new -> exe,
    start it. Every failure is logged as "update NOT applied", leaves the
    reason in WR_FAIL for the next start, and puts the old exe back.
    """
    return (
        "@echo off\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        'echo [%date% %time%] Update started>> "%WR_LOG%"\r\n'
        "set /a tries=0\r\n"
        ":retry\r\n"
        '2>nul (>>"%WR_EXE%" (call )) || goto wait\r\n'
        'move /y "%WR_EXE%" "%WR_OLD%" >> "%WR_LOG%" 2>&1 && goto moved\r\n'
        ":wait\r\n"
        "set /a tries+=1\r\n"
        f"if %tries% geq {int(tries)} goto locked\r\n"
        "ping -n 2 127.0.0.1 >nul\r\n"
        "goto retry\r\n"
        ":moved\r\n"
        'move /y "%WR_NEW%" "%WR_EXE%" >> "%WR_LOG%" 2>&1 || goto putback\r\n'
        'if exist "%WR_FAIL%" del /f /q "%WR_FAIL%" >nul 2>&1\r\n'
        'echo [%date% %time%] Update complete, the old version is kept beside it as .old, launching>> "%WR_LOG%"\r\n'
        'start "" "%WR_EXE%"\r\n'
        "goto end\r\n"
        ":putback\r\n"
        'move /y "%WR_OLD%" "%WR_EXE%" >> "%WR_LOG%" 2>&1\r\n'
        'echo [%date% %time%] ERROR: update NOT applied, the new version could not be put in place; the old one is back>> "%WR_LOG%"\r\n'
        'echo the new version could not be put in place> "%WR_FAIL%"\r\n'
        'start "" "%WR_EXE%"\r\n'
        "goto end\r\n"
        ":locked\r\n"
        f'echo [%date% %time%] ERROR: update NOT applied, the old version was still running after {int(tries)} tries>> "%WR_LOG%"\r\n'
        'echo the old version was still running and could not be replaced> "%WR_FAIL%"\r\n'
        ":end\r\n"
        "endlocal\r\n"
        'del "%~f0"\r\n'
    )


def update_env(base_env, *, new_path, exe_path, exe_dir=None, batch_path=None) -> dict:
    """``base_env`` plus the WR_* paths the batch reads."""
    exe_path = os.path.abspath(exe_path)
    folder = os.path.abspath(exe_dir or os.path.dirname(exe_path))
    env = dict(base_env)
    env.update({
        "WR_NEW": os.path.abspath(new_path),
        "WR_EXE": exe_path,
        "WR_OLD": exe_path + OLD_SUFFIX,
        "WR_LOG": os.path.join(folder, LOG_NAME),
        "WR_FAIL": os.path.join(folder, FAILED_MARKER),
    })
    if batch_path:
        env["WR_BAT"] = os.path.abspath(batch_path)
    return env


def batch_command() -> str:
    """cmd's command line: the batch path comes from WR_BAT too, so a % or a
    non-English letter in the folder name is never read as text. No ``call``
    (it expands % a second time). The doubled quotes: cmd /c strips the outer
    pair, the inner pair keeps a path with spaces whole. /d: no AutoRun
    commands from the registry."""
    return 'cmd /d /c ""%WR_BAT%""'


def write_batch(path, tries: int = SWAP_TRIES) -> None:
    """Raises OSError when the folder cannot be written (Program Files, no admin)."""
    with open(path, "w", encoding="ascii", newline="") as handle:
        handle.write(build_update_batch(tries))


def take_failed_marker(folder) -> str | None:
    """The reason the last update failed (and forget it), or None."""
    path = os.path.join(folder, FAILED_MARKER)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="ascii", errors="replace") as handle:
            reason = handle.read().strip() or "unknown reason"
    except OSError:
        reason = "unknown reason"
    try:
        os.remove(path)
    except OSError:
        pass
    return reason


def remove_leftover(folder) -> None:
    """A downloaded update left behind by a failed or cancelled update."""
    for name in (UPDATE_FILE, UPDATE_FILE + ".part"):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
