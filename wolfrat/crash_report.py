"""What WolfRAT does with an error nobody expected (review 2026-12-15, 17-core
faults 9, 16, 17 and 27).

* Every error is APPENDED to ``wolfrat_crash.log`` in UTF-8, with the date, the
  time, the WolfRAT version and where it happened (the window, or a background
  task by name). The file is capped: past ~512 KB the oldest entries go.
  Before, each crash overwrote the last one, with no date or version, and an
  error text with a Polish or Cyrillic letter left the file empty.
* Errors in background threads are logged the same way (``threading.excepthook``).
  Before, they vanished: the windowed exe has no console to print them on.
* While WolfRAT is running, an error never opens a modal box. A modal box from
  inside the failing code stopped every timer and signal (polls, chat bot,
  balance) until someone clicked OK, and the next error opened the next box at
  once (proven by the review). Now: ONE non-modal notice, which counts any
  further errors ("3 more errors since ... see wolfrat_crash.log"), and
  WolfRAT carries on.
* Before the window is up (WolfRAT could not start at all) the old modal box
  stays: there is nothing running to stall, and the owner must see it.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from pathlib import Path

LOG_NAME = "wolfrat_crash.log"
MAX_LOG_BYTES = 512 * 1024           # past this the oldest entries go ...
KEEP_LOG_BYTES = 256 * 1024          # ... keeping the newest ~256 KB
QUIET_AFTER_CLOSE_SECONDS = 60       # a notice closed by the owner: no new one for a minute
ENTRY_MARK = "===== "


def _wire(text: str) -> None:
    try:
        from wolfrat.protocol import wire_log
        wire_log(text)
    except Exception:
        pass


def summary_of(exc_type, exc_value) -> str:
    """One line for the owner: the error's kind and message."""
    name = getattr(exc_type, "__name__", str(exc_type))
    message = str(exc_value).strip().splitlines()[0] if str(exc_value).strip() else ""
    text = f"{name}: {message}" if message else name
    return text if len(text) <= 300 else text[:297] + "..."


