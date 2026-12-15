"""Tell the owner, once and without blocking, about settings files WolfRAT
could not read (see ``safe_store``).

After the window opens: one non-modal box listing every file problem found
while the pages were built, plus a line in the status bar.  Problems found
later (a file changed by a second WolfRAT, a file read after start) go to the
status bar.  Never a crash box, never modal.
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QMessageBox

from wolfrat import safe_store

TITLE = "WolfRAT: settings files"


def summary(problems) -> str:
    """Plain-English text for the box: one paragraph per file."""
    lines = ["WolfRAT found a problem with some of its settings files:", ""]
    for problem in problems:
        lines.append("- " + problem.message)
    lines += ["", "WolfRAT is running. The copies named above are in the WolfRAT folder "
                  "if you want to look at them."]
    return "\n".join(lines)


def status_text(problem) -> str:
    return f"Settings file: {problem.message}"


class _Bridge(QObject):
    arrived = pyqtSignal(object)        # a Problem, from any thread


class FileNotice(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.box = None
        self.shown = []
        self._bridge = _Bridge(self)
        self._bridge.arrived.connect(self._later)
        self._ready = False
        self._callback = lambda problem: self._bridge.arrived.emit(problem)
        safe_store.add_listener(self._callback)

    def show_now(self) -> None:
        """Show what has been found so far (once), then let held saves go."""
        problems = safe_store.problems()
        self.shown = list(problems)
        self._ready = True
        if problems:
            try:
                box = QMessageBox(self.window)
                box.setWindowTitle(TITLE)
                box.setIcon(QMessageBox.Icon.Warning)
                box.setText(summary(problems))
                box.setStandardButtons(QMessageBox.StandardButton.Ok)
                box.setModal(False)
                box.show()
                self.box = box
                self.window.statusBar().showMessage(status_text(problems[-1]))
            except Exception:
                pass
        safe_store.mark_shown()

    def _later(self, problem) -> None:
        if not self._ready or problem in self.shown:
            return
        self.shown.append(problem)
        try:
            self.window.statusBar().showMessage(status_text(problem))
        except Exception:
            pass

    def detach(self) -> None:
        safe_store.remove_listener(self._callback)


def attach(window) -> FileNotice:
    """Call once the window is on screen."""
    notice = FileNotice(window)
    QTimer.singleShot(0, notice.show_now)
    return notice
