"""The "Match records" box in the Players tab: one tick box (on by default) and a line that
always says what the collector is doing, or why it is not doing it (Dale 2026-12-11).

Owns the settings file and the ``MatchCollector`` (mmr_collector.py), which runs on its own
thread.  Nothing here talks to the server.
"""

from __future__ import annotations

import json
import os
from typing import Callable

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QGroupBox, QLabel, QVBoxLayout

from wolfrat.mmr_collector import DATABASE_FILE, MatchCollector

SETTINGS_FILE = "wolfrat_matches.json"
TICK_MS = 2000


class MatchRecordsPanel(QGroupBox):
    def __init__(self, folder: str, log: Callable[[str], None] = lambda _text: None,
                 quiet: Callable[[], bool] = lambda: False, collector=None, parent=None) -> None:
        super().__init__("Match records", parent)
        self._path = os.path.join(folder, SETTINGS_FILE)
        self.collector = collector if collector is not None else MatchCollector(folder, log=log, quiet=quiet)
        self.collector.enabled = self._load().get("enabled", True) is not False
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_status)
        self._timer.start(TICK_MS)

    # ---- settings file ----------------------------------------------------------
    def _load(self) -> dict:
        try:
            with open(self._path) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        try:
            with open(self._path, "w") as f:
                json.dump({"enabled": self.collector.enabled}, f, indent=2)
        except OSError:
            pass

    # ---- UI -------------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.keep_box = QCheckBox("Keep match records (for the player rating)")
        self.keep_box.setChecked(self.collector.enabled)
        self.keep_box.setToolTip(
            "WolfRAT writes down every round on this server: who won, each player's stats\n"
            "for each side they were on, and every kill. The player rating (MMR) will be\n"
            "worked out from these records, so the sooner they start the better.\n"
            "It only reads the server, and it needs WolfRAT on the server's PC.\n"
            f"The records stay on this PC, in {DATABASE_FILE}. IP addresses are not stored in it.")
        self.keep_box.toggled.connect(self._toggled)
        layout.addWidget(self.keep_box)
        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)
        self.refresh_status()

    def _toggled(self, checked: bool) -> None:
        self.collector.enabled = checked
        self._save()
        self.refresh_status()

    def refresh_status(self) -> None:
        if not self.collector.enabled:
            text = "Off: no match records are being kept."
        else:
            text = self.collector.status
        ratings = getattr(self.collector, "ratings", None)
        if ratings is not None:
            known = ratings.known()
            text += "\nRatings (MMR): %d player%s rated." % (known, "" if known == 1 else "s")
        self.status_lbl.setText(text)

    def rating_text(self, name: str):
        """The number, "NEW", or None when there are no ratings (the web admin shows it)."""
        return self.collector.rating_text(name)

    def balance_rating(self, name: str):
        """The rating the team balance uses, None with no ratings (auto_balance.py)."""
        return self.collector.balance_rating(name)

    def round_now(self):
        """(round id, seconds since it started) or None."""
        return self.collector.round_now()

    # ---- life -------------------------------------------------------------------------
    def start(self) -> None:
        self.collector.start()

    def shutdown(self) -> None:
        self._timer.stop()
        self.collector.stop()
