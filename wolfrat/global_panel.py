"""The "Global TAC MMR, stats and ranks" box in the Players tab (Dale 2026-12-13).

Two tick boxes for the owner, TAC mod servers only, and the server's key from the hub:
* Use global TAC MMR
* Use global TAC stats and ranks
Without a key the hub has accepted, or on a server that is not running the TAC mod, the boxes do
nothing and the line under them says why.  The link itself is global_stats.GlobalLink (its own
thread); nothing here waits for the hub.
"""

from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from wolfrat.global_stats import GlobalLink

TICK_MS = 2000


class GlobalStatsPanel(QGroupBox):
    def __init__(self, folder: str, matches_path: str, log: Callable[[str], None] = lambda _t: None,
                 server_pid: Callable[[], Optional[int]] = lambda: None, link: Optional[GlobalLink] = None,
                 parent=None) -> None:
        super().__init__("Global TAC MMR, stats and ranks", parent)
        self.link = link if link is not None else GlobalLink(folder, matches_path, log=log, server_pid=server_pid)
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_status)
        self._timer.start(TICK_MS)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        intro = QLabel("One rating, one set of stats and one rank ladder for every TAC server that uses the "
                       "FMJ hub. Free; one key per server, from the FMJ Discord.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        row = QHBoxLayout()
        row.addWidget(QLabel("Server key:"))
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("paste the key the hub owner gave this server")
        self.key_edit.setText(self.link.settings["key"])
        row.addWidget(self.key_edit, 1)
        self.show_btn = QPushButton("Show")
        self.show_btn.setCheckable(True)
        self.show_btn.toggled.connect(self._show_key)
        row.addWidget(self.show_btn)
        self.save_btn = QPushButton("Use this key")
        self.save_btn.clicked.connect(self._save_key)
        row.addWidget(self.save_btn)
        layout.addLayout(row)
        self.mmr_box = QCheckBox("Use global TAC MMR")
        self.mmr_box.setChecked(self.link.settings["use_mmr"])
        self.mmr_box.setToolTip(
            "The player rating comes from the hub: one rating built from every TAC server using it,\n"
            "worked out the same way as WolfRAT's own. The balance, join placement, !mmr, the Ratings\n"
            "table, the Players tab and the web admin all use it. The hub's rules count (maps left out,\n"
            "team play, deathmatch, linked names). This server's rounds are sent to the hub.\n"
            "Untick to go back to this server's own rating at once.")
        self.mmr_box.toggled.connect(lambda on: self._toggled(use_mmr=on))
        layout.addWidget(self.mmr_box)
        self.stats_box = QCheckBox("Use global TAC stats and ranks")
        self.stats_box.setChecked(self.link.settings["use_stats"])
        self.stats_box.setToolTip(
            "!stats, !rank, !kd, rank-up announcements and the web admin's rank and XP come from the\n"
            "hub: every player's totals over all TAC servers using it, and the hub's rank ladder.\n"
            "Rank-ups are still announced here when play on this server takes a player up a rank.\n"
            "The Stats, XP and ranks box below still decides what is shown and announced.\n"
            "Untick to go back to this server's own totals at once.")
        self.stats_box.toggled.connect(lambda on: self._toggled(use_stats=on))
        layout.addWidget(self.stats_box)
        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)
        self.refresh_status()

    def _show_key(self, shown: bool) -> None:
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password)
        self.show_btn.setText("Hide" if shown else "Show")

    def _save_key(self) -> None:
        self.link.configure(key=self.key_edit.text())
        self.refresh_status()

    def _toggled(self, **change) -> None:
        self.link.configure(**change)
        self.refresh_status()

    def refresh_status(self) -> None:
        tac = self.link.tac
        for box in (self.mmr_box, self.stats_box):
            box.setEnabled(tac is not False)        # greyed out on a server that is not running TAC
        text = self.link.describe_now()
        if tac is None and self.link.settings["key"]:
            text += " (Not seen the server yet, so not known whether it runs the TAC mod.)"
        self.status_lbl.setText(text)

    # ---- life ---------------------------------------------------------------------------------
    def start(self) -> None:
        self.link.start()

    def shutdown(self) -> None:
        self._timer.stop()
        self.link.stop()
