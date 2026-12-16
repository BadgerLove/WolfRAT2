"""The "End of map scoreboard" box in the Settings tab (Dale, 2026-12-09).

Owns the settings file and the ``ScoreboardTimer``.  Borrows the Weather tab's
server handle as a server ticker (like the Restore disconnected stats box) and
checks it four times a second, so the cut lands within a quarter of a second of
the map ending.
"""

from __future__ import annotations

import json
import os
from typing import Callable

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QCheckBox, QGroupBox, QHBoxLayout, QLabel, QSlider, QSpinBox, QVBoxLayout

from wolfrat import safe_store
from wolfrat import manual_mode
from wolfrat.scoreboard_time import (DEFAULT_SECONDS, MAX_SECONDS, MIN_SECONDS, STOCK_SECONDS,
                                     ScoreboardTimer, status_text)

SETTINGS_FILE = "wolfrat_scoreboard_time.json"
TICK_MS = 250

# the Limits & Timers sliders' look (SettingsTab._build_ui)
SLIDER_STYLE = """
    QSlider::groove:horizontal { background: #1a1a00; height: 8px; border-radius: 4px; }
    QSlider::handle:horizontal { background: #e8c840; width: 16px; height: 16px; margin: -4px 0; border-radius: 8px; }
    QSlider::handle:horizontal:hover { background: #ffd700; }
    QSlider::sub-page:horizontal { background: #3a3a00; border-radius: 4px; }
"""
SPIN_STYLE = """
    QSpinBox { background-color: #0a0a00; color: #e8c840; border: 1px solid #3a3a00; padding: 4px;
               border-radius: 4px; font-size: 11pt; font-weight: bold; }
    QSpinBox::up-button, QSpinBox::down-button { width: 0; height: 0; border: none; }
    QSpinBox:focus { border: 1px solid #e8c840; background-color: #1a1a00; }
"""


class ScoreboardTimePanel(QGroupBox):
    def __init__(self, folder: str, log: Callable[[str], None] = lambda _t: None, parent=None) -> None:
        super().__init__("End of map scoreboard", parent)
        self._path = os.path.join(folder, SETTINGS_FILE)
        self._log = log
        self.timer = ScoreboardTimer(log=log, skip=manual_mode.skip)
        saved = self._load()
        self.timer.enabled = saved.get("enabled") is True
        try:
            seconds = int(saved.get("seconds", DEFAULT_SECONDS))
        except (TypeError, ValueError, OverflowError):      # 'Infinity' / 1e999 (verify N-S11)
            seconds = DEFAULT_SECONDS
        self.timer.seconds = min(MAX_SECONDS, max(MIN_SECONDS, seconds))
        self._memory = None
        self._writable = False
        self._last_error = ""
        self._build()
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick)
        self._clock.start(TICK_MS)

    # ---- settings file ----------------------------------------------------------
    _LABEL = "Scoreboard time settings (wolfrat_scoreboard_time.json)"

    def _load(self) -> dict:
        # safe_store (review-1215 17-core pattern 1): BOM-tolerant; a damaged
        # file is kept as .damaged-<date> and the owner told, never read as
        # "no settings" and saved over.
        return safe_store.load_data(self._path, label=self._LABEL)

    def _save(self) -> None:
        safe_store.save(self._path, {"enabled": self.timer.enabled, "seconds": self.timer.seconds}, label=self._LABEL)

    # ---- UI -------------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.on_box = QCheckBox("Shorter scoreboard at the end of a map")
        self.on_box.setChecked(self.timer.enabled)
        self.on_box.setToolTip(
            f"When a map ends the game shows the scoreboard for {STOCK_SECONDS:.0f} seconds\n"
            "before the next map loads. Tick this to cut it to the time below.\n"
            "Needs WolfRAT on the same PC as the server.")
        self.on_box.toggled.connect(self._toggled)
        layout.addWidget(self.on_box)

        row = QHBoxLayout()
        row.addWidget(QLabel("Scoreboard [s]:"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(MIN_SECONDS, MAX_SECONDS)
        self.slider.setValue(self.timer.seconds)
        self.slider.setStyleSheet(SLIDER_STYLE)
        self.spin = QSpinBox()
        self.spin.setRange(MIN_SECONDS, MAX_SECONDS)
        self.spin.setValue(self.timer.seconds)
        self.spin.setFixedWidth(70)
        self.spin.setStyleSheet(SPIN_STYLE)
        self.slider.valueChanged.connect(self.spin.setValue)
        self.spin.valueChanged.connect(self.slider.setValue)
        self.spin.valueChanged.connect(self._seconds_changed)
        row.addWidget(self.slider, 1)
        row.addWidget(self.spin)
        layout.addLayout(row)

        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)
        self.refresh_status()

    def _toggled(self, checked: bool) -> None:
        self.timer.enabled = checked
        self._save()
        self._log(f"{'on' if checked else 'off'} ({self.timer.seconds} s)")
        self.refresh_status()

    def _seconds_changed(self, value: int) -> None:
        self.timer.seconds = int(value)
        self._save()
        self.refresh_status()

    def refresh_status(self) -> None:
        self.status_lbl.setText(status_text(self.timer, self._memory is not None))

    # ---- the Weather tab's server handle --------------------------------------------
    def wants_write(self) -> bool:
        return self.timer.enabled

    def no_server(self, _text: str) -> None:
        self._memory = None
        self._writable = False

    def server_tick(self, memory, writable: bool) -> None:
        self._memory = memory
        self._writable = bool(writable)

    def _tick(self) -> None:
        try:
            self.timer.tick(self._memory, self._writable)
        except Exception as exc:                 # never let the timer die; one line per new error
            text = f"tick failed: {exc}"
            if text != self._last_error:
                self._last_error = text
                self._log(text)
        self.refresh_status()