class CrashReporter:
    """Owns wolfrat_crash.log and the one error notice."""

    def __init__(self, log_path, version: str, *, parent=None):
        self.log_path = Path(log_path)
        self.version = str(version)
        self.parent = parent                 # callable -> the main window (or None)
        self.window_up = False               # set once the main window is running
        self.smoke_failure = None            # callable(error): the --smoke-test run
        self.errors = 0                      # every error this session
        self._lock = threading.Lock()
        self._bridge = None
        self._notice = None
        self._notice_extra = 0
        self._held = 0                       # errors not shown (quiet minute after a close)
        self._closed_at = 0.0

    # ---- the log ---------------------------------------------------------
    def write(self, exc_type, exc_value, exc_tb, where: str = "window") -> str:
        """Append one entry; return the traceback text. Never raises."""
        try:
            text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        except Exception:
            text = f"{exc_type!r}: {exc_value!r}\n"
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        entry = (f"{ENTRY_MARK}{stamp}  WolfRAT {self.version}  ({where})  =====\n"
                 f"{text.rstrip()}\n\n")
        with self._lock:
            self.errors += 1
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                self._cap_locked()
                with open(self.log_path, "a", encoding="utf-8", errors="replace") as handle:
                    handle.write(entry)
            except Exception:
                pass
        _wire(f"[CRASH] {where}: {summary_of(exc_type, exc_value)} (details in {LOG_NAME})")
        return text

    def _cap_locked(self) -> None:
        """Keep the newest ~KEEP_LOG_BYTES once the file passes MAX_LOG_BYTES."""
        try:
            size = self.log_path.stat().st_size
        except OSError:
            return
        if size <= MAX_LOG_BYTES:
            return
        with open(self.log_path, "rb") as handle:
            handle.seek(max(0, size - KEEP_LOG_BYTES))
            tail = handle.read()
        cut = tail.find(ENTRY_MARK.encode("ascii"))
        tail = tail[cut:] if cut >= 0 else tail
        note = (f"{ENTRY_MARK}{time.strftime('%Y-%m-%d %H:%M:%S')}  older entries removed "
                f"(the file is kept under {MAX_LOG_BYTES // 1024} KB)  =====\n\n").encode("utf-8")
        temp = self.log_path.with_name(self.log_path.name + ".tmp")
        with open(temp, "wb") as handle:
            handle.write(note + tail)
        os.replace(temp, self.log_path)

    # ---- the hooks ---------------------------------------------------------
    def hook(self, exc_type, exc_value, exc_tb) -> None:
        """sys.excepthook: an error on the window's thread (a click, a timer, a signal)."""
        if exc_type is not None and issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        text = self.write(exc_type, exc_value, exc_tb, where="window")
        try:                                  # a source run's console; never in the exe
            print(f"\n=== WolfRAT error ===\n{text}\n=====================")
        except Exception:
            pass
        if self.smoke_failure is not None:
            try:
                self.smoke_failure(exc_value)
            except Exception:
                pass
            return
        self._tell(summary_of(exc_type, exc_value), text)

    def thread_hook(self, args) -> None:
        """threading.excepthook: an error in a background task."""
        if args.exc_type is SystemExit:
            return
        name = getattr(args.thread, "name", None) or "unnamed"
        text = self.write(args.exc_type, args.exc_value, args.exc_traceback,
                          where=f"background task '{name}'")
        self._tell(f"In the background task '{name}': "
                   f"{summary_of(args.exc_type, args.exc_value)}", text)

    def install(self) -> None:
        sys.excepthook = self.hook
        threading.excepthook = self.thread_hook

    # ---- telling the owner ---------------------------------------------------
    def attach_qt(self) -> None:
        """Main thread, QApplication made: errors from any thread reach the
        notice through one queued signal."""
        from PyQt6.QtCore import QObject, pyqtSignal

        class _Bridge(QObject):
            error = pyqtSignal(str, str)

        self._bridge = _Bridge()
        self._bridge.error.connect(self._show_notice)

    def _tell(self, summary: str, details: str) -> None:
        if not self.window_up:
            if threading.current_thread() is threading.main_thread():
                self._startup_box(details)
            return
        bridge = self._bridge
        if bridge is None:
            return
        try:
            bridge.error.emit(summary, details)
        except Exception:                     # the window is gone (closing)
            pass

    def _startup_box(self, details: str) -> None:
        """WolfRAT could not start: the one case a box that waits for OK is right."""
        try:
            from PyQt6.QtWidgets import QApplication, QMessageBox
            if QApplication.instance() is None:
                return
            QMessageBox.critical(
                None, f"WolfRAT {self.version} could not start",
                "WolfRAT hit an error while starting and has to close.\n\n"
                f"The details are saved in {LOG_NAME} in:\n{self.log_path.parent}\n\n"
                "Send that file to BadgerLove (FMJ Squad) if this keeps happening.\n\n"
                f"{details[-800:]}")
        except Exception:
            pass

    def notice_text(self, summary: str) -> str:
        return ("WolfRAT hit an error and carried on.\n\n"
                f"{summary}\n\n"
                f"The details are saved in {LOG_NAME} in:\n{self.log_path.parent}\n\n"
                "If something stops working, restart WolfRAT. If it keeps happening, "
                "send that file to BadgerLove (FMJ Squad).")

    def _more_text(self) -> str:
        count = self._notice_extra
        if not count:
            return ""
        word = "error" if count == 1 else "errors"
        return f"{count} more {word} since this one - see {LOG_NAME}."

    def _show_notice(self, summary: str, details: str) -> None:
        """Main thread only (the bridge's slot). Never modal, never more than one."""
        try:
            from PyQt6.QtCore import Qt
            from PyQt6.QtWidgets import QMessageBox
            notice = self._notice
            if notice is not None:
                try:
                    if notice.isVisible():
                        self._notice_extra += 1
                        notice.setInformativeText(self._more_text())
                        return
                except RuntimeError:          # deleted with its parent
                    pass
                self._notice = None
            if self._closed_at and time.monotonic() - self._closed_at < QUIET_AFTER_CLOSE_SECONDS:
                self._held += 1               # it is in the log; the next notice counts it
                return
            parent = None
            try:
                parent = self.parent() if callable(self.parent) else self.parent
            except Exception:
                parent = None
            box = QMessageBox(parent)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(f"WolfRAT {self.version} - error")
            text = self.notice_text(summary)
            if self._held:
                held = self._held
                text += (f"\n\n({held} more {'error' if held == 1 else 'errors'} came in "
                         "since the last notice; they are in the file too.)")
                self._held = 0
            box.setText(text)
            box.setDetailedText(details[-4000:])
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
            box.setWindowModality(Qt.WindowModality.NonModal)
            box.setModal(False)
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            box.finished.connect(self._notice_closed)
            self._notice_extra = 0
            self._notice = box
            box.show()
        except Exception:
            pass

    def _notice_closed(self, *_args) -> None:
        self._notice = None
        self._notice_extra = 0
        self._closed_at = time.monotonic()
