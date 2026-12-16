"""The "Restore disconnected stats" box in the Players tab (was "Player Stats" /
"Save player stats" until 2.10.19: Dale renamed it so it is not confused with the
Stats, XP and ranks box beside it).  It also holds a second tick box,
"Keep stats on team change" (Dale 2026-12-10, for tournaments): on by default.

Owns the settings file and the `StatsKeeper`.  It borrows the Weather tab's server
handle as a server ticker (see ``WeatherTab._server_tickers``); the main window
gives it somewhere to log and who to tell when a player's stats go back.
"""

from __future__ import annotations

import json
import os
from typing import Callable

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QGroupBox, QLabel, QVBoxLayout

from wolfrat import manual_mode
from wolfrat import safe_store
from wolfrat.keep_stats import StatsKeeper, status_text

SETTINGS_FILE = "wolfrat_keep_stats.json"
TICK_MS = 1000


class KeepStatsPanel(QGroupBox):
    def __init__(self, folder: str, log: Callable[[str], None] = lambda _text: None,
                 restored: Callable[[str, int, int], None] = lambda _n, _k, _d: None,
                 parent=None) -> None:
        super().__init__("Restore disconnected stats", parent)
        self._path = os.path.join(folder, SETTINGS_FILE)
        self.keeper = StatsKeeper(log=log, restored=restored)
        self.keeper.quiet = manual_mode.quiet          # 04-players #12: nothing written in Manual mode
        settings = self._load()
        self.keeper.enabled = settings.get("enabled", True) is not False
        self.keeper.keep_on_team_change = settings.get("team_change", True) is not False
        self.keeper.hand_over_hung = settings.get("hung_copy", True) is not False
        self._log = log
        self._memory = None
        self._reader = None                       # the same handle, writable or not
        self.waiting_reason = ""                  # why there is no server handle (Weather tab's words)
        self._build()
        self._timer = QTimer(self)                # the Weather tab only polls every 5 s
        self._timer.timeout.connect(self._tick)
        self._timer.start(TICK_MS)

    # ---- settings file ----------------------------------------------------------
    _LABEL = "Restore disconnected stats settings (wolfrat_keep_stats.json)"

    def _load(self) -> dict:
        # safe_store (review-1215 17-core pattern 1): BOM-tolerant; a damaged
        # file is kept as .damaged-<date> and the owner told, never read as
        # "no settings" and saved over.
        return safe_store.load_data(self._path, label=self._LABEL)

    def _save(self) -> None:
        safe_store.save(self._path, {"enabled": self.keeper.enabled,
                           "team_change": self.keeper.keep_on_team_change,
                           "hung_copy": self.keeper.hand_over_hung}, label=self._LABEL)

    # ---- UI -------------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.save_box = QCheckBox("Restore disconnected stats")
        self.save_box.setChecked(self.keeper.enabled)
        self.save_box.setToolTip(
            "Everyone's kills, deaths and exp points are saved while they play.\n"
            "If they lose connection or crash, they get them back when they rejoin\n"
            "the same round. Saved stats end when the round ends.")
        self.save_box.toggled.connect(self._toggled)
        layout.addWidget(self.save_box)
        self.team_box = QCheckBox("Keep stats on team change")
        self.team_box.setChecked(self.keeper.keep_on_team_change)
        self.team_box.setToolTip(
            "The game wipes a player's kills, deaths and exp points when they change team:\n"
            "switching sides, auto-balance, Swap or WolfRAT's team balance.\n"
            "With this ticked they keep them on the new side.\n"
            "An admin's Zero Score still zeroes them.")
        self.team_box.toggled.connect(self._team_toggled)
        layout.addWidget(self.team_box)
        self.hung_box = QCheckBox("Rejoin while the old connection hangs")
        self.hung_box.setChecked(self.keeper.hand_over_hung)
        self.hung_box.setToolTip(
            "When a player's game hangs, the server keeps their old copy for up to 2 minutes,\n"
            "so a quick rejoin starts at zero with their name on the list twice.\n"
            "With this ticked the old copy's kills, deaths and exp points move to the new\n"
            "one as soon as they are back in the match. Only when the name AND the\n"
            "IP address match, so two different players with one name are never touched.")
        self.hung_box.toggled.connect(self._hung_toggled)
        layout.addWidget(self.hung_box)
        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)
        self.refresh_status()

    def _toggled(self, checked: bool) -> None:
        self.keeper.enabled = checked
        if not checked:
            self.keeper.forget_saved()
        self._save()
        self.refresh_status()

    def _team_toggled(self, checked: bool) -> None:
        self.keeper.keep_on_team_change = checked
        self._save()
        self.refresh_status()

    def _hung_toggled(self, checked: bool) -> None:
        self.keeper.hand_over_hung = checked
        self._save()
        self.refresh_status()

    def refresh_status(self) -> None:
        self.status_lbl.setText(status_text(self.keeper, self.waiting_reason))

    # ---- the Weather tab's server handle --------------------------------------------
    def wants_write(self) -> bool:
        return self.keeper.active

    def set_watcher(self, watch) -> None:
        """Hand every player's counters on once a second (the Stats, XP and ranks box)."""
        self.keeper.watch = watch

    def no_server(self, text: str) -> None:
        self._memory = None
        self._reader = None
        # 04-players #17: the real reason (another PC, an exe WolfRAT doesn't know ...) is
        # shown in this box and the stats box, not only on the Weather tab.
        self.waiting_reason = str(text or "").strip()

    def server_tick(self, memory, writable: bool) -> None:
        self._memory = memory if writable else None
        self._reader = memory
        self.waiting_reason = ""

    def _tick(self) -> None:
        try:
            self.keeper.tick(self._memory, reader=self._reader)
        except Exception as exc:                 # never let the timer die
            self._log(f"tick failed: {exc}")
        self.refresh_status()
