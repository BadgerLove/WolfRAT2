"""The Mods tab's "Mod activity" log, kept on disk as well (11-mods 3.9).

Before this it lived only in the window: closing WolfRAT or pressing Clear Log lost
the record of who kicked and banned whom, and a WolfRAT left running for weeks only
grew it.  Now every line also goes to a dated file in the same "logs" folder as the
wire logs (``wolfrat_mod_activity_<date>.log``, one per day, the PC's own time), and
the window keeps the newest ``KEEP_ON_SCREEN`` lines.  Writing never raises: a full or
read-only disk costs the file line, never the action.
"""

from __future__ import annotations

import os
import time
from typing import Callable, Optional

from PyQt6.QtWidgets import QListWidget

KEEP_ON_SCREEN = 500


def _default_folder() -> str:
    from wolfrat import protocol
    return protocol._wire_log_dir()


class ModActivityLog(QListWidget):
    def __init__(self, folder: Optional[Callable[[], str]] = None, parent=None) -> None:
        super().__init__(parent)
        self._folder = folder or _default_folder
        self._failed_once = False

    def path_for(self, when: Optional[float] = None) -> str:
        day = time.strftime("%Y-%m-%d", time.localtime(when))
        return os.path.join(self._folder(), f"wolfrat_mod_activity_{day}.log")

    def addItem(self, item) -> None:          # noqa: N802 (Qt's name)
        super().addItem(item)
        while self.count() > KEEP_ON_SCREEN:
            self.takeItem(0)
        text = item if isinstance(item, str) else getattr(item, "text", lambda: str(item))()
        self._write(str(text))

    def _write(self, text: str) -> None:
        try:
            path = self.path_for()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d ") + text.replace("\r", " ").replace("\n", " ") + "\n")
        except OSError as exc:
            if not self._failed_once:
                self._failed_once = True
                try:
                    from wolfrat.protocol import wire_log
                    wire_log(f"[MODS] could not write the Mod activity file: {exc}")
                except Exception:
                    pass


__all__ = ["ModActivityLog", "KEEP_ON_SCREEN"]
