"""The Manual mode question and its switch on the Server tab (manual_mode.py)."""
from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from wolfrat import manual_mode

ASK = "ask"        # the panel's button while the question is unanswered

# What really goes quiet and what keeps working (review 2026-12-15, 06 M4: the
# old lists left out half of it).  Every automatic line or action over the
# admin link is held, by its own check and by the backstop in the one send
# helper (manual_mode.held).
STAYS_ON = ("the chat log, the player list, the map list, kills, deaths and XP, and every "
            "button you press yourself (kick, ban, swap, warn, chat, change map, settings, "
            "weapons, Start Vote Now, Try it now, Send now) and everything you do on the phone "
            "page: its Kick, Ban, Warn and Time left buttons and the commands you type there "
            "(a !vote or !skip you start from the phone works as normal when votes are "
            "switched on: the players' !yes is counted for it).")
GOES_QUIET = ("public and private welcome lines, the where-from line, timed messages, killing "
              "sprees, first blood, lead and zone announcements, rank-up lines and the rank-up "
              "sound, replies to chat commands (!kd, !switch, !vote, !skip, !mycmd and the "
              "moderator commands), a player's own !vote or !skip that is already running, the bad "
              "word filter, anti-spam, auto-balance, automatic map votes (one already running "
              "stops too), Map Weapons, moderator entrances, connection checks, the ban list's "
              "automatic kicks, idle kick, the shorter end-of-map scoreboard, match records "
              "for the player rating (a round being played is kept open, not cut in two), "
              "giving back a rejoining player's stats (Restore disconnected stats), and "
              "sending to and reading from the global stats hub (rounds wait and go "
              "afterwards, nothing is lost).")
MEMORY_ON = ("On the server's own PC these keep running in Manual mode on purpose: changing "
             "weather, the sky, sharks, lag compensation and live patches. They are off unless "
             "you ticked them; untick them on their tabs if you want them off.")


class ManualModeDialog(QDialog):
    """Asked once per server when WolfRAT connects from another PC."""

    def __init__(self, server: str, parent=None, by_hand: bool = False,
                 reason: Optional[str] = None):
        super().__init__(parent)
        self.choice: Optional[str] = None
        # ``reason``: why it asks, when it is not 'another PC' (a second
        # WolfRAT on the server's own PC, review 2026-12-15 pattern 5).
        self.setWindowTitle("WolfRAT - automatic features" if by_hand
                            else "WolfRAT - another WolfRAT on this server" if reason
                            else "WolfRAT - connecting from another PC")
        self.setModal(True)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        head = QLabel(f"Automatic features on {server}" if by_hand
                      else reason if reason
                      else f"This WolfRAT is not on the same PC as the server ({server}).")
        head.setWordWrap(True)
        head.setStyleSheet("font-size: 11pt; font-weight: bold; color: #e8c840;")
        layout.addWidget(head)

        ask = QLabel("Is another WolfRAT already running this server, for example one on "
                     "the server PC itself?")
        ask.setWordWrap(True)
        ask.setStyleSheet("font-size: 10pt;")
        layout.addWidget(ask)

        self.manual_btn = QPushButton("Yes - put this WolfRAT in Manual mode")
        self.manual_btn.setMinimumHeight(38)
        self.manual_btn.setStyleSheet("font-size: 10pt; font-weight: bold;")
        self.manual_btn.clicked.connect(lambda: self._pick(manual_mode.MANUAL))
        layout.addWidget(self.manual_btn)
        manual_note = QLabel(
            "This WolfRAT then acts only when you click, so it never doubles up with the "
            "other one.<br><br><b>Still works:</b> " + STAYS_ON
            + "<br><br><b>Switched off:</b> " + GOES_QUIET
            + "<br><br>" + MEMORY_ON)
        manual_note.setTextFormat(Qt.TextFormat.RichText)
        manual_note.setWordWrap(True)
        manual_note.setStyleSheet("font-size: 9pt; color: #a89830; padding: 0 4px 6px 4px;")
        layout.addWidget(manual_note)

        self.full_btn = QPushButton("No - this is the only WolfRAT on this server")
        self.full_btn.setMinimumHeight(38)
        self.full_btn.setStyleSheet("font-size: 10pt; font-weight: bold;")
        self.full_btn.clicked.connect(lambda: self._pick(manual_mode.FULL))
        layout.addWidget(self.full_btn)
        full_note = QLabel("Everything works as normal: this WolfRAT runs the messages, votes, "
                           "chat commands and the rest.")
        full_note.setWordWrap(True)
        full_note.setStyleSheet("font-size: 9pt; color: #a89830; padding: 0 4px 6px 4px;")
        layout.addWidget(full_note)

        foot = QLabel("WolfRAT remembers your answer for this server. You can change it any "
                      "time on the Server tab."
                      + ("" if by_hand else " Until you answer, the automatic features stay paused."))
        foot.setWordWrap(True)
        foot.setStyleSheet("font-size: 9pt; color: #6a6a20;")
        layout.addWidget(foot)
        # No default button: Enter must not pick one by accident.
        for button in (self.manual_btn, self.full_btn):
            button.setAutoDefault(False)
            button.setDefault(False)

    def _pick(self, mode: str) -> None:
        self.choice = mode
        self.accept()


class ManualModePanel(QWidget):
    """Server tab, one row in Server Status: the mode and a button to change it.

    One row only: the Server tab has no height to spare at 960x650.  The
    button opens the same question, which explains both choices.
    """

    def __init__(self, on_switch: Callable[[str], None], button_cls=QPushButton, parent=None):
        super().__init__(parent)
        self._on_switch = on_switch
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.state_lbl = QLabel("")
        row.addWidget(self.state_lbl, 1)
        self.switch_btn = QPushButton("Change...")
        self.switch_btn.setStyleSheet("font-size: 9pt; padding: 1px 10px;")
        self.switch_btn.clicked.connect(lambda: self._on_switch(ASK))
        row.addWidget(self.switch_btn)
        self.setToolTip("Manual mode is for a second WolfRAT on a server that another WolfRAT "
                        "already runs.\n\nManual mode switches off: " + GOES_QUIET
                        + "\n\nStill works: " + STAYS_ON + "\n\n" + MEMORY_ON)
        self.refresh()

    def refresh(self) -> None:
        state = manual_mode.state
        mode = state.mode
        self.switch_btn.setEnabled(bool(state.key))
        if not state.key:
            self.state_lbl.setText("-")
            self.state_lbl.setStyleSheet("")
        elif mode == manual_mode.MANUAL:
            self.state_lbl.setText("MANUAL MODE - only what you click")
            self.state_lbl.setStyleSheet("font-weight: bold; color: #ff9040;")
        elif mode == manual_mode.UNDECIDED:
            self.state_lbl.setText("PAUSED - waiting for your answer")
            self.state_lbl.setStyleSheet("font-weight: bold; color: #ff9040;")
        else:
            self.state_lbl.setText("Full - everything on")
            self.state_lbl.setStyleSheet("color: #50ff50;")
