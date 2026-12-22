"""
WolfRAT - Modern Joint Operations Server Admin Tool
Replaces the original WolfRAT v0.95 (2005, MFC70)
"""

import sys
import os
import json
import re
import html as _html
import time
import random
import contextlib
import dataclasses
import threading
import gc
import math as _math
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QTabWidget, QVBoxLayout, QHBoxLayout,
    QGridLayout, QLabel, QLineEdit, QPushButton, QTextEdit, QTableWidget,
    QTableWidgetItem, QHeaderView, QComboBox, QSpinBox, QCheckBox, QGroupBox, QRadioButton, QButtonGroup,
    QScrollArea, QMessageBox, QFrame, QListWidget, QListWidgetItem,
    QAbstractItemView, QMenu, QSlider, QPlainTextEdit, QTableView, QSizePolicy,
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject, QAbstractTableModel, QThread, QEvent
from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QIcon, QTextCursor
from PyQt6.QtGui import QBrush, QFont, QLinearGradient, QPainter, QPainterPath, QPen

from wolfrat import vote_rules
from wolfrat import safe_store
from wolfrat import map_match
from wolfrat import first_blood_memory
from wolfrat import login_help
from wolfrat import first_blood_state
from wolfrat import memory_feed
from wolfrat import kill_feed_memory
from wolfrat import vote_end_guard
from wolfrat import weather
from wolfrat import start_game
from wolfrat import coop_guard
from wolfrat import score_lead
from wolfrat import private_welcome
from wolfrat import announce_lines
from wolfrat import chat_markup
from wolfrat import chat_out
from wolfrat import wire_text
from wolfrat.chat_preview import ChatPreview
from wolfrat.colour_codes import show_colour_codes
from wolfrat import whisper
from wolfrat import join_country
from wolfrat import map_weapons
from wolfrat import lag_comp
from wolfrat import rank_tone
from wolfrat import map_names   # review-1215: the one 31-character map name check
from wolfrat import vote_pause  # review-1215: players' !vote / !skip 15-minute pause
from wolfrat import game_ban    # the game's own ban with a WolfRAT ban, when safe (Dale 2026-12-16)
from wolfrat import mycmd
from wolfrat import mmr_reply
from wolfrat import single_instance
from wolfrat import server_process
from wolfrat import window_size
from wolfrat import crash_report
from wolfrat import page_guard
from wolfrat import update_swap
from wolfrat.weather_tab import WeatherTab, scroll_column
from wolfrat import mod_grant
from wolfrat.mod_entrance_panel import ModEntrancePanel
from wolfrat.mod_grant_panel import ModGrantPanel
from wolfrat.mod_ranks import ModRoster
from wolfrat.mod_ranks_panel import ModRanksPanel
from wolfrat.private_welcome_panel import PrivateWelcomePanel
from wolfrat.protocol import (
    CHAT_MAX_LEN,
    ServerManager,
    one_chat_line,
    player_entry_from_legacy,
    wire_log,
)
from wolfrat.admin_commands import (
    WeaponMode, EXTENDED_CHAT_LEN, STOCK_CHAT_LEN,
    chat_limit, extended_chat, set_extended_chat, on_chat_limit_changed,
)

# The server side of the Chat tab's "long chat" tick box.
MYCOMP_COOLDOWN = 30  # seconds between one player's !mycomp lines
# review-1215 08 3.4: !list and !ping could flood public chat.
PLAYER_REPLY_COOLDOWN = 10   # seconds between one player's !ping answers
LIST_COOLDOWN = 60           # seconds between one player's !list answers
LIST_PUBLIC_GAP = 20         # seconds between public !list answers, any player
# Sender name of commands typed on the phone page (ModsTab.run_web_command).
# Reserved: chat from a player with this name is ignored.
WEB_ADMIN = 'web_admin'
# Who said a chat line, and keeping the owner's pick on refreshing tables
# (review 2026-12-15, patterns 11 and 12).
from wolfrat import chat_speaker
from wolfrat import table_selection
# ModsTab._check_mod_command called with a bare line: find the speaker itself.
_FIND_SPEAKER = object()
LONG_CHAT_URL = ("https://github.com/BadgerLove/jo-server-patches/blob/main/"
                 "docs/patches/15-long-chat-server.md")
from wolfrat.sounds import generate_all_sounds
from wolfrat.web_server import WolfWebServer, generate_token
from wolfrat.web_bridge import PhoneBridge
from wolfrat.runtime import DesktopRuntime, parse_launch_args
from wolfrat.qt_dispatcher import CompletionPolicy, QtAdminDispatcher
from wolfrat.bans_tab import BansTab
from wolfrat.now_playing_tab import NowPlayingTab
from wolfrat import web_state
from wolfrat.auto_balance_panel import AutoBalancePanel
from wolfrat.keep_stats_panel import KeepStatsPanel
from wolfrat.scoreboard_time_panel import ScoreboardTimePanel
from wolfrat.career_panel import CareerPanel
from wolfrat.mmr_panel import MatchRecordsPanel
from wolfrat.global_panel import GlobalStatsPanel
from wolfrat.server_link_panel import ServerLinkPanel
from wolfrat.server_patches_panel import ServerPatchesPanel
from wolfrat.server_patcher_panel import ServerPatcherPanel
from wolfrat.live_patches_panel import LivePatchesPanel
from wolfrat.lag_comp_panel import LagCompPanel
from wolfrat.client_patcher_panel import ClientPatcherPanel
from wolfrat import manual_mode
from wolfrat.manual_mode_panel import ManualModeDialog, ManualModePanel
from wolfrat.map_order_dialog import MapOrderDialog, OrderEntry
from wolfrat import map_list_import
from wolfrat import map_rescan
from PyQt6.QtMultimedia import QSoundEffect
from PyQt6.QtCore import QUrl

from wolfrat import __version__ as VERSION   # typed once, in wolfrat/__init__.py

# The label of a test build, shown after the version ('WolfRAT X.Y.Z <label>');
# "" for a release. The only place it is typed: every title, label and log line
# that shows the version is built from VERSION and this.
BUILD_LABEL = "kills twice TEST"


def version_text(label_separator=" "):
    """The version with the test-build label after it, or the version alone in a release."""
    return f"{VERSION}{label_separator}{BUILD_LABEL}" if BUILD_LABEL else VERSION


def window_title(server_name=""):
    """The main window's title, with the connected server's name when there is one."""
    if server_name:
        return f"WolfRAT {version_text()} \u2014 {server_name}"
    return f"WolfRAT {version_text()} - Joint Operations Server Admin"


# =============================================================================
# Sound Manager
# =============================================================================
class SoundManager:
    """Manages Hitchhiker's Guide style door sounds."""

    def __init__(self):
        self._initialized = False
        self._enabled = True
        self._muted = False
        self._effects = {}

    def initialize(self):
        """Create multimedia objects only after a QApplication exists."""

        if self._initialized or not self._enabled:
            return
        self._initialized = True
        try:
            sound_files = generate_all_sounds()
            for name, path in sound_files.items():
                effect = QSoundEffect()
                effect.setSource(QUrl.fromLocalFile(path))
                effect.setVolume(0.4)
                self._effects[name] = effect
        except Exception as e:
            print(f"Sound init failed: {e}")

    def play(self, name):
        if not self._enabled:
            return
        self.initialize()
        if not self._muted and name in self._effects:
            try:
                self._effects[name].play()
            except Exception:
                pass

    def set_muted(self, muted):
        self._muted = muted

    def set_enabled(self, enabled):
        self._enabled = bool(enabled)

    @property
    def muted(self):
        return self._muted


# Global instance
sounds = SoundManager()


# =============================================================================
# OLED Black + Yellow theme
# =============================================================================
DARK_STYLE = """
QMainWindow {
    background-color: #000000;
}
QWidget {
    background-color: #000000;
    color: #e8c840;
    font-family: 'Segoe UI', Arial;
    font-size: 10pt;
}
QTabWidget::pane {
    border: 1px solid #2a2a00;
    background-color: #000000;
    border-radius: 4px;
}
QTabBar::tab {
    background-color: #1a1a00;
    color: #8a7a20;
    padding: 8px 20px;
    margin-right: 2px;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
}
QTabBar::tab:selected {
    background-color: #2a2a00;
    color: #e8c840;
}
QTabBar::tab:hover {
    background-color: #333300;
}
QPushButton {
    background-color: #1a1a00;
    color: #e8c840;
    border-top: 2px solid #4a4a10;
    border-left: 2px solid #4a4a10;
    border-bottom: 2px solid #0a0a00;
    border-right: 2px solid #0a0a00;
    padding: 7px 16px 5px 16px;
    border-radius: 3px;
    min-height: 24px;
}
QPushButton:hover {
    background-color: #2a2a00;
    border-top: 2px solid #6a6a20;
    border-left: 2px solid #6a6a20;
    border-bottom: 2px solid #0a0a00;
    border-right: 2px solid #0a0a00;
}
QPushButton:pressed {
    background-color: #0f0f00;
    border-top: 2px solid #0a0a00;
    border-left: 2px solid #0a0a00;
    border-bottom: 2px solid #4a4a10;
    border-right: 2px solid #4a4a10;
    padding: 5px 16px 7px 16px;
}
QPushButton:disabled {
    background-color: #0a0a00;
    color: #2a2a00;
    border-top: 2px solid #151500;
    border-left: 2px solid #151500;
    border-bottom: 2px solid #050500;
    border-right: 2px solid #050500;
}
QPushButton#connectBtn {
    background-color: #2a2a00;
    color: #e8c840;
    border-top: 2px solid #e8c840;
    border-left: 2px solid #e8c840;
    border-bottom: 2px solid #1a1a00;
    border-right: 2px solid #1a1a00;
    font-weight: bold;
    padding: 7px 16px 5px 16px;
}
QPushButton#connectBtn:hover {
    background-color: #3a3a00;
    border-top: 2px solid #ffd700;
    border-left: 2px solid #ffd700;
    border-bottom: 2px solid #1a1a00;
    border-right: 2px solid #1a1a00;
}
QPushButton#connectBtn:pressed {
    background-color: #0f0f00;
    border-top: 2px solid #1a1a00;
    border-left: 2px solid #1a1a00;
    border-bottom: 2px solid #e8c840;
    border-right: 2px solid #e8c840;
    padding: 5px 16px 7px 16px;
}
QPushButton#connectBtn:disabled {
    background-color: #0d0d00;
    color: #5e5420;
    border-top: 2px solid #2a2a10;
    border-left: 2px solid #2a2a10;
    border-bottom: 2px solid #050500;
    border-right: 2px solid #050500;
}
QPushButton#disconnectBtn {
    background-color: #1a0000;
    color: #ff6040;
    border-top: 2px solid #ff6040;
    border-left: 2px solid #ff6040;
    border-bottom: 2px solid #0a0000;
    border-right: 2px solid #0a0000;
    font-weight: bold;
    padding: 7px 16px 5px 16px;
}
QPushButton#disconnectBtn:hover {
    background-color: #2a0000;
    border-top: 2px solid #ff8060;
    border-left: 2px solid #ff8060;
    border-bottom: 2px solid #0a0000;
    border-right: 2px solid #0a0000;
}
QPushButton#disconnectBtn:pressed {
    background-color: #0a0000;
    border-top: 2px solid #0a0000;
    border-left: 2px solid #0a0000;
    border-bottom: 2px solid #ff6040;
    border-right: 2px solid #ff6040;
    padding: 5px 16px 7px 16px;
}
QPushButton#disconnectBtn:disabled {
    background-color: #0d0404;
    color: #5e2a1e;
    border-top: 2px solid #2a1410;
    border-left: 2px solid #2a1410;
    border-bottom: 2px solid #050000;
    border-right: 2px solid #050000;
}
QPushButton#warnBtn {
    background-color: #1a1a00;
    color: #e8c840;
    border-top: 2px solid #e8c840;
    border-left: 2px solid #e8c840;
    border-bottom: 2px solid #0a0a00;
    border-right: 2px solid #0a0a00;
    padding: 7px 16px 5px 16px;
}
QPushButton#warnBtn:hover {
    background-color: #2a2a00;
    border-top: 2px solid #ffd700;
    border-left: 2px solid #ffd700;
    border-bottom: 2px solid #0a0a00;
    border-right: 2px solid #0a0a00;
}
QPushButton#warnBtn:pressed {
    background-color: #0f0f00;
    border-top: 2px solid #0a0a00;
    border-left: 2px solid #0a0a00;
    border-bottom: 2px solid #e8c840;
    border-right: 2px solid #e8c840;
    padding: 5px 16px 7px 16px;
}
QPushButton#puntBtn {
    background-color: #1a0a00;
    color: #d4841a;
    border: 1px solid #d4841a;
}
QPushButton#banBtn {
    background-color: #1a0000;
    color: #ff6040;
    border: 1px solid #ff6040;
}
QPushButton#killBtn {
    background-color: #0a0a00;
    color: #8a7a20;
    border: 1px solid #8a7a20;
}
QPushButton#swapBtn {
    background-color: #001a1a;
    color: #40c0c0;
    border: 1px solid #40c0c0;
}
QLineEdit, QSpinBox {
    background-color: #0a0a00;
    color: #e8c840;
    border: 1px solid #2a2a00;
    padding: 4px 8px;
    border-radius: 4px;
}
QLineEdit:focus, QSpinBox:focus {
    border: 1px solid #e8c840;
}
QLineEdit::placeholder {
    color: #4a4a10;
}
QTextEdit, QPlainTextEdit {
    background-color: #050500;
    color: #a89830;
    border: 1px solid #1a1a00;
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 9pt;
    border-radius: 4px;
}
QTableWidget {
    background-color: #050500;
    color: #e8c840;
    border: 1px solid #1a1a00;
    gridline-color: #1a1a00;
    selection-background-color: #2a2a00;
    selection-color: #ffd700;
    border-radius: 4px;
}
QTableWidget::item {
    padding: 4px;
}
QTableWidget::item:selected {
    background-color: #2a2a00;
}
QHeaderView::section {
    background-color: #1a1a00;
    color: #e8c840;
    padding: 4px;
    border: 1px solid #2a2a00;
    font-weight: bold;
}
QTableCornerButton {
    background-color: #050500;
    border: 1px solid #1a1a00;
}
QTableCornerButton::section {
    background-color: #050500;
    border: 1px solid #1a1a00;
}
QGroupBox {
    border: 1px solid #2a2a00;
    border-radius: 4px;
    margin-top: 8px;
    padding-top: 16px;
    font-weight: bold;
    color: #e8c840;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #e8c840;
}
QComboBox {
    background-color: #0a0a00;
    color: #e8c840;
    border: 1px solid #2a2a00;
    padding: 4px 8px;
    border-radius: 4px;
}
QComboBox::drop-down {
    border: none;
}
QComboBox QAbstractItemView {
    background-color: #0a0a00;
    color: #e8c840;
    selection-background-color: #2a2a00;
    selection-color: #ffd700;
}
QCheckBox {
    color: #e8c840;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
}
QCheckBox::indicator:unchecked {
    background-color: #0a0a00;
    border: 1px solid #3a3a00;
    border-radius: 3px;
}
QCheckBox::indicator:checked {
    background-color: #e8c840;
    border: 1px solid #e8c840;
    border-radius: 3px;
}
QListWidget {
    background-color: #050500;
    color: #e8c840;
    border: 1px solid #1a1a00;
    border-radius: 4px;
}
QListWidget::item:selected {
    background-color: #2a2a00;
}
QStatusBar {
    background-color: #050500;
    color: #8a7a20;
    border-top: 1px solid #1a1a00;
}
QSplitter::handle {
    background-color: #2a2a00;
}
QToolTip {
    background-color: #1a1a00;
    color: #e8c840;
    border: 1px solid #3a3a00;
    padding: 4px;
}
QScrollBar:vertical {
    background-color: #000000;
    width: 10px;
    border: none;
}
QScrollBar::handle:vertical {
    background-color: #2a2a00;
    border-radius: 5px;
    min-height: 20px;
}
QScrollBar::handle:vertical:hover {
    background-color: #3a3a00;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar:horizontal {
    background-color: #000000;
    height: 10px;
    border: none;
}
QScrollBar::handle:horizontal {
    background-color: #2a2a00;
    border-radius: 5px;
    min-width: 20px;
}
QScrollBar::handle:horizontal:hover {
    background-color: #3a3a00;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QScrollBar::add-page, QScrollBar::sub-page {
    background: none;
}
"""


class SatisfyingButton(QPushButton):
    """A button that clicks the moment it is pressed.

    The click sound and the pressed look come on the press; the action
    runs on the release, with no added wait, and sliding off the button
    before letting go cancels it (Dale 2026-12-17: the old 120 ms hold
    played the sound and ran the action late, and fired even after the
    mouse had left the button)."""

    def __init__(self, text="", parent=None, hold_ms=0):
        super().__init__(text, parent)
        self._hold_ms = hold_ms      # kept for old callers; no hold any more

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            sounds.play("click")
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Select)
                and not event.isAutoRepeat()):
            sounds.play("click")
        super().keyPressEvent(event)


class ConnectButton(SatisfyingButton):
    """The login button (Dale 2026-12-17): an empty rectangle whose border
    and wording say where the link is.

    idle          CONNECT       dim outline; a click connects
    connecting    CONNECTING    amber lines run out from the middle of the
                                top and bottom edges, round to the sides
    connected     CONNECTED     the border closes and stays solid green
    retrying      RETRYING      amber, a bright spot runs back and forth
                                (a dropped link WolfRAT is going back to,
                                as on every map load); a click cancels
    disconnected  DISCONNECTED  red: WolfRAT is not trying; a click connects

    A connect has no real progress to show (asked / answered), so the
    moving parts are animations that run until the answer lands; none of
    them holds the connect itself back.  The button only shows a state: the
    Server tab decides what a click does."""

    IDLE = "idle"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RETRYING = "retrying"
    DISCONNECTED = "disconnected"

    LABELS = {IDLE: "CONNECT", CONNECTING: "CONNECTING", CONNECTED: "CONNECTED",
              RETRYING: "RETRYING", DISCONNECTED: "DISCONNECTED"}
    # What the wording changes to under the mouse: what a click would do.
    HOVER_LABELS = {CONNECTING: "CANCEL", RETRYING: "CANCEL", DISCONNECTED: "CONNECT"}

    GOLD = "#e8c840"
    DIM_GOLD = "#5a5010"
    AMBER = "#ffb020"
    DIM_AMBER = "#5a3c08"
    GREEN = "#39ff14"
    RED = "#ff6040"
    FLASH = "#fff0a0"
    INSIDE = "#080800"

    FRAME_MS = 16        # only while something moves
    FLASH_S = 0.22       # the whole button lights on a press
    TRACE_S = 0.9        # one out-and-clear lap of the connecting lines
    LOCK_S = 0.28        # the border closing in green once connected
    GLOW_S = 0.5         # the green wash fading after it closes
    SCAN_S = 1.6         # the retry spot: there and back

    def __init__(self, parent=None, clock=time.monotonic):
        super().__init__(self.LABELS[self.IDLE], parent)
        self._clock = clock
        self._state = self.IDLE
        self._since = clock()
        self._flash = None          # (start, colour)
        self._lock = None           # (start, how far the lines had got)
        self._paint_error = None    # the last drawing fault, if there ever was one
        self._hover = False
        self._anim = QTimer(self)
        self._anim.setInterval(self.FRAME_MS)
        self._anim.timeout.connect(self._tick)
        self.setMinimumWidth(190)
        self.setMinimumHeight(36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # ---- state ---------------------------------------------------------
    @property
    def state(self) -> str:
        return self._state

    def set_state(self, state: str) -> None:
        if state not in self.LABELS:
            raise ValueError(f"unknown connect button state: {state}")
        if state == self._state:
            return
        now = self._clock()
        if state == self.CONNECTED:
            # The border closes from wherever the lines had got to.
            head = self._trace(now)[0] if self._state == self.CONNECTING else 0.0
            self._lock = (now, head)
        else:
            self._lock = None
        if state == self.DISCONNECTED:
            self._flash = (now, self.RED)
        self._state = state
        self._since = now
        self.setText(self.LABELS[state])
        self.setCursor(Qt.CursorShape.ArrowCursor if state == self.CONNECTED
                       else Qt.CursorShape.PointingHandCursor)
        self._kick()

    def shown_label(self) -> str:
        """The wording on the button now (under the mouse: what a click does)."""
        if self._hover:
            return self.HOVER_LABELS.get(self._state, self.LABELS[self._state])
        return self.LABELS[self._state]

    # ---- the moving parts ------------------------------------------------
    def _trace(self, now):
        """(head, tail) of the connecting lines, 0 = middle, 1 = met at the sides."""
        lap = ((now - self._since) % self.TRACE_S) / self.TRACE_S
        return min(1.0, lap * 2.0), max(0.0, lap * 2.0 - 1.0)

    def border_closed(self, now=None) -> float:
        """How much of the green border is drawn (1 = all of it)."""
        if self._state != self.CONNECTED or self._lock is None:
            return 0.0
        now = self._clock() if now is None else now
        start, head = self._lock
        return head + (1.0 - head) * min(1.0, max(0.0, (now - start) / self.LOCK_S))

    def _flash_alpha(self, now) -> int:
        if self._flash is None:
            return 0
        age = now - self._flash[0]
        return int(200 * (1.0 - age / self.FLASH_S)) if 0 <= age < self.FLASH_S else 0

    def is_moving(self, now=None) -> bool:
        now = self._clock() if now is None else now
        if self._state in (self.CONNECTING, self.RETRYING):
            return True
        if self._flash_alpha(now) > 0:
            return True
        return (self._state == self.CONNECTED and self._lock is not None
                and now - self._lock[0] < self.LOCK_S + self.GLOW_S)

    def _kick(self) -> None:
        if not self._anim.isActive():
            self._anim.start()
        self.update()

    def _tick(self) -> None:
        if not self.is_moving():
            self._anim.stop()
        if self.isVisible():
            self.update()

    # ---- mouse -----------------------------------------------------------
    def mousePressEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and self._state != self.CONNECTED):
            self._flash = (self._clock(), self.FLASH)
            self._kick()
        super().mousePressEvent(event)

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    # ---- drawing -----------------------------------------------------------
    @staticmethod
    def _arm(rect, d0, d1, side, from_top):
        """Points of one line from the middle of the top (or bottom) edge
        out to a corner and on to the middle of that side; d0..d1 = 0..1."""
        half_w, half_h = rect.width() / 2.0, rect.height() / 2.0
        length = half_w + half_h
        edge_y = rect.top() if from_top else rect.bottom()
        down = 1.0 if from_top else -1.0
        centre = rect.center().x()

        def at(part):
            run = part * length
            if run <= half_w:
                return QPointF(centre + side * run, edge_y)
            return QPointF(centre + side * half_w, edge_y + down * (run - half_w))

        points = [at(d0)]
        corner = half_w / length
        if d0 < corner < d1:
            points.append(at(corner))
        points.append(at(d1))
        return points

    def _draw_arms(self, painter, rect, d0, d1, colour, width=2.6):
        # Nothing under a pixel long is drawn.
        length = rect.width() / 2.0 + rect.height() / 2.0
        if (d1 - d0) * length < 1.0:
            return
        path = QPainterPath()
        for side in (1.0, -1.0):
            for from_top in (True, False):
                points = self._arm(rect, d0, d1, side, from_top)
                path.moveTo(points[0])
                for point in points[1:]:
                    if abs(point.x() - path.currentPosition().x()) \
                            + abs(point.y() - path.currentPosition().y()) >= 0.5:
                        path.lineTo(point)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for glow, alpha in ((width + 4.0, 50), (width, 255)):
            tint = QColor(colour)
            tint.setAlpha(alpha)
            pen = QPen(tint, glow)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.drawPath(path)

    def _draw_spot(self, painter, rect, where, y):
        half = rect.width() * 0.16
        centre = rect.left() + where * rect.width()
        fade = QLinearGradient(centre - half, 0.0, centre + half, 0.0)
        clear = QColor(self.AMBER)
        clear.setAlpha(0)
        fade.setColorAt(0.0, clear)
        fade.setColorAt(0.5, QColor("#fff2c0"))
        fade.setColorAt(1.0, clear)
        pen = QPen(QBrush(fade), 3.0)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(max(rect.left(), centre - half), y),
                         QPointF(min(rect.right(), centre + half), y))

    def paintEvent(self, event):
        # Python's garbage collector must not run in the middle of a paint:
        # this handler makes many small objects, so a collection would often
        # start right here, and when it then frees old Qt windows while Qt
        # is drawing, the program dies (stack overflow / access violation;
        # 10 of 10 test runs without this, 0 of 10 with it, 2026-12-17).
        # The collection simply happens a moment later instead.
        was_on = gc.isenabled()
        gc.disable()
        try:
            self._paint()
        except Exception as error:
            # A drawing fault must never take WolfRAT down with it (an
            # error that escapes a paint ends the whole program): the
            # button stays blank for that frame and the fault is kept.
            if self._paint_error is None:
                wire_log(f"Login button could not draw itself: {error!r}")
            self._paint_error = repr(error)
        finally:
            if was_on:
                gc.enable()

    def _paint(self):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._draw(painter, self._clock())
        finally:
            painter.end()

    def _draw(self, painter, now):
        rect = QRectF(self.rect()).adjusted(3.0, 3.0, -3.0, -3.0)
        if rect.width() < 24.0 or rect.height() < 12.0:
            return                      # squeezed to nothing: no room to draw
        state = self._state
        can_click = state != self.CONNECTED
        lit = can_click and (self._hover or self.hasFocus())

        painter.fillRect(rect, QColor(self.INSIDE))       # the inside stays empty

        if state == self.CONNECTED:
            closed = self.border_closed(now)
            age = now - self._lock[0] - self.LOCK_S if self._lock else self.GLOW_S
            wash = QColor(self.GREEN)
            if closed < 1.0:
                wash.setAlpha(0)
            else:
                wash.setAlpha(int(28 + 90 * max(0.0, 1.0 - age / self.GLOW_S)))
            painter.fillRect(rect, wash)
            self._outline(painter, rect, "#0f3a08", 1.2)
            self._draw_arms(painter, rect, 0.0, closed, self.GREEN)
            text_colour = self.GREEN
        elif state == self.CONNECTING:
            self._outline(painter, rect, self.DIM_AMBER, 1.2)
            head, tail = self._trace(now)
            self._draw_arms(painter, rect, tail, head, self.AMBER)
            text_colour = self.AMBER
        elif state == self.RETRYING:
            self._outline(painter, rect, self.DIM_AMBER, 1.2)
            where = 0.5 - 0.5 * _math.cos(2.0 * _math.pi * (now - self._since) / self.SCAN_S)
            self._draw_spot(painter, rect, where, rect.top())
            self._draw_spot(painter, rect, 1.0 - where, rect.bottom())
            text_colour = self.AMBER
        elif state == self.DISCONNECTED:
            self._outline(painter, rect, self.GOLD if lit else self.RED, 2.0)
            text_colour = self.GOLD if lit else self.RED
        else:
            self._outline(painter, rect, self.GOLD if lit else self.DIM_GOLD, 2.0 if lit else 1.6)
            text_colour = self.GOLD

        alpha = self._flash_alpha(now)
        if alpha:
            flash = QColor(self._flash[1])
            flash.setAlpha(alpha)
            painter.fillRect(rect, flash)

        font = QFont(self.font())
        font.setBold(True)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
        painter.setFont(font)
        painter.setPen(QColor(text_colour))
        if self.isDown() and can_click:
            rect = rect.translated(0.0, 1.0)
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), self.shown_label())

    @staticmethod
    def _outline(painter, rect, colour, width):
        painter.setPen(QPen(QColor(colour), width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)


class LogSignals(QObject):
    """Thread-safe signal emitter for protocol callbacks."""
    connected_signal = pyqtSignal()
    disconnected_signal = pyqtSignal()
    reconnecting_signal = pyqtSignal(int)
    log_signal = pyqtSignal(str)
    players_signal = pyqtSignal(list)
    chat_signal = pyqtSignal(list)
    gamestate_signal = pyqtSignal(dict)
    missions_signal = pyqtSignal(list)
    settings_signal = pyqtSignal(dict)
    available_maps_signal = pyqtSignal(str)
    weapons_signal = pyqtSignal(list)
    connect_signal = pyqtSignal(bool, str)
    manual_mode_signal = pyqtSignal()


def _admin_dispatcher(owner):
    """Return the one owner-bound admin dispatcher for a Qt surface."""
    bridge = getattr(owner, "_admin_futures", None)
    if bridge is None:
        server = getattr(owner, "server", None)
        error_sink = getattr(server, "_log", None) or wire_log
        bridge = QtAdminDispatcher(parent=owner, error_sink=error_sink)
        owner._admin_futures = bridge
    return bridge


_VIRTUAL_ADAPTER_HINTS = (
    "vethernet", "virtual", "vmware", "hyper-v", "wsl", "loopback",
    "docker", "tap-", "tunnel", "bluetooth",
)


def _lan_ips():
    """IPv4 addresses another device could reach this PC on, best first.

    Asks Qt for the machine's interfaces (app.py must not own sockets, see
    tests/test_no_bypass.py). Skips adapters that are down, loopback, 169.254
    link-local, and virtual switches (Hyper-V/WSL/VMware/VirtualBox hand out
    private-looking addresses a phone can never reach).
    """
    from PyQt6.QtNetwork import QAbstractSocket, QNetworkInterface
    flags = QNetworkInterface.InterfaceFlag
    found = []
    for iface in QNetworkInterface.allInterfaces():
        state = iface.flags()
        if not (state & flags.IsUp and state & flags.IsRunning):
            continue
        if state & flags.IsLoopBack:
            continue
        label = f"{iface.humanReadableName()} {iface.name()}".lower()
        if any(hint in label for hint in _VIRTUAL_ADAPTER_HINTS):
            continue
        for entry in iface.addressEntries():
            addr = entry.ip()
            if addr.protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
                continue
            if addr.isLoopback() or addr.isLinkLocal():
                continue
            found.append(addr.toString())
    return found


def _web_admin_urls(port, lan_ips):
    """Text for the Web Admin URL label: this PC first, then the LAN address."""
    lines = [f"This PC: http://localhost:{port}"]
    if lan_ips:
        for ip in lan_ips[:3]:
            lines.append(f"Phone / other devices: http://{ip}:{port}")
    else:
        lines.append("Phone: no network address found - check this PC is on Wi-Fi/LAN")
    return "\n".join(lines)


# The update batch lives in update_swap.py (review 2026-12-15): paths go to cmd
# as environment variables, the old exe is kept as .old, a failure says so.

# main()'s crash reporter and window, for the page guard and the error notice.
_ACTIVE_REPORTER = None
_ACTIVE_WINDOW = None


def coop_swaps_blocked(server) -> bool:
    """True on a co-op map while co-op protection is on (coop_guard)."""
    blocked = getattr(server, 'swaps_blocked', None)
    return bool(blocked and blocked())


def submit_admin(
    owner,
    operation,
    on_success=None,
    context="Admin operation",
    on_failure=None,
    *,
    policy=CompletionPolicy.VERIFIED,
    automatic=False,
    exempt=False,
):
    """Use one queued completion bridge for every mutating desktop caller.

    ``automatic``: WolfRAT acting by itself (a kick, a move, a map change).
    In Manual mode such an action is held here, logged once, and
    ``on_failure`` hears "held" (review 2026-12-15 pattern 6: a backstop
    behind each feature's own check).  Clicks, the phone and anything inside
    ``manual_mode.by_hand()`` are never held; ``exempt``: the memory features
    on the vault's Manual Mode 'Not covered' list (Dale 2026-12-15)."""

    if automatic and manual_mode.held(context, exempt=exempt):
        if on_failure is not None:
            try:
                on_failure("held: Manual mode")
            except Exception as error:      # the hold must never break the caller
                wire_log(f"[MANUAL MODE] {context}: on_failure raised {error}")
        return None
    bridge = _admin_dispatcher(owner)
    return bridge.submit(
        operation,
        context=context,
        policy=policy,
        on_success=on_success,
        on_failure=on_failure,
    )


def _text_warning_label():
    """A hidden orange line under a chat-text box (see _show_text_warning)."""
    label = QLabel("")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setStyleSheet("color: #ff9040; font-size: 8pt;")
    label.setVisible(False)
    return label


def _show_text_warning(label, text):
    """Say under the box, as the owner types and before it is saved, which
    characters the game has no letter for and what is sent instead
    (wire_text.problem; review 2026-12-15 pattern 10)."""
    problem = wire_text.problem(text) if str(text or "").strip() else ""
    label.setText(problem)
    label.setVisible(bool(problem))


# What a failed line means (review 2026-12-15 round 2, verify/chat V1).
UNSENT = "unsent"          # provably never left WolfRAT: safe to send again
MAYBE_SENT = "maybe"       # in flight when the answer was late or the link dropped:
                           # it may well be on players' screens - never sent again
REFUSED = "refused"        # the server or the check before it said no
HELD = "held"              # Manual mode

# Errors raised BEFORE a line is handed to the server: admin_session's
# RequestNotSentError ("not sent: ...", "session is closed"; core-link), and
# protocol's "not connected to a retail admin session" (_require_session).
_NEVER_SENT = ("not sent", "not connected", "session is closed")
# A line in flight when the link failed (admin_session: TimeoutError "timed
# out: ...", ConnectionError "retail server closed ...", transport errors).
_IN_FLIGHT = ("timed out", "timeout", "closed", "connection", "disconnect",
              "outstanding", "reset", "broken pipe", "aborted", "transport")


class SendFailure(str):
    """A failed line's reason (what the owner reads) with its verdict."""

    def __new__(cls, text, outcome):
        obj = super().__new__(cls, text)
        obj.outcome = outcome
        return obj


def send_outcome(reason, context="") -> str:
    """UNSENT / MAYBE_SENT / REFUSED / HELD for a failed line.

    Only the error itself is read: the dispatcher reports "<context> failed:
    <error>" and a welcome's context holds the player's name ('SessionKiller'
    made a refusal look like a lost link).  Words are matched only at the
    start of the error for 'never sent'."""
    known = getattr(reason, "outcome", None)
    if known:
        return known
    text = str(reason or "")
    if context:
        if text.startswith(f"{context} rejected: "):
            return REFUSED
        prefix = f"{context} failed: "
        if text.startswith(prefix):
            text = text[len(prefix):]
    low = text.strip().lower()
    if low.startswith("held"):
        return HELD
    if low.startswith(_NEVER_SENT):
        return UNSENT
    if any(word in low for word in _IN_FLIGHT):
        return MAYBE_SENT
    return REFUSED


def connection_trouble(reason) -> bool:
    """True only when the line provably never left (send it again).  A late
    answer or a drop mid-answer is NOT trouble here: the line may have been
    shown, and sending it again showed it twice (verify/chat V1)."""
    return send_outcome(reason) == UNSENT


def say_public(
    owner,
    text,
    *,
    tone=chat_out.INFO,
    context="WolfRAT chat line",
    about=None,
    by_hand=False,
    exempt=False,
    on_sent=None,
    on_failed=None,
    policy=CompletionPolicy.VERIFIED,
    server=None,
):
    """Every WolfRAT line to all players goes out here (review 2026-12-15).

    * Colour (pattern 3): a line with no colour code of its own gets its
      ``tone``'s colour; ``tone=chat_out.KEEP`` sends it exactly as written
      (owner-typed text, lines Dale approved as they are).
    * The way out: the chat helper when it is loaded and the line fits one
      helper line (colour + 118 on any server), else admin CHAT SEND (colour
      on a long-chat server, plain words within 59 on a stock one; the
      splitter keeps 59 / 118 characters and 23 words a line).
    * Manual mode (pattern 6): an automatic line is held while quiet, unless
      ``by_hand`` / inside ``manual_mode.by_hand()`` / ``exempt``.
    * Text the game has no byte for is folded (pattern 10), and a refused or
      failed line reaches ``on_failed(reason)`` - never ``on_sent``.

    ``on_sent(line)`` gets the line as sent.  ``about``: the player the line
    is about (the helper sends through him first).  Returns True when the
    line was sent or queued, False when it was held or refused at once.
    """

    def failed(reason, outcome=None):
        if on_failed is not None:
            text = str(reason)
            verdict = outcome or send_outcome(text, context)
            try:
                on_failed(SendFailure(text, verdict))
            except Exception as error:
                wire_log(f"[CHAT] {context}: on_failed raised {error}")

    if manual_mode.held(context, by_hand=by_hand, exempt=exempt):
        failed("held: Manual mode", HELD)
        return False
    keep = tone is chat_out.KEEP
    line = chat_out.coloured(text, tone)
    if not chat_markup.visible(line).strip():
        reason = "nothing to say (the line is empty)"
        wire_log(f"[CHAT] {context}: not sent, {reason}")
        failed(reason, REFUSED)
        return False
    if not keep:
        sent = chat_out.route.to_everyone(line, about)
        if sent is not None:
            wire_log(f"[CHAT] {context} (helper, everyone): {sent}")
            if on_sent is not None:
                on_sent(sent)
            return True
    message = chat_out.for_admin(line, extended_chat(), keep=keep)
    target = server if server is not None else owner.server
    from wolfrat.protocol import split_chat
    try:
        split_chat(message)                 # refused here = refused now, with the reason
    except ValueError as error:
        wire_log(f"[CHAT] {context}: not sent, {error}")
        try:
            target._log(f"{context} not sent: {error}")
        except Exception:
            pass
        failed(error, REFUSED)
        return False
    submit_admin(
        owner,
        lambda message=message: target.send_chat(message),
        (lambda _result: on_sent(message)) if on_sent is not None else None,
        context,
        failed,
        policy=policy,
    )
    return True


def submit_team_workflow(owner, operation, on_success, context, on_failure=None, *, automatic=False):
    """Submit one facade-owned multi-player workflow.  ``automatic``: as
    submit_admin (held in Manual mode unless done by hand)."""

    if automatic and manual_mode.held(context):
        if on_failure is not None:
            try:
                on_failure("held: Manual mode")
            except Exception as error:      # the hold must never break the caller
                wire_log(f"[MANUAL MODE] {context}: on_failure raised {error}")
        return None
    return _admin_dispatcher(owner).submit_workflow(
        operation,
        context=context,
        on_success=on_success,
        on_failure=on_failure,
    )


def speaker_is(player, speaker, players) -> bool:
    """True when ``player`` (a player-list dict) is the one who spoke: his
    exact name, and no other player's name differs from it only in case
    (review-1215 verify N-S7: 'dale' swearing used to get 'Dale' kicked)."""
    name = str(player.get('name', '') if isinstance(player, dict) else '')
    if not speaker or name != speaker:
        return False
    folded = speaker.casefold()
    return sum(1 for p in players or ()
               if isinstance(p, dict) and str(p.get('name', '')).casefold() == folded) == 1


def schedule_once(owner: QObject, delay_ms: int, callback):
    """Run one callback from an owner-bound timer that shutdown can cancel."""

    timer = QTimer(owner)
    timer.setSingleShot(True)
    timer.timeout.connect(callback)
    timer.timeout.connect(timer.deleteLater)
    timer.start(delay_ms)
    return timer


# Refresh / a direct server call with no admin link (review 2026-12-15, 17-core
# pattern 4): a plain line for the owner, never the crash box.
NOT_CONNECTED = "Not connected to a server - connect on the Server tab first."


def tell_not_connected(widget=None, what=""):
    """Say 'Not connected' on the status bar and beside the button. Returns the text."""
    text = f"{what}: {NOT_CONNECTED}" if what else NOT_CONNECTED
    wire_log(f"[NOT CONNECTED] {text}")
    try:
        if isinstance(widget, QWidget):
            show = getattr(widget.window(), "show_feedback", None)
            if callable(show):
                show(text)
            if widget.isVisible():
                from PyQt6.QtWidgets import QToolTip
                QToolTip.showText(widget.mapToGlobal(widget.rect().center()), text, widget)
    except Exception:
        pass
    return text


def when_connected(server, action, widget=None, what=""):
    """``action()`` when the admin link is up; otherwise (or when it drops on
    the way) 'Not connected' instead of an error. None when not run."""
    if not getattr(server, "is_connected", False):
        tell_not_connected(widget, what)
        return None
    try:
        return action()
    except ConnectionError:
        tell_not_connected(widget, what)
        return None


class ServerTab(QWidget):
    """Server connection tab."""

    def __init__(
        self,
        server: ServerManager,
        signals: LogSignals,
        runtime: DesktopRuntime | None = None,
    ):
        super().__init__()
        self.server = server
        self.signals = signals
        self.runtime = runtime or DesktopRuntime.production()
        self._server_creds = {}  # {(host, port, user): password}
        self.reconnect_timer = QTimer(self)
        self.reconnect_timer.timeout.connect(self._auto_reconnect_tick)
        self._manual_disconnect = False
        self._reconnect_attempts = 0
        self._pending_connect = None
        self._connect_thread = None
        self._connect_seq = 0        # one number per connect; a cancelled one is stale
        self._closing = False
        # The server the owner last pressed Connect for (host, port, user,
        # password).  Auto-reconnect goes back to THIS one, never to what is
        # typed in the boxes at that moment (review 2026-12-15, Server 6).
        self._reconnect_target = None
        # Logins that worked this session; a 'no reply to the login' from one
        # of these may be a server stall and gets a few more tries.
        self._logged_in_with = set()
        self._login_rejects = 0
        # Login help (Dale 2026-12-17: 'to a new user it fails silent'): the
        # last failure in plain words (login_help.Diagnosis, made on the
        # connect thread), whether the Connect button started this try, the
        # text last written to the log (written again only when it changes),
        # and which pop-ups were already shown (until the next good connect).
        self._diagnosis = None
        self._by_hand = False
        self._last_help_text = None
        self._popped = set()
        self._help_popup = None
        # MainWindow sets this: told (host, port) before the socket opens,
        # so Manual mode is decided before the first player list arrives.
        self.before_connect = None
        self.signals.connect_signal.connect(
            self._finish_connect, Qt.ConnectionType.QueuedConnection
        )
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        # Four pages (Dale 2026-09-26/27): the connection page as it was,
        # Patches (what the server has), Server patcher and Client patcher.
        self.pages = QTabWidget()
        layout.addWidget(self.pages)
        conn_page = QWidget()
        page_layout = QVBoxLayout(conn_page)
        # Connection + status on the left; 'Game server on this PC' and a
        # smaller Saved Servers on the right
        top = QHBoxLayout()
        left = QVBoxLayout()
        top.addLayout(left, 3)
        right = QVBoxLayout()
        self._link_slot = QVBoxLayout()
        right.addLayout(self._link_slot)
        top.addLayout(right, 2)
        page_layout.addLayout(top)
        self.pages.addTab(conn_page, "Server connection")
        patches_page = QWidget()
        self._patches_slot = QVBoxLayout(patches_page)
        self.pages.addTab(patches_page, "Patches")
        # Live patches (Dale 2026-10-09): into the running server, gone on a restart
        live_page = QWidget()
        self._live_slot = QVBoxLayout(live_page)
        self.pages.addTab(live_page, "⚡ Live patches")
        # Lag compensation (Dale 2026-10-18): into the running server, with live numbers
        lagcomp_page = QWidget()
        self._lagcomp_slot = QVBoxLayout(lagcomp_page)
        self.pages.addTab(lagcomp_page, "🎯 Lag compensation")
        patcher_page = QWidget()
        self._patcher_slot = QVBoxLayout(patcher_page)
        self.pages.addTab(patcher_page, "Server patcher")
        client_page = QWidget()
        self._client_patcher_slot = QVBoxLayout(client_page)
        self.pages.addTab(client_page, "Client patcher")

        # Connection group
        conn_group = QGroupBox("Server Connection")
        conn_layout = QGridLayout()

        conn_layout.addWidget(QLabel("Server Address:"), 0, 0)
        self.host_input = QLineEdit()
        self.host_input.setPlaceholderText("e.g. 192.168.1.100 - Port is set in your game.cfg")
        conn_layout.addWidget(self.host_input, 0, 1)

        conn_layout.addWidget(QLabel("Port:"), 1, 0)
        self.port_input = QSpinBox()
        self.port_input.setRange(1, 65535)
        self.port_input.setValue(4000)
        conn_layout.addWidget(self.port_input, 1, 1)

        conn_layout.addWidget(QLabel("Username:"), 2, 0)
        self.user_input = QLineEdit()
        self.user_input.setPlaceholderText("Admin username")
        conn_layout.addWidget(self.user_input, 2, 1)

        conn_layout.addWidget(QLabel("Password:"), 3, 0)
        self.pass_input = QLineEdit()
        self.pass_input.setPlaceholderText("Password")
        self.pass_input.setEchoMode(QLineEdit.EchoMode.Password)
        conn_layout.addWidget(self.pass_input, 3, 1)
        # Enter in any of the four boxes presses Connect (Dale 2026-12-17).
        for box in (self.host_input, self.port_input.lineEdit(),
                    self.user_input, self.pass_input):
            box.returnPressed.connect(self._enter_connect)

        btn_layout = QHBoxLayout()
        self.connect_btn = ConnectButton()
        self.connect_btn.setObjectName("connectBtn")
        self.connect_btn.clicked.connect(self._connect_clicked)
        btn_layout.addWidget(self.connect_btn)

        self.disconnect_btn = SatisfyingButton("Disconnect")
        self.disconnect_btn.setObjectName("disconnectBtn")
        self.disconnect_btn.clicked.connect(self._do_disconnect)
        self.disconnect_btn.setEnabled(False)
        btn_layout.addWidget(self.disconnect_btn)

        self.refresh_btn = SatisfyingButton("Refresh All")
        self.refresh_btn.clicked.connect(lambda: when_connected(
            self.server, self.server.refresh_all, self.refresh_btn, "Refresh All"))
        self.refresh_btn.setEnabled(False)
        btn_layout.addWidget(self.refresh_btn)

        self.auto_reconnect_cb = QCheckBox("Auto-Reconnect")
        self.auto_reconnect_cb.setChecked(True)
        # Unticking stops the try already waiting (Server 42).
        self.auto_reconnect_cb.toggled.connect(self._auto_reconnect_toggled)
        btn_layout.addWidget(self.auto_reconnect_cb)

        conn_layout.addLayout(btn_layout, 4, 0, 1, 2)
        conn_group.setLayout(conn_layout)
        left.addWidget(conn_group)

        # Server info group
        info_group = QGroupBox("Server Status")
        info_layout = QGridLayout()

        self.status_label = QLabel("Not Connected")
        self.status_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: #ff6040;")
        info_layout.addWidget(QLabel("Status:"), 0, 0)
        info_layout.addWidget(self.status_label, 0, 1)

        self.server_name_label = QLabel("-")
        info_layout.addWidget(QLabel("Server Name:"), 1, 0)
        info_layout.addWidget(self.server_name_label, 1, 1)

        self.game_mode_label = QLabel("-")
        info_layout.addWidget(QLabel("Game Mode:"), 2, 0)
        info_layout.addWidget(self.game_mode_label, 2, 1)

        self.player_count_label = QLabel("-")
        info_layout.addWidget(QLabel("Players:"), 3, 0)
        info_layout.addWidget(self.player_count_label, 3, 1)

        # Where chat / joins / map changes come from (01-server 55, 56): the
        # server's memory, or the 5 s admin poll and why.  Row 4 is 'Automatic:'.
        self.chat_source_label = QLabel("-")
        self.chat_source_label.setWordWrap(True)
        info_layout.addWidget(QLabel("Chat read from:"), 5, 0)
        info_layout.addWidget(self.chat_source_label, 5, 1)

        self._info_layout = info_layout
        info_group.setLayout(info_layout)
        left.addWidget(info_group)

        # Why the last connect failed (or what the admin user may not do), in
        # plain words: on the page, not only in the wire log (Dale 2026-12-17).
        self.help_box = QLabel()
        self.help_box.setWordWrap(True)
        self.help_box.setTextFormat(Qt.TextFormat.PlainText)
        self.help_box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.help_box.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.help_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.help_box.setVisible(False)
        left.addWidget(self.help_box)

        # Saved servers
        saved_group = QGroupBox("Saved Servers")
        saved_layout = QVBoxLayout()
        self.server_list = QListWidget()
        self.server_list.itemDoubleClicked.connect(self._load_server)
        saved_layout.addWidget(self.server_list)

        save_btn_layout = QHBoxLayout()
        save_btn = QPushButton("Save Current")
        save_btn.clicked.connect(self._save_server)
        save_btn_layout.addWidget(save_btn)
        del_btn = QPushButton("Delete Selected")
        del_btn.clicked.connect(self._delete_server)
        save_btn_layout.addWidget(del_btn)
        saved_layout.addLayout(save_btn_layout)

        saved_group.setLayout(saved_layout)
        right.addWidget(saved_group, 1)

        # Load saved servers
        self._load_saved_servers()

    def set_chat_source(self, status: str | None) -> None:
        """The memory chat reader's state, in a line (01-server 55, 56)."""
        status = (status or "").strip()
        if not status or status == "Not started.":
            text = "-"
        elif status.startswith("Reading chat"):
            text = "The server's memory (instant)."
        else:
            text = f"The admin link every 5 s. Not reading memory: {status}"
        if self.chat_source_label.text() != text:
            self.chat_source_label.setText(text)
            self.chat_source_label.setToolTip(status)

    def add_link_panel(self, panel: QWidget) -> None:
        """'Game server on this PC' sits beside Connection and Status."""
        self._link_slot.addWidget(panel)

    def add_manual_mode_panel(self, panel: QWidget) -> None:
        """Full / Manual mode is one more row of Server Status."""
        self._info_layout.addWidget(QLabel("Automatic:"), 4, 0)
        self._info_layout.addWidget(panel, 4, 1)

    def add_patches_panel(self, panel: QWidget) -> None:
        """'Server patches' has the Patches page to itself."""
        self._patches_slot.addWidget(panel)

    def add_live_panel(self, panel: QWidget) -> None:
        """Live patches (into the running server) have their own page."""
        self._live_slot.addWidget(panel)

    def add_lagcomp_panel(self, panel: QWidget) -> None:
        """Lag compensation has its own page."""
        self._lagcomp_slot.addWidget(panel)

    def add_patcher_panel(self, panel: QWidget) -> None:
        """The server patcher has the Server patcher page to itself."""
        self._patcher_slot.addWidget(panel)

    def add_client_patcher_panel(self, panel: QWidget) -> None:
        """Players' exes: the Client patcher page."""
        self._client_patcher_slot.addWidget(panel)

    # The status line: red = not connected, yellow = working on it, green = connected.
    STATUS_RED = "font-size: 14pt; font-weight: bold; color: #ff6040;"
    STATUS_YELLOW = "font-size: 14pt; font-weight: bold; color: #e8c840;"
    STATUS_GREEN = "font-size: 14pt; font-weight: bold; color: #40e040;"

    def _enter_connect(self) -> None:
        """Enter in a login box = the Connect button, when it can be pressed."""
        # Never while it is trying: there a press of the button means Cancel.
        if self._closing or self.connect_btn.state not in (
                ConnectButton.IDLE, ConnectButton.DISCONNECTED):
            return
        sounds.play("click")
        self.connect_btn.animateClick()

    def _connect_clicked(self, *_checked) -> None:
        """The login button: connect when nothing is going on, cancel while
        WolfRAT is trying; once connected it only shows the state (the
        Disconnect button beside it ends a link)."""
        state = self.connect_btn.state
        if state in (ConnectButton.IDLE, ConnectButton.DISCONNECTED):
            self._do_connect(False)
        elif state in (ConnectButton.CONNECTING, ConnectButton.RETRYING):
            self._do_disconnect()

    def _set_link_state(self, state: str) -> None:
        """The login button's state; Disconnect is live only on a real link."""
        self.connect_btn.set_state(state)
        self.disconnect_btn.setEnabled(state == ConnectButton.CONNECTED)

    def _do_connect(self, *_clicked, target=None):
        """The Connect button (and auto-connect at start) reads the boxes;
        auto-reconnect passes ``target``, the server it was on."""
        if self._closing:
            return
        self._manual_disconnect = False
        self.server.disconnected_on_purpose = False
        self.reconnect_timer.stop()

        # The Connect button passes its 'checked' flag; start-up auto-connect
        # and auto-reconnect pass nothing / a target (no pop-up for those
        # unless the login can never work).
        self._by_hand = bool(_clicked) and target is None
        if target is not None:
            host, port, username, password = target
        else:
            host = self.host_input.text().strip()
            port = self.port_input.value()
            username = self.user_input.text().strip()
            password = self.pass_input.text()      # as typed: a space is part of it (01-server 39)
        if not host:
            # Don't show dialog during auto-reconnect
            if self._reconnect_attempts > 0:
                self.log("Reconnect skipped: no server address")
                self._handle_connect_failure()
            else:
                QMessageBox.warning(self, "Error", "Please enter a server address.")
            return
        if target is None:
            # 'host:port' typed in the address box: the port goes in the Port
            # box, not to the name lookup ("getaddrinfo failed", Server 41).
            head, sep, tail = host.rpartition(":")
            if sep and head and tail.isdigit() and 1 <= int(tail) <= 65535 and ":" not in head:
                host, port = head.strip(), int(tail)
                self.host_input.setText(host)
                self.port_input.setValue(port)
            chosen = (host, port, username, password)
            if chosen != self._reconnect_target:
                # The owner picked a server: the memory features let go of
                # the one they held until the new link says where it is.
                server_process.forget()
                self._login_rejects = 0
            self._reconnect_target = chosen

        # A try WolfRAT makes by itself after a drop stays 'retrying' (the
        # map-load case); one the owner or the start-up asked for runs the
        # connecting lines.  Either way a press of the button cancels it.
        self._set_link_state(ConnectButton.RETRYING if target is not None
                             else ConnectButton.CONNECTING)
        self.status_label.setText("Connecting...")
        self.status_label.setToolTip(f"{host}:{port}")
        self.status_label.setStyleSheet(self.STATUS_YELLOW)
        self.log(f"Connecting to {host}:{port} as {username}...")
        if self.before_connect is not None:
            try:
                self.before_connect(host, port)
            except Exception as error:      # never let this stop a connect
                self.log(f"Manual mode check failed: {error}")

        self._pending_connect = (host, port, username, password)
        self._connect_seq += 1
        self._connect_thread = threading.Thread(
            target=self._connect_in_background,
            args=(host, port, username, password, self._connect_seq),
            name="wolfrat-connect",
            daemon=True,
        )
        self._connect_thread.start()

    def _connect_in_background(self, host, port, username, password, seq=None):
        try:
            success, msg = self.server.connect(host, port, username, password)
        except Exception as e:
            success, msg = False, f"Connect error: {e}"
        if seq is not None and seq != self._connect_seq:
            # Cancelled, or a newer connect took over, while this one was
            # still waiting on the network: its result is nobody's.  (The
            # server manager already refused it: the cancel moved its
            # connection on.)
            return
        # Plain words for a failure, and what the server's game.cfg /
        # admin.cfg say when it is on this PC (reads files only; off this
        # window's thread).
        diagnosis = None
        kind = None if success else getattr(self.server, "last_failure", None)
        if kind:
            try:
                info = getattr(self.server, "last_failure_info", None) or (host, port, username, "")
                diagnosis = login_help.diagnose(
                    kind, host, port, username, password, str(info[3]),
                    wolfrat_folder=str(self.runtime.data_dir))
            except Exception as error:      # never let the help break a connect
                diagnosis = login_help.explain(kind, host, port, str(error))
        self._diagnosis = diagnosis
        if self._closing:
            if success:
                self.server.disconnect()
            return
        try:
            self.signals.connect_signal.emit(success, msg)
        except Exception:
            # Signal emission failed — schedule reconnect directly
            pass

    def _finish_connect(self, success, msg):
        if self._closing:
            self._pending_connect = None
            self._connect_thread = None
            return
        self.log(msg)
        pending = self._pending_connect
        self._pending_connect = None
        self._connect_thread = None

        if success and not self.server.is_connected:
            # The link dropped in the last moments of the connect (a server
            # still loading a map): not connected, so retry now rather than
            # show Connected and wait a minute for the watchdog (Server 18).
            self.log("Connected, but the link dropped straight away - trying again.")
            success = False
            msg = "Connection failed: the link dropped straight after logging in"
        if success:
            if pending is None:
                self.server.disconnect()
                return
            host, port, username, password = pending
            self._reconnect_attempts = 0
            self._login_rejects = 0
            self._logged_in_with.add(pending)
            self._last_help_text = None
            self._popped.clear()
            self._show_help(None)
            warning = getattr(self.server, "rights_warning", None)
            if isinstance(warning, str) and warning:
                self._show_help(warning)
                key = ("rights",) + tuple(pending[:3])
                if key not in self._popped:
                    self._popped.add(key)
                    self._popup("This admin user can't do everything", warning)
            self.status_label.setText("Connected")
            self.status_label.setStyleSheet(self.STATUS_GREEN)
            self._set_link_state(ConnectButton.CONNECTED)
            self.refresh_btn.setEnabled(True)
            try:
                self.signals.connected_signal.emit()
            except Exception as e:
                self.log(f"Signal error: {e}")
            # Save last server for auto-reconnect on next launch
            self._save_last_server(host, port, username, password)
            # Polling starts automatically in ServerManager.connect()
            # Don't auto-apply rotation - it wipes the server's actual maps
            # Presets are loaded on demand via the Load button
        else:
            # Not trying now: red.  A retry that gets armed below turns the
            # button to 'retrying' before anything is drawn.
            self._set_link_state(ConnectButton.DISCONNECTED)
            # The reason stays on the page, not only in the wire log (Server 38).
            diagnosis = self._diagnosis
            self.status_label.setText(diagnosis.status if diagnosis else "Not Connected")
            self.status_label.setToolTip(diagnosis.text() if diagnosis else str(msg))
            self.status_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: #ff6040;")
            if diagnosis is not None:
                text = diagnosis.text()
                self._show_help(text, problem=True)
                if text != self._last_help_text:
                    # Once per change, not on every 30 s retry.
                    for line in text.split("\n"):
                        self.log(line)
                    self._last_help_text = text
            stopping = (getattr(self.server, "login_rejected", False)
                        and self._stop_after_login_reject(pending))
            # A login that can't work: one box when WolfRAT gives up (not on
            # the quiet retry before).  Anything else: a box only when the
            # Connect button was pressed, never for start-up or auto-reconnect.
            can_not_work = diagnosis is not None and diagnosis.kind in login_help.STOP_KINDS
            if diagnosis is not None and (stopping or (self._by_hand and not can_not_work)):
                key = (diagnosis.kind, diagnosis.text())
                if key not in self._popped:
                    self._popped.add(key)
                    text = diagnosis.text()
                    if stopping:
                        text += ("\n\nWolfRAT has stopped retrying (every try is written into "
                                 "the server's admin log): press Connect when it is fixed.")
                    self._popup(diagnosis.status, text)
            if stopping:
                return
            self._handle_connect_failure()

    def _show_help(self, text, problem=False) -> None:
        """The plain-words box under Server Status; None hides it."""
        if not text:
            self.help_box.setVisible(False)
            self.help_box.clear()
            return
        colour = "#ff6040" if problem else "#e8c840"
        self.help_box.setStyleSheet(
            f"border: 1px solid {colour}; border-radius: 4px; padding: 6px; color: {colour};")
        self.help_box.setText(text)
        self.help_box.setVisible(True)

    def _popup(self, title: str, text: str) -> None:
        """One box that does not block WolfRAT (the polls, the phone page and
        the chat bot carry on while it is open)."""
        try:
            if self._help_popup is not None:
                self._help_popup.close()
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("WolfRAT")
            box.setText(title)
            box.setInformativeText(text)
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setModal(False)
            box.show()
            self._help_popup = box
        except Exception as error:
            self.log(f"Could not show the login help box: {error}")

    # A login the server refused: it closes the connection on a wrong name /
    # password (live exe 0x406FCC -> DisconnectClient) or, before the login,
    # on an address no ip_restrict line allows (AcceptConnection @0x405580).
    # Every try is written into the server's admin log, and retrying cannot
    # fix it, so WolfRAT stops.  A login that already worked this session gets
    # this many more tries first, one never used gets one: on TAC a map change
    # reloads the whole server, and a good login caught in that moment is cut
    # off the same way.  A name / password the game can never take gets none.
    LOGIN_REJECT_RETRIES = 2
    LOGIN_REJECT_RETRIES_NEW = 1

    def _stop_after_login_reject(self, pending) -> bool:
        """True when auto-reconnect must stop: the login can't work."""
        self._login_rejects += 1
        kind = getattr(self.server, "last_failure", None)
        worked_before = pending is not None and pending in self._logged_in_with
        if kind == login_help.BAD_CREDENTIAL:
            allowed = 0
        elif worked_before:
            allowed = self.LOGIN_REJECT_RETRIES
        else:
            allowed = self.LOGIN_REJECT_RETRIES_NEW
        if self._login_rejects <= allowed:
            self.log("The server refused the login - trying again in case it was in the "
                     f"middle of a map change ({self._login_rejects} of {allowed}).")
            return False
        self.reconnect_timer.stop()
        self._reconnect_attempts = 0
        diagnosis = self._diagnosis
        status = diagnosis.status if diagnosis else "Wrong user name or password"
        self.status_label.setText(status)
        self.status_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: #ff6040;")
        self.log(f"{status}. Auto-reconnect has stopped (each try is written in the server's "
                 "admin log): fix it and press Connect.")
        try:
            self.signals.log_signal.emit(
                f"Connection failed: {status}. WolfRAT stopped retrying - see the Server tab, "
                "fix it and press Connect.")
        except Exception:
            pass
        return True

    # First retries come quickly: a map load drops the admin connection and
    # the new map's first seconds matter (map weapons, first blood). Dale,
    # 2026-10-15: a flat 30 s left WolfRAT 55 s late on a big TAC map.
    RECONNECT_STEPS_MS = (3 * 1000, 5 * 1000, 10 * 1000)
    RECONNECT_SLOW_MS = 30 * 1000

    def _reconnect_delay_ms(self) -> int:
        """3 s, 5 s, 10 s, then every 30 s.

        The old 30/60/120s backoff never delivered its 30s step: one drop
        raises several disconnect signals, each bumped the attempt count and
        restarted the timer, so every reconnect waited the 120s cap.
        _arm_reconnect ignores repeat signals for the same drop, so the
        attempt count here is real.
        """
        step = self._reconnect_attempts - 1
        if 0 <= step < len(self.RECONNECT_STEPS_MS):
            return self.RECONNECT_STEPS_MS[step]
        return self.RECONNECT_SLOW_MS

    def _arm_reconnect(self, reason: str) -> None:
        """Schedule one reconnect; repeat signals for the same drop are no-ops."""
        if self.reconnect_timer.isActive():
            return
        self._reconnect_attempts += 1
        delay_ms = self._reconnect_delay_ms()
        delay_s = delay_ms // 1000
        self.log(f"{reason} in {delay_s}s... (Attempt {self._reconnect_attempts})")
        self.reconnect_timer.start(delay_ms)
        # After a failed connect the reason stays in the status line (Dale
        # 2026-12-17: 'Reconnecting' alone told a new owner nothing).
        diagnosis = self._diagnosis if reason.startswith("Connection failed") else None
        if diagnosis is not None:
            self.status_label.setText(f"{diagnosis.status} - trying again in {delay_s} s")
        else:
            self.status_label.setText(
                f"Reconnecting in {delay_s} s (attempt {self._reconnect_attempts})")
        self.status_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: #e8c840;")
        # The login button says RETRYING and stays usable while retries
        # wait: pressing it is how the owner stops a retry loop (Server 42).
        self._set_link_state(ConnectButton.RETRYING)
        self.signals.reconnecting_signal.emit(self._reconnect_attempts)

    def _auto_reconnect_toggled(self, on: bool) -> None:
        # Remembered for the next start (review-1215 01-server 42, left to core-files).
        self._servers_cfg()['auto_reconnect'] = bool(on)
        self._write_servers_cfg()
        if on or not self.reconnect_timer.isActive():
            return
        self.reconnect_timer.stop()
        self._reconnect_attempts = 0
        self._set_link_state(ConnectButton.IDLE)
        self.status_label.setText("Not Connected")
        self.status_label.setStyleSheet(self.STATUS_RED)
        self.log("Auto-Reconnect switched off: the waiting retry was cancelled.")

    def _handle_connect_failure(self):
        if not self._manual_disconnect and self.auto_reconnect_cb.isChecked():
            self._arm_reconnect("Connection failed. Retrying")

    def handle_disconnect_ui(self):
        self.status_label.setText("Disconnected")
        self.status_label.setStyleSheet(self.STATUS_RED)
        if self._manual_disconnect:
            # Ended on purpose (Disconnect, or a cancel): as at start-up.
            self._set_link_state(ConnectButton.IDLE)
        elif self._pending_connect is None:
            # A lost link: red, unless a retry is armed just below.
            self._set_link_state(ConnectButton.DISCONNECTED)
        else:
            # A connect is already running: the button keeps showing it.
            self.disconnect_btn.setEnabled(False)
        self.refresh_btn.setEnabled(False)
        # The old server's name, mode and player count are not this link's
        # any more (Server 40); the next connect fills them in again.
        for label in (self.server_name_label, self.game_mode_label, self.player_count_label):
            label.setText("-")

        if not self._manual_disconnect and self.auto_reconnect_cb.isChecked():
            # A connect already in flight re-arms itself if it fails.
            if self._pending_connect is None:
                self._arm_reconnect("Connection lost. Auto-reconnecting")

    def _auto_reconnect_tick(self):
        self.reconnect_timer.stop()
        if self._closing or self._manual_disconnect:
            return
        if not self.server.is_connected:
            self.log(f"Auto-reconnecting... (Attempt {self._reconnect_attempts})")
            try:
                # Back to the server it was on, not what is typed now.
                self._do_connect(target=self._reconnect_target)
            except Exception as e:
                self.log(f"Reconnect attempt error: {e}")
                self._handle_connect_failure()
        else:
            # Still flagged connected: force teardown and re-arm rather than
            # falling through, which previously left the client silent with
            # no timer running.
            self.log("Reconnect tick: still flagged connected - forcing teardown.")
            try:
                self.server.disconnect()
            except Exception as e:
                self.log(f"Forced teardown error: {e}")
            self._handle_connect_failure()

    def _do_disconnect(self):
        # Pressed as Cancel (a connect running, or a retry waiting): there
        # was no link, so the page says 'Not Connected', not 'Disconnected'.
        only_trying = (not getattr(self.server, "is_connected", False)
                       and (self._pending_connect is not None
                            or self.reconnect_timer.isActive()))
        # A connect still waiting on the network is nobody's from here on:
        # its late result is dropped, and Connect can be pressed again now.
        self._connect_seq += 1
        if self._pending_connect is not None:
            self._connect_thread = None
        self._manual_disconnect = True
        # The phone page's "game server down" alert reads this: the admin
        # closing the link is never the server going down.
        self.server.disconnected_on_purpose = True
        self._pending_connect = None
        self._reconnect_attempts = 0
        self._reconnect_target = None
        self.reconnect_timer.stop()
        self.server.disconnect()
        self.server.stop_polling()
        # No link now: memory features let go of the server, and the
        # 'one WolfRAT per server' hold goes (pattern 9, pattern 5).
        server_process.forget()
        single_instance.release_server()
        self.handle_disconnect_ui()
        if only_trying:
            self.status_label.setText("Not Connected")
            self.log("Connect cancelled.")
        else:
            self.log("Disconnected from server.")
        self.signals.disconnected_signal.emit()

    def shutdown(self):
        """Invalidate and join the connection worker owned by this tab."""

        self._closing = True
        self._manual_disconnect = True
        self._pending_connect = None
        self.reconnect_timer.stop()
        self.server.close()
        worker = self._connect_thread
        if worker is threading.current_thread():
            raise RuntimeError("server tab cannot join its own connection worker")
        if worker is not None:
            worker.join(timeout=6)
            if worker.is_alive():
                raise RuntimeError("retail connection worker did not stop")
        if self._connect_thread is worker:
            self._connect_thread = None

    def update_gamestate(self, state: dict):
        mode = state.get('mode', '-')
        self.game_mode_label.setText(mode)

    def update_player_count(self, players: list):
        self.player_count_label.setText(str(len(players)))

    def update_settings(self, settings: dict):
        # Extract server name from settings (keys are lowercased by _parse_settings)
        for key in ('servername', 'servertitle', 'name', 'title'):
            if key in settings and settings[key]:
                self.server_name_label.setText(settings[key])
                break

    def log(self, msg: str):
        # Reconnect lifecycle lines; without them a drop reads as dead air.
        wire_log(msg)

    def _save_server(self):
        host = self.host_input.text().strip()
        port = self.port_input.value()
        user = self.user_input.text().strip()
        password = self.pass_input.text()          # as typed (01-server 39)
        if host:
            item = f"{host}:{port} ({user})"
            existing = {self.server_list.item(i).text()
                        for i in range(self.server_list.count())}
            if item not in existing:
                self.server_list.addItem(item)
            self._server_creds[(host, port, user)] = password
            self._persist_servers()

    def _delete_server(self):
        row = self.server_list.currentRow()
        if row >= 0:
            item = self.server_list.item(row)
            parsed = self._parse_server_item(item.text())
            if parsed is not None:
                self._server_creds.pop(parsed, None)
                # The 'last server' copy kept its password in the file after a
                # delete (review 01-server 13): forget it too.  A later connect
                # to that server saves it again as usual.
                last = self._servers_cfg().get('last_server')
                if isinstance(last, dict) and (
                        str(last.get('host', '')), last.get('port'), str(last.get('user', ''))) == parsed:
                    self._servers_cfg().pop('last_server', None)
                    self.log(f"Deleted {item.text()}: WolfRAT no longer connects to it by "
                             "itself at start (connect once to save it again).")
            self.server_list.takeItem(row)
            self._persist_servers()

    @staticmethod
    def _parse_server_item(text):
        """"host:port (user)" -> (host, port, user), or None.  The user name is
        everything between the first " (" after the port and the last ")", so
        a name with " (" in it, or ending in ")", loads whole (01-server 39)."""
        import re
        match = re.match(r'^(\S+):(\d+) \((.*)\)$', text or '')
        if not match:
            return None
        return match.group(1), int(match.group(2)), match.group(3)

    def _load_server(self, item: QListWidgetItem):
        parsed = self._parse_server_item(item.text())
        if parsed is None:
            return
        host, port, user = parsed
        try:
            self.host_input.setText(host)
            self.port_input.setValue(port)
            self.user_input.setText(user)
            password = self._server_creds.get((host, port, user), '')
            self.pass_input.setText(password if isinstance(password, str) else '')
        except Exception:
            pass

    def _get_servers_path(self):
        return str(self.runtime.path("wolfrat_servers.json"))

    _SERVERS_LABEL = "Your saved servers (wolfrat_servers.json)"

    def _servers_cfg(self) -> dict:
        """The server list file, read once through safe_store (review-1215
        01-server #12 / 17-core pattern 1): a damaged file is kept aside and
        the owner told, and saving works again from the defaults."""
        cfg = getattr(self, "_servers_cfg_data", None)
        if cfg is None:
            data = safe_store.load_data(self._get_servers_path(), label=self._SERVERS_LABEL,
                                        expect=(dict, list))
            if isinstance(data, list):          # old format: just a list of server strings
                data = {'servers': [s for s in data if isinstance(s, str)]}
            cfg = self._servers_cfg_data = data
        return cfg

    def _write_servers_cfg(self) -> None:
        def adopt(merged):
            self._servers_cfg_data = merged
        safe_store.save(self._get_servers_path(), self._servers_cfg(), label=self._SERVERS_LABEL,
                        merge=safe_store.merge3, adopt=adopt)

    def _persist_servers(self):
        servers = []
        for i in range(self.server_list.count()):
            servers.append(self.server_list.item(i).text())
        creds = []
        for (h, p, u), pw in self._server_creds.items():
            creds.append({'host': h, 'port': p, 'user': u, 'password': pw})
        cfg = self._servers_cfg()
        cfg['servers'] = servers
        cfg['creds'] = creds
        self._write_servers_cfg()

    def _save_last_server(self, host, port, username, password):
        """Save the last successfully connected server for auto-reconnect on next launch."""
        self._servers_cfg()['last_server'] = {
            'host': host, 'port': port,
            'user': username, 'password': password
        }
        self._write_servers_cfg()

    def _load_last_server(self):
        """Load the last connected server details and populate the fields."""
        self._servers_cfg_data = None          # read the file as it is now
        try:
            last = self._servers_cfg().get('last_server')
            if isinstance(last, dict) and isinstance(last.get('host'), str) and last.get('host'):
                port = safe_store.pick(last, 'port', 4000, int, lo=1, hi=65535,
                                       label=self._SERVERS_LABEL)
                user = last.get('user', '')
                password = last.get('password', '')
                self.host_input.setText(last['host'])
                self.port_input.setValue(port)
                self.user_input.setText(user if isinstance(user, str) else '')
                self.pass_input.setText(password if isinstance(password, str) else '')
                return True
        except Exception:
            pass
        return False

    def _load_saved_servers(self):
        try:
            data = self._servers_cfg()
            servers = data.get('servers')
            for s in (servers if isinstance(servers, list) else ()):
                if isinstance(s, str):
                    self.server_list.addItem(s)
            remembered = safe_store.pick(data, 'auto_reconnect', True, bool, label=self._SERVERS_LABEL)
            box = getattr(self, 'auto_reconnect_cb', None)
            if box is not None and box.isChecked() != remembered:
                box.blockSignals(True)
                box.setChecked(remembered)
                box.blockSignals(False)
            creds = data.get('creds')
            for c in (creds if isinstance(creds, list) else ()):
                try:
                    key = (c['host'], c['port'], c['user'])
                    self._server_creds[key] = c.get('password', '')
                except (KeyError, TypeError, AttributeError):
                    continue        # one bad saved login, not all of them
        except Exception:
            pass



class ConsoleTab(QWidget):
    """Console tab - full server log with command input."""

    _PREFS_LABEL = "Console tab settings (wolfrat_console.json)"

    def __init__(self, server: ServerManager, prefs_path=None):
        super().__init__()
        self.server = server
        self._max_lines = 5000
        self._in_flight = None          # the command on its way, until its answer or failure
        self._last_sent = ("", 0.0)    # (text, monotonic time) of the last command sent
        self._prefs_path = str(prefs_path) if prefs_path else None
        self._build_ui()
        self._load_prefs()
        self.better_console_cb.toggled.connect(self._save_prefs)
        # Never stuck greyed out: re-open the box if no answer or failure ever
        # arrives (the admin link answers or fails within ~30 s).
        self._in_flight_timer = QTimer(self)
        self._in_flight_timer.setSingleShot(True)
        self._in_flight_timer.setInterval(45000)
        self._in_flight_timer.timeout.connect(lambda: self._command_done(None))

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Better Console vs Raw Console toggle
        filter_layout = QHBoxLayout()
        self.better_console_cb = QCheckBox("Better Console (hide WolfRAT's automatic reads every 5 s)")
        self.better_console_cb.setToolTip(
            "Hides the player list, map list, settings and chat reads WolfRAT makes by itself "
            "every 5 seconds, and their answers.\nUntick it to see every command on the admin "
            "link: on a busy server that fills the view within minutes.")
        self.better_console_cb.setChecked(True)  # Default to on
        self.better_console_cb.setStyleSheet("font-weight: bold; color: #e8c840;")
        filter_layout.addWidget(self.better_console_cb)
        filter_layout.addStretch()
        layout.addLayout(filter_layout)

        # Log output - QPlainTextEdit is much faster than QTextEdit for logs
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(self._max_lines)
        self.console.setStyleSheet("""
            QPlainTextEdit {
                background-color: #0a0a00;
                color: #c0c0a0;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 10pt;
                border: 1px solid #3a3a00;
                border-radius: 4px;
                padding: 4px;
            }
        """)
        layout.addWidget(self.console)

        # Command input row
        cmd_layout = QHBoxLayout()
        cmd_label = QLabel(">")
        cmd_label.setStyleSheet("font-family: 'Consolas', monospace; font-size: 11pt; font-weight: bold; color: #e8c840;")
        cmd_layout.addWidget(cmd_label)

        self.cmd_input = QLineEdit()
        self.cmd_input.setPlaceholderText("Type a command and press Enter...")
        self.cmd_input.setToolTip(
            "One admin command at a time, e.g. PLAYER LIST, PLAYER PUNT 3, MISSION CYCLE, "
            "CHAT SEND hello.\nCHAT SEND goes out exactly as typed (white): start the text "
            "with a colour code such as <c40e040> to colour it.\nThe server answers OK to "
            "every CMD command even when the game ignored it; PLAYER commands are reliable.")
        self.cmd_input.setStyleSheet("""
            QLineEdit {
                background-color: #0a0a00;
                color: #e8c840;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 11pt;
                border: 1px solid #3a3a00;
                border-radius: 4px;
                padding: 6px;
            }
            QLineEdit:focus {
                border: 1px solid #e8c840;
            }
        """)
        self.cmd_input.returnPressed.connect(self._send_command)
        cmd_layout.addWidget(self.cmd_input)

        send_btn = SatisfyingButton("Send")
        send_btn.setFixedWidth(80)
        send_btn.clicked.connect(self._send_command)
        cmd_layout.addWidget(send_btn)
        self.send_btn = send_btn

        clear_btn = SatisfyingButton("Clear")
        clear_btn.setFixedWidth(80)
        clear_btn.clicked.connect(self.console.clear)
        cmd_layout.addWidget(clear_btn)

        layout.addLayout(cmd_layout)

    # The Better Console tick is kept between runs (review 03-console 8).
    def _load_prefs(self):
        if not self._prefs_path:
            return
        data = safe_store.load_data(self._prefs_path, label=self._PREFS_LABEL) or {}
        better = safe_store.pick(data, "better_console", True, bool, label=self._PREFS_LABEL)
        self.better_console_cb.setChecked(bool(better))

    def _save_prefs(self, *_args):
        if not self._prefs_path:
            return False
        return safe_store.save(self._prefs_path,
                               {"better_console": self.better_console_cb.isChecked()},
                               label=self._PREFS_LABEL)

    def log(self, msg: str):
        """Append a log line without flicker."""
        if self.better_console_cb.isChecked():
            # The 5 s poll's commands and answers come marked __QUIET__
            # (protocol.py); nothing else needs filtering (review 03-console 8).
            if msg.startswith("__QUIET__"):
                return

        # Strip internal __QUIET__ tag if it made it here (i.e. if Better Console is unchecked)
        if msg.startswith("__QUIET__"):
            msg = msg.replace("__QUIET__", "", 1)
        msg = msg.rstrip("\r\n")

        # Check if user is scrolled to bottom before adding text
        scrollbar = self.console.verticalScrollBar()
        at_bottom = scrollbar.value() >= scrollbar.maximum() - 2

        self.console.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {msg}")

        # Auto-scroll only if user was already at the bottom
        if at_bottom:
            scrollbar.setValue(scrollbar.maximum())

    # Plain words for the raw console's refusals (review 03-console 6).
    # (The old 'ASCII only' refusal is gone: core-chat folds the raw line to
    # the game's Latin-1 bytes instead of refusing it.)
    _REFUSAL_WORDS = (
        ("unsupported raw player verb: kick", "The server's kick is PLAYER PUNT <player number>."),
        ("goto is blocked", "GOTO is blocked here: use Skip / Next map on the Missions tab."),
        ("quit is not safe", "QUIT would end WolfRAT's admin connection, so it is never sent."),
        ("peterrabbit is not safe", "PETERRABBIT is never sent from WolfRAT."),
        ("player all mutation", "Only PLAYER PUNT ALL works on everyone. For BAN, KILL, "
                                "SWAPTEAM and ZEROSCORE use the player's number."),
        ("retail tokens", "Too many words: the server reads at most 25 words in a command "
                          "(a chat line at most 23)."),
        ("non-host range 1-250", "The player number must be 1 to 250 (0 is the server itself)."),
        ("numeric retail id", "Use the player's number (the ID column on the Players tab)."),
        ("not an admin command once logged in",
         "QUERY and EVENTLOG are not admin commands: the server only answers with its "
         "USAGE line. For the game's state use GET GAMESTATE."),
    )

    @classmethod
    def _plain_refusal(cls, reason: str) -> str:
        low = str(reason or "").casefold()
        for key, words in cls._REFUSAL_WORDS:
            if key in low:
                return words
        return str(reason or "refused")

    def _send_command(self):
        import re
        from wolfrat import admin_commands
        text = self.cmd_input.text()
        cmd = text.strip()
        if not cmd:
            return
        if self._in_flight is not None:
            # Enter pressed again (or held) while the last command is on its
            # way: MISSION CYCLE would skip two maps (review 03-console 2).
            return
        if "\n" in cmd or "\r" in cmd:
            count = len([line for line in cmd.splitlines() if line.strip()])
            self.log(f"Not sent: the box holds {count} lines. Send one command at a time.")
            return
        if not self.server.is_connected:
            self.log("⚠ Not connected to server")
            return
        words = cmd.split()
        long = None
        if (len(words) >= 3 and words[0].upper() == "MISSION" and words[1].upper() == "ADD"
                and map_names.too_long(words[2])):
            long = words[2]
        else:
            # Round 2 N1: MISSION SETNEXT n / MISSION CYCLE onto a 32+ row.
            finder = getattr(self.server, "long_map_in_raw", None)
            try:
                long = finder(cmd) if callable(finder) else None
            except Exception:
                long = None
        if long:
            # 03-console 1 / 05 A1: warned BEFORE anything is sent (the server
            # manager and the command builder refuse it as well).
            self.log(f"⚠ Not sent: {map_names.why(long)}")
            QMessageBox.warning(self, "Console", f"Not sent.\n\n{map_names.why(long)}")
            return
        same, at = self._last_sent
        if cmd == same and time.monotonic() - at < 1.0:
            return                      # a repeat of the same text within a second
        try:
            # The same checks the session makes, run BEFORE anything is shown as
            # sent, so a refused command never looks sent (review 03-console 6).
            admin_commands.raw_command(cmd)
        except ValueError as error:
            self.log(f"Not sent: {self._plain_refusal(str(error))}")
            return
        if wire_text.changed(cmd):
            # Curly quotes, long dashes and the like go out as plain ones; say
            # what was sent (review 2026-12-16 NF3). A character with no byte
            # at all ('?') was refused above by raw_command.
            self.log(f"[{cmd}] Note: sent as: {wire_text.fold(cmd)}")
        self._in_flight = cmd
        self._last_sent = (cmd, time.monotonic())
        self.cmd_input.setEnabled(False)
        self.send_btn.setEnabled(False)
        self._in_flight_timer.start()

        chat = re.fullmatch(r"CHAT[ \t]+SEND(?:[ \t]+(.*))?", cmd, re.IGNORECASE)
        if chat:
            # A chat line goes out through the one send path like every other
            # WolfRAT line (review 03-console 10): exactly as typed, as the Chat
            # tab's Send (KEEP: its own colour codes or none), typed by the
            # owner so never held, with the shared splitter and refusals.
            text = chat.group(1) or ""
            if not say_public(
                    self, text, tone=chat_out.KEEP, context="Console chat", by_hand=True,
                    on_sent=lambda line: self._console_chat_sent(cmd, line),
                    on_failed=lambda reason: self._console_chat_failed(cmd, reason)):
                self._command_done(cmd)
            return

        submit_admin(
            self,
            lambda: _ConsoleAnswer.wrap(self.server.execute_raw(cmd)),
            lambda answer: self._raw_command_accepted(cmd, answer),
            "Console command",
            on_failure=lambda _message: self._command_done(cmd),
            policy=CompletionPolicy.ACCEPTED,
        )

    def _command_done(self, command):
        if command is not None and self._in_flight != command:
            return
        self._in_flight = None
        self._in_flight_timer.stop()
        self.cmd_input.setEnabled(True)
        self.send_btn.setEnabled(True)
        self.cmd_input.setFocus()

    def _console_chat_sent(self, command, line):
        self._command_done(command)
        self.log(f"[{command}] Sent to all players: {line}")
        if self.cmd_input.text().strip() == command:
            self.cmd_input.clear()

    def _console_chat_failed(self, command, reason):
        self._command_done(command)
        self.log(f"[{command}] Not sent: {reason}. The box keeps the text.")

    def _raw_command_accepted(self, command, answer=None):
        self._command_done(command)
        result = getattr(answer, "result", answer)
        if result is not None and getattr(result, "accepted", True) is not True:
            self.log(f"[{command}] The server refused it (its answer is just above). "
                     "The box keeps the text so you can correct it.")
            return
        if self.cmd_input.text().strip() == command:
            self.cmd_input.clear()
        upper = command.upper().split()
        if upper and upper[0] == "CMD":
            # CAdminServer_HandleCmdCommand @0x404900 (Kong.c L39330-39368)
            # sends "OK - Command executed." whatever the game did with it.
            self.log(f"[{command}] Note: the server says OK to every CMD command, even when the "
                     "game ignored it. Check in game that it worked. PLAYER commands "
                     "(PUNT, BAN, KILL, SWAPTEAM) are reliable.")
        elif upper[:2] == ["MISSION", "ADD"]:
            # HandleMissionAdd @0x403D90 (Kong.c L38850-38868) answers "OK - Entry
            # Added" even when no round is running and nothing was added.
            state = str((getattr(self.server, "game_state", None) or {}).get("mode", "") or "")
            if state and "game" not in state.casefold():
                self.log(f"[{command}] Note: the server is not in a round right now "
                         f"(state: {state}), so the map may not be in the rotation. "
                         "Check the Missions tab.")


class _ConsoleAnswer:
    """A raw console result handed to the dispatcher as 'accepted', so the
    Console itself says, once, when the server refused it."""

    accepted = True
    verified = None

    def __init__(self, result):
        self.result = result

    @classmethod
    def wrap(cls, inner):
        from concurrent.futures import Future
        outer = Future()

        def finished(done):
            try:
                result = done.result()
            except BaseException as error:      # noqa: BLE001 - handed to the dispatcher
                outer.set_exception(error)
                return
            # A refusal by the server is shown by the Console, once: its own
            # answer is already on screen above (review 03-console 6).
            outer.set_result(cls(result))

        inner.add_done_callback(finished)
        return outer


class PlayerTableModel(QAbstractTableModel):
    """Model for player list - drives QTableView with zero flicker."""
    HEADERS = ["ID", "Name", "Team", "Class", "Kills", "Deaths", "Ping"]

    CLASS_MAP = {
        "0": "Rifleman", "1": "Gunner", "2": "Sniper",
        "3": "Medic", "4": "Engineer", "5": "Medic",
        "6": "Marksman", "7": "Fire Support", "8": "Rifleman",
        "9": "Engineer",
    }

    def __init__(self):
        super().__init__()
        self._players = []

    def rowCount(self, parent=None):
        return len(self._players)

    def columnCount(self, parent=None):
        return len(self.HEADERS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        return self._cell_value(
            self._players[index.row()],
            index.column(),
        )

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def update_players(self, players):
        """Replace player data efficiently - only emit dataChanged for actual changes."""
        old = self._players
        new = players

        # If row count changed, do a full reset (unavoidable; no wire-log line: it
        # happened on every join and leave, 04-players #53)
        if len(old) != len(new):
            self.beginResetModel()
            self._players = new
            self.endResetModel()
            return

        # Same row count - check each cell for changes
        changed = 0
        self._players = new
        for row in range(len(new)):
            for col in range(len(self.HEADERS)):
                old_val = self._cell_value(old[row], col) if row < len(old) else None
                new_val = self._cell_value(new[row], col)
                if old_val != new_val:
                    changed += 1
                    idx = self.index(row, col)
                    self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DisplayRole])

    def _cell_value(self, p, col):
        """Get display value for a player dict at a given column."""
        if col == 0:
            return str(p.get('id', ''))
        if col == 1:
            return str(p.get('name', ''))
        if col == 2:
            return str(p.get('team_name', p.get('team', '')))
        if col == 3:
            player_class = str(p.get('class', '')).strip()
            return self.CLASS_MAP.get(
                player_class,
                str(p.get('class', '-')),
            )
        if col == 4:
            return str(p.get('kills', '0'))
        if col == 5:
            return str(p.get('deaths', '-'))
        if col == 6:
            return str(p.get('ping', '-'))
        return None

    NUMERIC_COLUMNS = (0, 4, 5, 6)

    def sort_key(self, column):
        """A key for sorting player dicts by a column (numbers as numbers)."""
        def key(p):
            value = self._cell_value(p, column) or ""
            if column in self.NUMERIC_COLUMNS:
                try:
                    return (0, float(value), "")
                except ValueError:
                    return (1, 0.0, value.lower())
            return (0, 0.0, value.lower())
        return key

    def get_player_at(self, row):
        """Get player dict at given row."""
        if 0 <= row < len(self._players):
            return self._players[row]
        return None


class PlayersTab(QWidget):
    """Player list with admin actions."""

    def __init__(self, server: ServerManager):
        super().__init__()
        self.server = server
        self._admin_futures = QtAdminDispatcher(
            parent=self, error_sink=self.server._log
        )
        self._build_ui()

    def _build_ui(self):
        # Three pages (Dale 2026-11-16): Players = the list and Admin Actions; Team
        # Balance; Stats = Restore disconnected stats + Stats, XP and ranks (the
        # main window fills it through stats_layout).  With everything under the
        # list, a 1024x768 screen squashed the list to one row (JustAPlayer).
        outer = QVBoxLayout(self)
        self.pages = QTabWidget()
        outer.addWidget(self.pages)
        players_page = QWidget()
        layout = QVBoxLayout(players_page)
        self.pages.addTab(players_page, "Players")
        balance_page = QWidget()
        balance_page_layout = QVBoxLayout(balance_page)
        self.pages.addTab(balance_page, "Team Balance")
        stats_page = QWidget()
        self.stats_layout = QVBoxLayout(stats_page)
        self.pages.addTab(stats_page, "Stats")

        # Player table - model/view for zero-flicker updates
        self.model = PlayerTableModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(False)
        # Click a column title to sort by it (again: the other way round).  The list is
        # sorted here on every refresh, so the kept pick still follows the player
        # (04-players #53).
        self._sort = None                        # (column, descending) or None = the server's order
        self._last_players = []
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._sort_by)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self.table, 1)          # the list takes whatever room is left
        # The owner's pick is kept by WHO it is (slot + name) across the 5 s
        # refresh, never by row number (review 2026-12-15 pattern 12).
        self._kept = table_selection.KeptSelection(self.table)

        # Admin actions
        actions_group = QGroupBox("Admin Actions")
        actions_layout = QGridLayout()

        # Row 1: Warning messages
        actions_layout.addWidget(QLabel("Message:"), 0, 0)
        self.msg_input = QLineEdit()
        self.msg_input.setPlaceholderText("Optional reason / message")
        actions_layout.addWidget(self.msg_input, 0, 1, 1, 3)

        # Row 2: Action buttons
        self.warn_btn = SatisfyingButton("Warn")
        self.warn_btn.setObjectName("warnBtn")
        self.warn_btn.clicked.connect(lambda: self._admin_action("warn"))
        actions_layout.addWidget(self.warn_btn, 1, 0)

        self.punt_btn = SatisfyingButton("Punt (Kick)")
        self.punt_btn.setObjectName("puntBtn")
        self.punt_btn.clicked.connect(lambda: self._admin_action("punt"))
        actions_layout.addWidget(self.punt_btn, 1, 1)

        self.ban_btn = SatisfyingButton("Ban")
        self.ban_btn.setObjectName("banBtn")
        self.ban_btn.clicked.connect(lambda: self._admin_action("ban"))
        actions_layout.addWidget(self.ban_btn, 1, 2)

        self.kill_btn = SatisfyingButton("Kill")
        self.kill_btn.setObjectName("killBtn")
        self.kill_btn.clicked.connect(lambda: self._admin_action("kill"))
        actions_layout.addWidget(self.kill_btn, 2, 0)

        self.swap_btn = SatisfyingButton("Swap Team")
        self.swap_btn.setObjectName("swapBtn")
        self.swap_btn.setToolTip("Switch player to the other team")
        self.swap_btn.clicked.connect(lambda: self._admin_action("swap"))
        actions_layout.addWidget(self.swap_btn, 2, 1)

        self.zero_btn = SatisfyingButton("Zero Score")
        self.zero_btn.clicked.connect(lambda: self._admin_action("zero"))
        actions_layout.addWidget(self.zero_btn, 2, 2)

        actions_group.setLayout(actions_layout)
        layout.addWidget(actions_group)

        # Team balance section
        balance_group = QGroupBox("Team Balance")
        balance_layout = QVBoxLayout()

        self.balance_label = QLabel("No players")
        self.balance_label.setStyleSheet("font-size: 11pt; color: #a89830;")
        balance_layout.addWidget(self.balance_label)

        balance_btn_layout = QHBoxLayout()

        self.mix_btn = SatisfyingButton("Balance Teams")
        self.mix_btn.setStyleSheet("font-size: 11pt; padding: 8px; background-color: #1a1a00; color: #e8c840; border: 1px solid #e8c840;")
        self.mix_btn.setToolTip("Move players from the bigger team to balance team sizes")
        self.mix_btn.clicked.connect(self._mix_teams)
        balance_btn_layout.addWidget(self.mix_btn)

        self.shuffle_btn = SatisfyingButton("Mix Teams")
        self.shuffle_btn.setStyleSheet("font-size: 11pt; padding: 8px; background-color: #1a1a00; color: #e8c840; border: 1px solid #e8c840;")
        self.shuffle_btn.setToolTip("Randomly shuffle all players across both teams")
        self.shuffle_btn.clicked.connect(self._shuffle_teams)
        balance_btn_layout.addWidget(self.shuffle_btn)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(lambda: when_connected(
            self.server, self.server.refresh_players, refresh_btn, "Refresh"))
        balance_btn_layout.addWidget(refresh_btn)

        balance_layout.addLayout(balance_btn_layout)
        self.balance_layout = balance_layout   # the main window adds the Automatic row
        balance_group.setLayout(balance_layout)
        balance_page_layout.addWidget(balance_group)
        balance_page_layout.addStretch(1)

    def _get_selected_player_target(self):
        # The picked player in the newest list (kept by slot + name across
        # refreshes), never 'whoever is in that row now'.
        p = self._kept.picked()
        if p is None:
            QMessageBox.information(self, "Select Player", "Please select a player from the list first.")
            return None
        if p:
            try:
                return player_entry_from_legacy(p)
            except (TypeError, ValueError) as error:
                QMessageBox.warning(
                    self,
                    "Stale Player",
                    f"The displayed player cannot be targeted: {error}",
                )
        return None

    def _admin_action(self, action: str):
        player_target = self._get_selected_player_target()
        if player_target is None:
            return

        msg = self.msg_input.text().strip()
        display = player_target.name or str(player_target.server_id)
        # Kick, Ban, Kill, Zero Score, Warn and Swap act at once, no 'are you
        # sure?' (Dale 2026-12-16: "if I want to kill somebody, I just want it
        # to kill them"), as in 2.10.44.  The picked player is kept by slot +
        # name across the 5 s refresh (pattern 12), so the click hits the
        # player the admin picked.

        if action == "warn":
            # Send warning with custom message to player
            self._admin_futures.submit(
                lambda: self.server.warn_player(
                    player_target, msg or "You have been warned!"
                ),
                on_success=lambda _result: self.server._log(
                    f"Warning delivered to {display}: "
                    f"{msg or 'You have been warned!'}"
                ),
                context=f"Warn {display}",
            )

        elif action == "punt":
            # 04-players #8: the reason typed for a kick is said with it and logged (the
            # game's PLAYER PUNT carries no text to the player).
            kicked = one_chat_line(f"{display} has been kicked: {msg}", f"{display} has been kicked") \
                if msg else f"{display} has been kicked"
            self._admin_futures.submit(
                lambda: self.server.punt_player(
                    player_target, msg or "Kicked by admin"
                ),
                on_success=lambda _result: (
                    self.server._log(f"Kicked {display}" + (f": {msg}" if msg else "")),
                    self._announce_admin_action(kicked, f"kick announcement for {display}"),
                ),
                context=f"Kick {display}",
            )

        elif action == "ban":
            # WolfRAT's own ban list (Bans tab), then the kick: JO's own PLAYER
            # BAN too when the account ID is provably the player's alone
            # (game_ban.py, Dale 2026-12-16), else the plain punt as before.
            bans_tab = getattr(self.server, '_bans_tab', None)
            if bans_tab is not None:
                bans_tab.ban_now(display, reason=msg or "Banned by admin", kind="both")
            self._admin_futures.submit(
                lambda: game_ban.kick_after_ban(
                    self.server, player_target, msg or "Banned by admin"
                ),
                on_success=lambda _result: self._announce_admin_action(
                    f"{display} has been banned",
                    f"ban announcement for {display}",
                ),
                context=f"Ban {display}",
            )

        elif action == "kill":
            self._admin_futures.submit(
                lambda: self.server.kill_player(player_target),
                context=f"Kill {display}",
            )

        elif action == "swap":
            allow_coop = False
            if coop_swaps_blocked(self.server):
                answer = QMessageBox.question(
                    self, "Co-op map",
                    f"This is a co-op map - the other team is the bots.\n\n"
                    f"Swap {display} to the other team anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                allow_coop = True
            # PLAYER SWAPTEAM handles the team change directly
            self._admin_futures.submit(
                lambda: self.server.swap_player(player_target, allow_coop=allow_coop),
                on_success=lambda _result: self._announce_admin_action(
                    f"{display} swapped to the other team",
                    f"swap announcement for {display}",
                ),
                context=f"Swap {display}",
            )

        elif action == "zero":
            self._admin_futures.submit(
                lambda: self.server.zero_player(player_target),
                context=f"Zero score for {display}",
            )

    def _announce_admin_action(self, message, context):
        # The admin clicked it: said in Manual mode too, in the admin tone.
        say_public(self, message, tone=chat_out.ADMIN, context=context, by_hand=True)

    def _refuse_team_moves_on_coop(self, title):
        """True (and says why) when co-op protection stops team moves."""
        if not coop_swaps_blocked(self.server):
            return False
        QMessageBox.information(
            self, title,
            "This is a co-op map - the other team is the bots, so WolfRAT won't "
            "move players between teams.\n\nTo allow it, untick 'Block team swaps on "
            "co-op maps' on the Chat Bot tab.",
        )
        return True

    def _mix_teams(self):
        """Mix teams - should only be used at round start."""
        if self._refuse_team_moves_on_coop("Balance Teams"):
            return
        reply = QMessageBox.question(
            self, "Balance Teams",
            "This will move players from the bigger team to even things up.\n\n"
            "This will:\n"
            "• Randomly select players from the bigger team\n"
            "• Swap them to the other team\n"
            "• Kill them so they respawn at the correct base\n"
            "\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        submit_team_workflow(
            self,
            self.server.mix_teams,
            lambda results: self._team_moves_done("Balance Teams", results),
            "Balance teams",
            on_failure=lambda message: self._team_moves_failed("Balance Teams", message),
        )

    def _shuffle_teams(self):
        """Randomly shuffle all players across both teams."""
        if self._refuse_team_moves_on_coop("Mix Teams"):
            return
        # Only players on a side count (a spectator is on no team), and with too few the
        # owner is told here, not the game's chat (review 2026-12-15 B17).
        players = [p for p in (self.server.players or [])
                   if str(p.get('id', '')) != '0' and str(p.get('team', '')) in ('1', '2')]
        if len(players) < 2:
            QMessageBox.information(
                self, "Mix Teams",
                "Need at least 2 players on Joint Ops and Rebels to mix the teams.")
            return

        reply = QMessageBox.question(
            self, "Mix Teams",
            f"This will randomly shuffle all {len(players)} players across both teams.\n\n"
            "Players who change team will be killed to respawn at their new base.\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        submit_team_workflow(
            self,
            self.server.shuffle_teams,
            lambda results: self._team_moves_done("Mix Teams", results),
            "Mix teams",
            on_failure=lambda message: self._team_moves_failed("Mix Teams", message),
        )

    def _log_team_results(self, results):
        for line in results:
            self.server._log(line)

    def _team_moves_done(self, title, results):
        """Balance / Mix finished (review 2026-12-15 B11, B17): logged as before; the
        automatic balance is told who was moved, so it does not move them again or warn
        straight after; when nothing was moved the owner is told why."""
        self._log_team_results(results)
        moved = [line[len("Swapping "):] for line in results if line.startswith("Swapping ")]
        if moved:
            panel = self.findChild(AutoBalancePanel)
            if panel is not None:
                panel.manual_moved(moved)
        elif results:
            QMessageBox.information(self, title, str(results[0]))

    def _team_moves_failed(self, title, message):
        QMessageBox.information(self, title, f"The teams were not changed: {message}")

    def _balance_summary(self, players):
        """(text, uneven) for the line above Balance Teams / Mix Teams (review 2026-12-15 B15):
        uneven = the numbers differ by 2 or more (kills alone never make a game 'unbalanced');
        an empty server, co-op, a game without teams and a four-team game say so."""
        from wolfrat import game_modes
        on = [p for p in players if str(p.get('id', '')) != '0']
        if not on:
            return "No players", False
        count = f"{len(on)} player{'s' if len(on) != 1 else ''}"
        panel = self.findChild(AutoBalancePanel)
        game_type, team_game = None, True
        if panel is not None:
            try:
                game_type = panel.game_type_source()
                team_game = (game_modes.has_teams(game_type) if game_type is not None
                             else panel._team_game())
            except Exception:
                game_type, team_game = None, True
        if game_type is not None and coop_guard.is_coop(game_type):
            return f"Co-op map: {count} against the bots", False
        if not team_game:
            return f"Not a team game: {count}", False
        sides = {t: [p for p in on if str(p.get('team', '')) == t] for t in '1234'}
        kills = {t: sum(int(p.get('kills', '0')) for p in sides[t]) for t in '1234'}
        text = (f"Joint Ops: {len(sides['1'])} players ({kills['1']} kills)  |  "
                f"Rebels: {len(sides['2'])} players ({kills['2']} kills)")
        if sides['3'] or sides['4']:
            return (text + f"  |  Team 3: {len(sides['3'])}  |  Team 4: {len(sides['4'])}"
                    "  (four teams: not balanced)"), False
        return text, abs(len(sides['1']) - len(sides['2'])) > 1

    def update_players(self, players: list):
        # Update team balance display
        try:
            balance_text, uneven = self._balance_summary(players)
            if uneven:
                balance_text += "  ⚠ UNEVEN NUMBERS"
                self.balance_label.setStyleSheet("font-size: 11pt; color: #ff6040; font-weight: bold;")
            else:
                self.balance_label.setStyleSheet("font-size: 11pt; color: #a89830;")
            self.balance_label.setText(balance_text)
        except Exception:
            self.balance_label.setText(f"Players: {len(players)}")

        # Update model - view repaints automatically, zero flicker.  The
        # owner's pick follows the player, or is cleared when he has gone.
        self._last_players = list(players)
        shown = self._sorted(players)
        self._kept.rebuild(shown, lambda: self.model.update_players(shown))

    def _sorted(self, players):
        if self._sort is None:
            return list(players)
        column, descending = self._sort
        return sorted(players, key=self.model.sort_key(column), reverse=descending)

    def _sort_by(self, column):
        """A column title was clicked: sort by it; the same one again turns it round."""
        if self._sort is not None and self._sort[0] == column:
            self._sort = (column, not self._sort[1])
        else:
            self._sort = (column, column in PlayerTableModel.NUMERIC_COLUMNS and column != 0)
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(column, Qt.SortOrder.DescendingOrder if self._sort[1]
                                else Qt.SortOrder.AscendingOrder)
        shown = self._sorted(self._last_players)
        self._kept.rebuild(shown, lambda: self.model.update_players(shown))


class MissionsTab(QWidget):
    """Mission/map management - matches original WolfRAT layout.

    Layout:
      LEFT:   All Available Missions (QTableWidget: Mission Name | Filename)
      RIGHT:  Mission Cycle          (QTableWidget: Mission Name | r | Filename)
              Preset row: Load / Save / Rename / Delete a saved list, Clear
      FAR RIGHT: Edit Order / Shuffle, Import Old WolfRAT List, TAC Match priority

    Every route that can put a map on the server refuses a file name over
    31 characters (map_names.py: that length crashes the server).

    The map list on screen is kept current by ServerManager's 5 s poll
    (_poll_tick reads MISSION LIST); there is no refresh timer of its own.
    """

    _feed = None  # class default: the feed lock is free (see _run_feed)
    # Who to tell instead of the PC's "these maps were skipped" box: set by
    # _run_feed for the feed that is running (the phone page's loads).
    _feed_report = None
    # Called whenever a feed starts, moves on a map or ends (the phone page
    # shows the progress). MainWindow points it at the phone bridge.
    on_feed_changed = None
    # The last saved list loaded from the phone page (see phone_load_list).
    _phone_last = None
    # Old rows of the map being played, kept at the top of the list when it
    # was emptied (see _empty_cycle); taken off after the next map change.
    _leftover = None
    _leftover_busy = False
    # review-1215 05 A4: the cycle as it was just before a Replace, Edit
    # Order or Clear, kept as a saved list so one Load puts it back.
    BACKUP_LIST = "_before last change"
    _connected_view = True

    # Whole minutes left on the map, or None when unknown, stale or untimed
    # (a co-op map has no clock: the server says 0/30 all game, Dale
    # 2026-11-01). MainWindow points this at the Map Voting tab's server
    # time through MapClock, the same reading the sky timer uses.
    minutes_left = staticmethod(lambda: None)

    # Rescan Maps: the result (a map_rescan.Result or the error text) comes
    # back from its worker thread through this.
    _rescan_done = pyqtSignal(object)

    def __init__(
        self,
        server: ServerManager,
        missions_store=None,
        runtime: DesktopRuntime | None = None,
    ):
        super().__init__()
        self.server = server
        self.runtime = runtime or DesktopRuntime.production()
        self._missions_store = missions_store
        self._all_maps = []  # full available list [{file, display}]
        self._rotation_maps = []  # compatibility view [filename, ...]
        self._rotation_entries = []  # authoritative MissionEntry per table row
        self._main_window = None  # set by MainWindow after creation
        self._presets = {}  # saved rotation presets
        # {"label", "done", "total"} while a feed (Load Preset, Edit Order)
        # is putting maps on the server; None when idle. See _run_feed.
        self._feed = None
        self._load_presets()
        self._load_leftover()
        self._build_ui()

    def _send_mission_add(self, filename, count=1):
        """Add a catalog mission using the retail-aware facade."""
        return self.server.add_mission(
            filename, auto_switch_sides=(count == 2)
        )

    @staticmethod
    def _send_mission_add_to_server(server, filename, count=1):
        """Add a catalog mission through a specific server facade."""
        return server.add_mission(
            filename, auto_switch_sides=(count == 2)
        )

    def _preset_path(self):
        return str(self.runtime.path("wolfrat_rotations.json"))

    _PRESETS_LABEL = "Your saved map lists (wolfrat_rotations.json)"
    _TAB_LABEL = "Missions tab settings (wolfrat_missions_tab.json)"

    # ---- The tab's own small settings file (review-1215) ----
    # 05 A10: the TAC tick box; 05 A7: the note of the playing map's old row
    # kept at the top after a Replace (it used to live in memory only, so a
    # restart left that row in the rotation for good).

    def _tab_settings_path(self):
        return str(self.runtime.path("wolfrat_missions_tab.json"))

    def _load_leftover(self):
        # safe_store: BOM-tolerant, a damaged file kept aside + the owner told.
        self._tab_settings = dict(safe_store.load_data(
            self._tab_settings_path(), label=self._TAB_LABEL) or {})
        self._tab_settings["prefer_tac"] = safe_store.pick(
            self._tab_settings, "prefer_tac", True, bool, label=self._TAB_LABEL)
        note = self._tab_settings.get("kept_row")
        try:
            if isinstance(note, dict) and note.get("after"):
                rows = int(note["rows"])
                after = tuple(str(n).casefold() for n in note["after"])
                if rows > 0 and after and str(note["file"]).casefold() == after[0]:
                    self._leftover = {
                        "file": str(note["file"]).casefold(),
                        "name": str(note.get("name") or note["file"]),
                        "rows": rows, "after": after, "tries": 0,
                    }
        except Exception:
            self._leftover = None

    def _save_tab_settings(self):
        try:
            path = self._tab_settings_path()
        except Exception:   # a tab built without __init__ (tests)
            return False
        return safe_store.save(path, self._tab_settings, label=self._TAB_LABEL)

    def _store_leftover(self):
        """Write the kept-row note (or its absence) to disk. A stale note is
        safe: _take_off_leftover only acts on a list that still starts the
        way the note says."""
        if not isinstance(self.__dict__.get("_tab_settings"), dict):
            self._tab_settings = {}   # a tab built without __init__ (tests)
        left = self._leftover
        note = None
        if left is not None and left.get("after") and left.get("rows", 0) > 0:
            note = {"file": left["file"], "name": left["name"],
                    "rows": int(left["rows"]), "after": list(left["after"])}
        if self._tab_settings.get("kept_row") != note:
            self._tab_settings["kept_row"] = note
            self._save_tab_settings()

    def _prefer_tac_changed(self, state):
        value = bool(state)
        if self._missions_store is not None:
            self._missions_store.prefer_tac = value
        self._tab_settings["prefer_tac"] = value
        self._save_tab_settings()


    def _load_presets(self):
        # safe_store: BOM-tolerant, a damaged file kept aside + the owner told,
        # one bad list skipped (review-1215 05-missions P1, 17-core pattern 1).
        data = safe_store.load_data(self._preset_path(), label=self._PRESETS_LABEL)
        self._presets = {str(name): maps for name, maps in data.items() if isinstance(maps, list)}

    def _save_presets(self) -> bool:
        def adopt(merged):
            self._presets = {str(n): m for n, m in merged.items() if isinstance(m, list)}
            try:
                for name in self._presets:
                    if self.preset_combo.findText(name) < 0:
                        self.preset_combo.addItem(name)
            except Exception:
                pass
        ok = safe_store.save(self._preset_path(), self._presets, label=self._PRESETS_LABEL,
                             merge=safe_store.merge3, adopt=adopt)
        if not ok:
            try:
                self.server._log("Could not save the map lists file (wolfrat_rotations.json); "
                                 "see the log for why.")
            except Exception:
                pass
        return ok

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # =========================================================
        # MAIN AREA: 3-column layout
        #   LEFT: Available Missions | RIGHT: Mission Cycle | FAR RIGHT: Buttons
        # =========================================================
        main_h = QHBoxLayout()
        main_h.setSpacing(6)

        # ---- LEFT: All Available Missions ----
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(4)

        left_header = QLabel("All Available Missions")
        left_header.setStyleSheet("font-weight: bold; font-size: 11pt; color: #e8c840;")
        left_layout.addWidget(left_header)

        # Search + mode filter
        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search maps...")
        self.search_input.textChanged.connect(self._filter_maps)
        search_row.addWidget(self.search_input, 1)

        # 05 A12: the modes are the ones the server's map titles carry
        # ("TD - Downtown" -> TD), matched exactly; rebuilt with the list.
        self.mode_filter = QComboBox()
        self.mode_filter.addItem("All Modes")
        self.mode_filter.setToolTip(
            "Show only maps of one game mode, as the server's map title "
            "names it (the part before ' - ').")
        self.mode_filter.currentTextChanged.connect(self._filter_maps)
        search_row.addWidget(self.mode_filter)
        left_layout.addLayout(search_row)

        # Available maps table: Mission Name | Filename
        self.available_table = QTableWidget(0, 2)
        self.available_table.setHorizontalHeaderLabels(["Mission Name", "Filename"])
        self.available_table.horizontalHeader().setStretchLastSection(True)
        self.available_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.available_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.available_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.available_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.available_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.available_table.customContextMenuRequested.connect(self._available_context_menu)
        self.available_table.doubleClicked.connect(self._double_click_add)
        left_layout.addWidget(self.available_table, 1)

        # Bottom buttons
        avail_btns = QHBoxLayout()
        refresh_avail_btn = SatisfyingButton("Refresh")
        refresh_avail_btn.setToolTip("Read the server's list of map files again.")
        refresh_avail_btn.clicked.connect(lambda: when_connected(
            self.server, self.server.refresh_available_maps, refresh_avail_btn, "Refresh"))
        avail_btns.addWidget(refresh_avail_btn)

        self.rescan_btn = SatisfyingButton("Rescan Maps")
        self.rescan_btn.setToolTip(
            "Copied new map files into the server folder? This makes the running "
            "server find them, with no restart. WolfRAT must be on the server's own PC "
            "and the server must be running a game."
        )
        self.rescan_btn.clicked.connect(self._rescan_maps)
        self._rescan_done.connect(self._rescan_finished)
        self._rescan_running = False
        avail_btns.addWidget(self.rescan_btn)

        add_btn = SatisfyingButton("Add to Rotation (1x)")
        add_btn.clicked.connect(lambda: self._add_to_rotation("1x"))
        avail_btns.addWidget(add_btn)

        add_btn2 = SatisfyingButton("Add to Rotation (2x)")
        add_btn2.clicked.connect(lambda: self._add_to_rotation("2x"))
        avail_btns.addWidget(add_btn2)

        add_all_btn = SatisfyingButton("Add All")
        add_all_btn.setToolTip(
            "Add every map shown in this list (after the search and mode "
            "filter) to the end of the rotation. Asks first.")
        add_all_btn.clicked.connect(lambda: self._add_all_visible("1x"))
        avail_btns.addWidget(add_all_btn)
        left_layout.addLayout(avail_btns)

        main_h.addWidget(left, 1)  # stretch=1

        # ---- RIGHT: Mission Cycle (rotation) ----
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        right_header = QLabel("Mission Cycle")
        right_header.setStyleSheet("font-weight: bold; font-size: 11pt; color: #e8c840;")
        right_layout.addWidget(right_header)
        # 05 A15: said while the link is down (the lists are the last read).
        self.link_label = QLabel(
            "Not connected: both lists are as last read and may be out of date.")
        self.link_label.setStyleSheet("color: #ff8060; font-weight: bold;")
        self.link_label.setVisible(False)
        right_layout.addWidget(self.link_label)
        # Round 2 N1: a row from game.cfg with a file name over 31 characters
        # crashes the server when the rotation reaches it. WolfRAT refuses to
        # cycle onto it, but a round that ends by itself still loads it.
        long_row = QHBoxLayout()
        self.long_rows_label = QLabel("")
        self.long_rows_label.setWordWrap(True)
        self.long_rows_label.setStyleSheet("color: #ff6060; font-weight: bold;")
        long_row.addWidget(self.long_rows_label, 1)
        self.long_rows_btn = QPushButton("Remove them")
        self.long_rows_btn.setToolTip("Take every map with a file name over 31 characters "
                                      "off the server's Mission Cycle (asks first).")
        self.long_rows_btn.clicked.connect(self._remove_long_rows)
        long_row.addWidget(self.long_rows_btn)
        self.long_rows_label.setVisible(False)
        self.long_rows_btn.setVisible(False)
        right_layout.addLayout(long_row)

        # Rotation table: Mission Name | r | Filename
        self.rotation_table = QTableWidget(0, 3)
        self.rotation_table.setHorizontalHeaderLabels(["Mission Name", "r", "Filename"])
        r_header = self.rotation_table.horizontalHeaderItem(1)
        if r_header is not None:   # 05 A16: say what 'r' means
            r_header.setToolTip(
                "Rounds: 1 = played once (x1), 2 = played twice, swapping "
                "sides (x2). Right-click a row to change it.")
        self.rotation_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.rotation_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.rotation_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.rotation_table.horizontalHeader().resizeSection(1, 30)
        self.rotation_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.rotation_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rotation_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rotation_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rotation_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.rotation_table.customContextMenuRequested.connect(self._rotation_context_menu)
        right_layout.addWidget(self.rotation_table, 1)

        # Rotation buttons
        rot_btns = QHBoxLayout()
        refresh_rot_btn = SatisfyingButton("Refresh")
        refresh_rot_btn.setToolTip("Read the server's Mission Cycle (rotation) again.")
        refresh_rot_btn.clicked.connect(lambda: when_connected(
            self.server, self.server.refresh_missions, refresh_rot_btn, "Refresh"))
        rot_btns.addWidget(refresh_rot_btn)

        setnext_btn = SatisfyingButton("Queue Next")
        setnext_btn.setToolTip("Queue selected map as next (won't cycle immediately)")
        setnext_btn.clicked.connect(self._set_next_map)
        rot_btns.addWidget(setnext_btn)

        run_btn = SatisfyingButton("Run Now")
        run_btn.setToolTip("Switch server to the selected map now")
        run_btn.clicked.connect(self._run_selected_map)
        rot_btns.addWidget(run_btn)

        remove_btn = SatisfyingButton("Remove")
        remove_btn.clicked.connect(self._remove_from_rotation)
        rot_btns.addWidget(remove_btn)


        right_layout.addLayout(rot_btns)

        # Presets row
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItem("(none)")
        for name in self._presets:
            self.preset_combo.addItem(name)
        preset_row.addWidget(self.preset_combo, 1)
        load_preset_btn = QPushButton("Load")
        load_preset_btn.clicked.connect(self._load_preset)
        preset_row.addWidget(load_preset_btn)
        save_preset_btn = QPushButton("Save")
        save_preset_btn.clicked.connect(self._save_preset)
        preset_row.addWidget(save_preset_btn)
        # 05 A16: a saved list could not be renamed or deleted at all.
        rename_preset_btn = QPushButton("Rename")
        rename_preset_btn.setToolTip("Rename the saved list picked next to Preset.")
        rename_preset_btn.clicked.connect(self._rename_preset)
        preset_row.addWidget(rename_preset_btn)
        delete_preset_btn = QPushButton("Delete")
        delete_preset_btn.setToolTip(
            "Delete the saved list picked next to Preset (asks first). "
            "The server's rotation is not touched.")
        delete_preset_btn.clicked.connect(self._delete_preset)
        preset_row.addWidget(delete_preset_btn)
        clear_btn = QPushButton("Clear")
        clear_btn.setToolTip(
            "Empty the SERVER's Mission Cycle (asks first). Saved lists are "
            "not touched; the old cycle is kept as '_before last change'.")
        clear_btn.clicked.connect(self._clear_rotation)
        preset_row.addWidget(clear_btn)
        right_layout.addLayout(preset_row)

        main_h.addWidget(right, 1)  # stretch=1

        # ---- FAR RIGHT: Action buttons column ----
        action_col = QWidget()
        action_col.setFixedWidth(140)
        action_layout = QVBoxLayout(action_col)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(6)

        action_layout.addWidget(QLabel(""))  # spacer for header alignment
        action_layout.addSpacing(20)

        # Replaces Move Up / Move Down (2.6.5-2.10.24), which only moved rows
        # in this table: the server never saw the new order.
        self.edit_order_btn = SatisfyingButton("Edit Order /\nShuffle")
        self.edit_order_btn.setToolTip(
            "Change the Mission Cycle: drag maps with the mouse, move them, "
            "delete them, or shuffle the list like a deck of cards. OK puts "
            "the new list on the server; OK and Save also saves it as the "
            "preset it came from."
        )
        self.edit_order_btn.clicked.connect(self._open_order_editor)
        action_layout.addWidget(self.edit_order_btn)

        self.import_btn = SatisfyingButton("Import Old\nWolfRAT List")
        self.import_btn.setToolTip(
            "Turn map lists saved by the old WolfRAT (or a text file with "
            "one map file name per line) into saved lists here. Pick one "
            "next to Preset and press Load to put it on the server."
        )
        self.import_btn.clicked.connect(self._import_old_lists)
        action_layout.addWidget(self.import_btn)

        action_layout.addSpacing(15)

        # 05 A10: kept across restarts; says what it does.
        prefer_tac = bool(self._tab_settings.get("prefer_tac", True))
        self.tac_fuzzy_cb = QCheckBox("!map prefers\nTAC versions")
        self.tac_fuzzy_cb.setChecked(prefer_tac)
        self.tac_fuzzy_cb.setToolTip(
            "When a chat !map (or !vote) name fits both a plain map and its "
            "TAC version equally well, pick the TAC one. Changes nothing on "
            "this tab, and nothing on a server without TAC maps.")
        self.tac_fuzzy_cb.setStyleSheet("font-size: 8pt;")
        self.tac_fuzzy_cb.stateChanged.connect(self._prefer_tac_changed)
        if self._missions_store:
            self._missions_store.prefer_tac = prefer_tac
        action_layout.addWidget(self.tac_fuzzy_cb)

        action_layout.addStretch()

        main_h.addWidget(action_col)

        layout.addLayout(main_h, 1)  # stretch=1 for main area

    def _parse_mission_name(self, filename):
        """Extract a human-readable mission name from a filename.
        e.g. 'AS-Teotihuacan.bms' -> 'AS-Teotihuacan'
        """
        name = filename
        for ext in ('.bms', '.npj', '.npz'):
            if name.lower().endswith(ext):
                name = name[:-len(ext)]
        return name

    def _find_display_name(self, filename):
        """Look up the display name for a filename from the available maps list.
        e.g. 'ASY_G1A.BMS' -> 'AS - Flooded Village'
        Falls back to _parse_mission_name if not found.
        """
        fl = filename.lower()
        for m in self._all_maps:
            if m.get('file', '').lower() == fl:
                return m.get('desc', '') or self._parse_mission_name(filename)
        return self._parse_mission_name(filename)

    def _add_rotation_row(
        self,
        filename,
        play_count=1,
        is_current=False,
        display_name=None,
        mission=None,
    ):
        """Add a row to the Mission Cycle table."""
        row = self.rotation_table.rowCount()
        self.rotation_table.insertRow(row)
        name = display_name if display_name else self._parse_mission_name(filename)
        name_item = QTableWidgetItem(name)
        self.rotation_table.setItem(row, 0, name_item)

        r_item = QTableWidgetItem(str(play_count))
        r_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rotation_table.setItem(row, 1, r_item)

        file_item = QTableWidgetItem(filename)
        if mission is not None:
            file_item.setData(
                Qt.ItemDataRole.UserRole, mission.queue_index
            )
        self.rotation_table.setItem(row, 2, file_item)
        if map_names.too_long(filename):
            # A row from game.cfg can be too long: say so (it crashes the server).
            self._mark_too_long(name_item, file_item, filename)

        if is_current:
            # Running / queued-next map: green + marker + bold, so it never
            # looks like the row the admin clicked (selection is gold).  The
            # marker and bold survive selection; the colour does not.
            running = mission is None or mission.is_current or not mission.is_next
            marker = "▶" if running else "▷"   # ▶ running, ▷ next
            name_item.setText(f"{marker} {name}")
            for col in range(3):
                item = self.rotation_table.item(row, col)
                if item:
                    item.setBackground(QColor("#0a2a08"))
                    item.setForeground(QColor("#9dff70"))
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)

    def update_missions(self, missions: list):
        """Update the current rotation from mission list response."""
        try:
            entries = tuple(self.server.mission_entries)
            self._take_off_leftover(entries)
            self._show_long_rows(entries)

            # Skip rebuild if data hasn't changed (prevents flicker from polling)
            fingerprint = tuple(
                (
                    mission.queue_index,
                    mission.filename.casefold(),
                    mission.is_current,
                    mission.is_next,
                    mission.one_shot,
                    mission.is_flipped,
                    mission.double_time,
                )
                for mission in entries
            )
            if fingerprint == getattr(
                self, '_last_mission_fingerprint', None
            ):
                # Retain the latest revision-bearing records even when no
                # visual rebuild is necessary.
                self._rotation_entries = list(entries)
                return
            self._last_mission_fingerprint = fingerprint

            # Suppress repaints to prevent flicker
            self.setUpdatesEnabled(False)

            # Remember the exact queue occurrence that was selected.
            prev_row = self.rotation_table.currentRow()
            prev_entry = self._mission_entry_at(prev_row)

            self._rotation_maps.clear()
            self._rotation_entries.clear()
            self.rotation_table.setRowCount(0)

            restored = -1
            kept = self._kept_rows(entries)
            for mission in entries:
                filename = mission.filename
                display_name = self._find_display_name(filename)
                row_idx = len(self._rotation_maps)
                row_name = display_name
                if row_idx < kept:
                    row_name = (
                        f"{display_name}  (old row: leaves the list when "
                        "the next map starts)"
                    )
                self._rotation_maps.append(filename)
                self._rotation_entries.append(mission)

                is_current = mission.is_current or mission.is_next
                play_count = 2 if mission.double_time else 1
                self._add_rotation_row(
                    filename,
                    play_count,
                    is_current,
                    display_name=row_name,
                    mission=mission,
                )

                # Track which row to restore
                if (
                    prev_entry is not None
                    and mission.queue_index == prev_entry.queue_index
                    and mission.filename.casefold()
                    == prev_entry.filename.casefold()
                ):
                    restored = row_idx

                # Push the map being PLAYED to the main status bar (05 A5:
                # the queued next map used to overwrite it).
                if mission.is_current:
                    if hasattr(self, '_main_window') and self._main_window:
                        self._main_window.status_map_label.setText(f" Map: {display_name} ")

            # Restore selection
            if restored >= 0:
                self.rotation_table.selectRow(restored)
            elif prev_entry is None and self.rotation_table.rowCount() > 0:
                pass  # Don't auto-select if nothing was selected before
        except Exception as e:
            # 05 A16: the built exe has no console; say it in the log.
            self.server._log(f"[MISSIONS] Could not show the map list: {e}")
        finally:
            self.setUpdatesEnabled(True)

    # ---- Rescan Maps (Dale, 2026-12-06) ----
    # The game reads its mission files once, at start-up, so a map copied in
    # later could not be added without a server restart. map_rescan.py makes
    # the running server read them again (WolfRAT on the server's own PC).

    def _rescan_maps(self):
        if self._rescan_running or self._feed_busy("Rescan Maps"):
            return
        if not self._start_rescan():
            self.server._log(
                "Rescan Maps: WolfRAT must be connected to the server and "
                "running on the server's own PC."
            )

    def rescan_from_chat(self, say):
        """!reload (Dale, 2026-12-18): the Rescan Maps button, typed by a
        moderator or on the phone.  Returns None when the rescan started
        (``say(line)`` gets one chat line with the result when it is done),
        else the reason it could not start, short enough for game chat.
        No message boxes on the PC for a typed reload: the log has it."""
        if self._rescan_running:
            return "The map list is already being reloaded."
        if self._feed_busy_text() is not None:
            return "Maps are still being loaded. Try !reload later."
        if not self._start_rescan(say):
            return "!reload needs WolfRAT on the server's own PC."
        return None

    def _start_rescan(self, say=None):
        """Start the rescan on its own thread; False when the server's
        process is not on this PC.  ``say``: a typed !reload's reply."""
        pids = weather.find_process_ids()
        if not pids:
            return False
        pid = pids[0]
        known = [m.get('file', '') for m in self._all_maps]
        data_dir = str(self.runtime.data_dir)
        self._rescan_running = True
        self._rescan_reply = say
        self.rescan_btn.setEnabled(False)
        self.server._log("Rescan Maps: asking the server to read its map files again...")

        def work():
            try:
                outcome = map_rescan.rescan(pid, data_dir, known)
            except map_rescan.MapRescanError as error:
                outcome = str(error)
            except Exception as error:  # never leave the button dead
                outcome = f"Rescan failed: {error}"
            self._rescan_done.emit(outcome)

        threading.Thread(target=work, name="map-rescan", daemon=True).start()
        return True

    def _rescan_finished(self, outcome):
        self._rescan_running = False
        self.rescan_btn.setEnabled(True)
        say, self._rescan_reply = getattr(self, "_rescan_reply", None), None
        if say is not None:
            # A typed !reload: the result in game chat, the full line in the log.
            if isinstance(outcome, map_rescan.Result):
                self.server._log(outcome.line())
                when_connected(self.server, self.server.refresh_available_maps, None, "!reload")
                when_connected(self.server, self.server.refresh_missions, None, "!reload")
                line = outcome.chat_line()
            else:
                self.server._log(f"!reload: {outcome}")
                line = map_rescan.failed_chat_line(outcome)
            try:
                say(line)
            except Exception as error:      # the rescan itself is done either way
                wire_log(f"[MISSIONS] !reload reply not sent: {error}")
            return
        if isinstance(outcome, map_rescan.Result):
            self.server._log(outcome.line())
            # The server's list has new numbers now: read both lists again
            # (link gone meanwhile: a plain line, and the warning below still shows).
            when_connected(self.server, self.server.refresh_available_maps, None, "Rescan Maps")
            when_connected(self.server, self.server.refresh_missions, None, "Rescan Maps")
            if outcome.too_long:
                QMessageBox.warning(
                    self, "Rescan Maps",
                    "Do not add: " + ", ".join(outcome.too_long) + "\n\n"
                    f"A map file name over {map_rescan.MAX_FILE_NAME} characters "
                    "(with the extension) crashes the server when the map loads. "
                    "Rename the file first.",
                )
        else:
            self.server._log(f"Rescan Maps: {outcome}")
            QMessageBox.warning(self, "Rescan Maps", str(outcome))

    def update_available_maps(self, data: str):
        """The server's MISSION AVAILABLE text arrived. With the map cache
        linked, the cache parses it and refreshes this table (05 A16: there
        used to be a second, weaker parser here that cut 'Foo (night)' to
        'Foo', and the table was built twice). Without one (tests), the same
        parser is used here."""
        store = self._missions_store
        if store is not None and getattr(store, "_missions_tab", None) is self:
            return
        try:
            self.setUpdatesEnabled(False)
            self._all_maps = [
                {'file': m['file'], 'desc': m['name'] if m['name'] != MissionsStore._strip_ext(m['file']) else ''}
                for m in MissionsStore.parse_available(data)
            ]
            self._populate_available_table()
        except Exception as e:
            self.server._log(f"[MISSIONS] Could not show the server's maps: {e}")
        finally:
            self.setUpdatesEnabled(True)

    @staticmethod
    def _map_mode(entry):
        """The game mode a map's title names ('TD - Downtown' -> 'TD'), or
        ''. The vault's Map Rotation page: file prefixes are unreliable."""
        desc = str(entry.get('desc', '') or '')
        if ' - ' in desc:
            mode = desc.split(' - ', 1)[0].strip()
            if 0 < len(mode) <= 8 and ' ' not in mode:
                return mode.upper()
        return ''

    def _refresh_mode_filter(self):
        """Rebuild the mode drop-down from the modes on the server's list."""
        modes = sorted({self._map_mode(m) for m in self._all_maps} - {''})
        current = self.mode_filter.currentText()
        wanted = ["All Modes"] + modes
        if [self.mode_filter.itemText(i) for i in range(self.mode_filter.count())] == wanted:
            return
        self.mode_filter.blockSignals(True)
        try:
            self.mode_filter.clear()
            self.mode_filter.addItems(wanted)
            self.mode_filter.setCurrentText(current if current in wanted else "All Modes")
        finally:
            self.mode_filter.blockSignals(False)

    def _mark_too_long(self, name_item, file_item, filename):
        """Red text + a tip on a map whose file name would crash the server."""
        tip = map_names.why(filename)
        for item in (name_item, file_item):
            if item is not None:
                item.setForeground(QColor("#ff6060"))
                item.setToolTip(tip)
        if name_item is not None and "(name too long)" not in name_item.text():
            name_item.setText(f"{name_item.text()}  (name too long)")

    def _populate_available_table(self):
        """Fill the available maps table respecting current filter."""
        self._refresh_mode_filter()
        search = self.search_input.text().strip().lower()
        mode = self.mode_filter.currentText()
        self.available_table.setRowCount(0)

        for m in self._all_maps:
            filename = m['file']
            desc = m['desc']
            # Use the server's mission name if available, otherwise strip extension from filename
            name = desc if desc else self._parse_mission_name(filename)
            # Filter
            if search:
                combined = f"{name} {filename} {desc}".lower()
                if search not in combined:
                    continue
            if mode != 'All Modes' and self._map_mode(m) != mode:
                continue

            row = self.available_table.rowCount()
            self.available_table.insertRow(row)
            name_item = QTableWidgetItem(name)
            file_item = QTableWidgetItem(filename)
            self.available_table.setItem(row, 0, name_item)
            self.available_table.setItem(row, 1, file_item)
            if map_names.too_long(filename):
                self._mark_too_long(name_item, file_item, filename)

    def _filter_maps(self):
        self._populate_available_table()

    def load_available_from_store(self):
        """Load available maps table from MissionsStore (on startup)."""
        try:
            self.setUpdatesEnabled(False)
            self._all_maps = []
            for m in self._missions_store._data.get('available', []):
                self._all_maps.append({'file': m.get('file', ''), 'desc': m.get('name', '')})
            self._populate_available_table()
        except Exception as e:
            self.server._log(f"[MISSIONS] Could not show the saved map list: {e}")
        finally:
            self.setUpdatesEnabled(True)

    def set_connected(self, connected):
        """05 A15: grey both lists and say so while the link is down."""
        connected = bool(connected)
        self._connected_view = connected
        self.link_label.setVisible(not connected)
        for table in (self.available_table, self.rotation_table):
            table.setEnabled(connected)

    def _refuse_long_names(self, names, title):
        """True (after one box + a log line) when any of ``names`` is too
        long for the server: those must never be sent (map_names.py)."""
        long = map_names.long_names(names)
        if not long:
            return False
        text = map_names.why_list(long)
        self.server._log(f"[MISSIONS] Not added: {text}")
        QMessageBox.warning(self, title, text)
        return True

    def _show_long_rows(self, entries):
        """Round 2 N1: say when the cycle holds a map the server would crash on."""
        long = [m for m in entries if map_names.too_long(m.filename)]
        label = getattr(self, "long_rows_label", None)
        if label is None:
            return
        if long:
            names = ", ".join(dict.fromkeys(m.filename for m in long))
            label.setText(
                f"{len(long)} map{'s' if len(long) != 1 else ''} in the cycle ha"
                f"{'ve' if len(long) != 1 else 's'} a file name over "
                f"{map_names.MAX_FILE_NAME} characters ({names}). The server crashes "
                "when the rotation reaches one: remove it, or rename the file.")
            label.setToolTip(map_names.why(long[0].filename))
        label.setVisible(bool(long))
        self.long_rows_btn.setVisible(bool(long))

    def _remove_long_rows(self):
        """Remove every too-long row, highest row first (the rows below keep
        their numbers). Asks first; waits for a running load."""
        if self._feed_busy("Remove long names"):
            return
        long = sorted((m for m in self.server.mission_entries if map_names.too_long(m.filename)),
                      key=lambda m: m.queue_index, reverse=True)
        if not long:
            return
        reply = QMessageBox.question(
            self, "Remove long names",
            f"Take {len(long)} map{'s' if len(long) != 1 else ''} off the server's "
            "Mission Cycle?\n\n" + "\n".join(m.filename for m in reversed(long)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        def remove(index):
            if index >= len(long):
                self.server._log(f"Removed {len(long)} map(s) with a file name over "
                                 f"{map_names.MAX_FILE_NAME} characters from the rotation.")
                return
            target = long[index]
            submit_admin(
                self,
                lambda: self.server.remove_mission(target),
                lambda _result: remove(index + 1),
                f"Remove {target.filename} (file name too long)",
            )

        remove(0)

    def _in_rotation(self, filename):
        key = str(filename).casefold()
        return any(str(f).casefold() == key for f in self._rotation_maps)

    def _add_to_rotation(self, count="1x"):
        """Add selected available maps to rotation."""
        selected = self.available_table.selectionModel().selectedRows()
        rows = sorted(set(idx.row() for idx in selected))
        files = []
        for row in rows:
            file_item = self.available_table.item(row, 1)
            if file_item:
                files.append(file_item.text())
        self._refuse_long_names(files, "Add to Rotation")
        for filename in files:
            if not map_names.too_long(filename):
                self._add_map_to_rotation(filename, count)

    def _double_click_add(self, index):
        """Double-click on available map -> add to rotation (1x)."""
        row = index.row()
        file_item = self.available_table.item(row, 1)
        if file_item:
            self._add_map_to_rotation(file_item.text(), "1x")

    def _available_context_menu(self, pos):
        """Right-click on available maps table."""
        row = self.available_table.indexAt(pos).row()
        if row < 0:
            return
        file_item = self.available_table.item(row, 1)
        if not file_item:
            return
        filename = file_item.text()
        name = self._parse_mission_name(filename)

        menu = QMenu(self)
        add1 = menu.addAction(f"Add {name} - Play Once")
        add1.triggered.connect(lambda checked=False, f=filename: self._add_map_to_rotation(f, "1x"))
        add2 = menu.addAction(f"Add {name} - Play Twice")
        add2.triggered.connect(lambda checked=False, f=filename: self._add_map_to_rotation(f, "2x"))
        menu.exec(self.available_table.mapToGlobal(pos))

    def _add_map_to_rotation(self, filename, count="1x"):
        """Add a map to rotation and send to server."""
        if self._refuse_long_names([filename], "Add to Rotation"):
            return
        if self._in_rotation(filename):
            # 05 A14: used to do nothing and say nothing.
            self.server._log(
                f"{filename} is already in the rotation (right-click its row "
                "in the Mission Cycle to change x1 / x2).")
            return
        if not self.server.is_connected:
            # 05 A15: say 'not connected', not 'not in the snapshot'.
            self.server._log(tell_not_connected(self, "Add to Rotation"))
            return
        if self._feed_busy("Add to Rotation"):
            return   # an add in the middle of a load would land among its maps
        play_count = 1 if count == "1x" else 2
        submit_admin(
            self,
            lambda: self._send_mission_add(filename, play_count),
            lambda _result: self.server._log(
                f"Added {filename} to rotation ({count})"
            ),
            f"Add mission {filename}",
        )

    def _add_all_visible(self, count="1x"):
        """Add all visible (filtered) available maps to rotation: asks first
        with the count, leaves out names that would crash the server and
        maps already in the cycle, and goes through the feed (lock, time
        check, summary at the end). 05 A6."""
        if self._feed_busy("Add All"):
            return
        files, seen = [], set()
        for row in range(self.available_table.rowCount()):
            file_item = self.available_table.item(row, 1)
            if file_item and file_item.text().casefold() not in seen:
                seen.add(file_item.text().casefold())
                files.append(file_item.text())
        long = map_names.long_names(files)
        already = [f for f in files if self._in_rotation(f)]
        adding = [f for f in files if not map_names.too_long(f) and not self._in_rotation(f)]
        notes = []
        if already:
            notes.append(f"{len(already)} already in the rotation (left as they are).")
        if long:
            notes.append(map_names.why_list(long))
        if not adding:
            QMessageBox.information(
                self, "Add All",
                "Nothing to add." + ("\n\n" + "\n\n".join(notes) if notes else ""))
            return
        if not self.server.is_connected:
            self.server._log(tell_not_connected(self, "Add All"))
            return
        if not self._feed_time_ok(len(adding), "Add All"):
            return
        reply = QMessageBox.question(
            self, "Add All",
            f"Add {len(adding)} map{'s' if len(adding) != 1 else ''} to the end "
            "of the rotation?" + ("\n\n" + "\n\n".join(notes) if notes else ""),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        if long:
            self.server._log(f"[MISSIONS] Add All left out: {map_names.why_list(long)}")
        play_count = 1 if count == "1x" else 2
        entries = [{"file": f, "count": play_count} for f in adding]
        self._run_feed(
            entries, f"adding {len(entries)} maps", replace=False,
            on_complete=lambda: self.server._log(
                f"Add All: {len(entries)} maps added to the rotation."),
        )

    def _rotation_context_menu(self, pos):
        """Right-click context menu for Mission Cycle table."""
        row = self.rotation_table.indexAt(pos).row()
        if row < 0:
            row = self.rotation_table.currentRow()
        if row < 0 or row >= len(self._rotation_maps):
            return

        # Capture the authoritative queue identity. A filename is not unique:
        # retail can queue the same mission more than once.
        mission = self._mission_entry_at(row)
        if mission is None:
            self.server._log(
                "Cannot open mission actions: row has no queue identity"
            )
            when_connected(self.server, self.server.refresh_missions, self, "Map list")
            return
        filename = mission.filename
        name = self._parse_mission_name(filename)
        menu = QMenu(self)

        run_action = menu.addAction(f"Run {name} Now")
        run_action.triggered.connect(
            lambda checked=False, m=mission: self._switch_to_mission(m)
        )

        setnext_action = menu.addAction("Set as Next Mission")
        setnext_action.triggered.connect(
            lambda checked=False, m=mission: self._queue_mission(m)
        )

        menu.addSeparator()

        # x1 / x2 (play twice, swapping sides) without remove + re-add.
        once_action = menu.addAction("Play Once (x1)")
        twice_action = menu.addAction("Play Twice, Swap Sides (x2)")
        once_action.setCheckable(True)
        twice_action.setCheckable(True)
        once_action.setChecked(not mission.double_time)
        twice_action.setChecked(mission.double_time)
        if mission.is_current:
            # Untested what a change does to the half being played now.
            for action in (once_action, twice_action):
                action.setEnabled(False)
                action.setToolTip("Change it once this map has finished")
            once_action.setText("Play Once (x1) - not on the running map")
            twice_action.setText(
                "Play Twice, Swap Sides (x2) - not on the running map"
            )
        else:
            once_action.triggered.connect(
                lambda checked=False, m=mission: self._set_side_switch(m, False)
            )
            twice_action.triggered.connect(
                lambda checked=False, m=mission: self._set_side_switch(m, True)
            )
        menu.setToolTipsVisible(True)

        menu.addSeparator()

        remove_action = menu.addAction("Remove from Rotation")
        remove_action.triggered.connect(
            lambda checked=False, m=mission: self._remove_mission(m)
        )

        menu.exec(self.rotation_table.mapToGlobal(pos))

    def _mission_entry_at(self, row):
        """Return the identity attached to a rendered queue row."""
        if 0 <= row < len(self._rotation_entries):
            return self._rotation_entries[row]
        return None

    @staticmethod
    def _resolve_unique_mission_entry(entries, filename):
        """Resolve filename compatibility input without choosing a duplicate."""
        matches = [
            mission
            for mission in entries
            if mission.filename.casefold() == filename.casefold()
        ]
        if len(matches) > 1:
            raise ValueError(
                f"mission filename {filename!r} is ambiguous; "
                "select a specific queue row"
            )
        return matches[0] if matches else None

    def _find_unique_mission_entry(self, filename):
        """Resolve legacy filename input only when it names one occurrence."""
        if not getattr(self, "server", None):
            return None
        try:
            return self._resolve_unique_mission_entry(
                self.server.mission_entries, filename
            )
        except ValueError as error:
            self.server._log(
                f"Cannot target {filename}: {error}"
            )
            return None

    def _switch_to_mission(self, mission):
        """Run one identity-bearing queue occurrence now."""
        name = mission.filename
        submit_admin(
            self,
            lambda: self.server.switch_mission(mission),
            lambda _result: self.server._log(
                f"Running map: {name} "
                f"(server index {mission.queue_index})"
            ),
            f"Switch to mission {name}",
        )

    def _switch_to_map(self, row):
        """Run this map now - queue it and trigger cycle."""
        if 0 <= row < len(self._rotation_maps):
            mission = self._mission_entry_at(row)
            if mission is None:
                self.server._log(
                    "Cannot run selected map: mission row has no identity"
                )
                when_connected(self.server, self.server.refresh_missions, self, "Run Now")
                return
            self._switch_to_mission(mission)

    def _queue_mission(self, mission):
        """Queue one identity-bearing occurrence as the next mission."""
        name = mission.filename

        def queued(_result):
            self.server._log(
                f"Next mission set to: {name} "
                f"(server index {mission.queue_index})"
            )
            # 13 #8: the end-of-match vote leaves the owner's pick alone.
            map_tab = getattr(self.server, '_map_voting_tab', None)
            if map_tab is not None and hasattr(map_tab, 'note_hand_queued'):
                map_tab.note_hand_queued(name, "The owner")

        submit_admin(
            self,
            lambda: self.server.set_next_mission(
                mission, add_if_missing=False
            ),
            queued,
            f"Queue mission {name} as next",
        )

    def _run_selected_map(self):
        """Run This Map button - switch to the selected map now."""
        row = self.rotation_table.currentRow()
        # 05 A13: only a highlighted row (as Remove already tested).
        if row >= 0 and self.rotation_table.selectionModel().hasSelection():
            self._switch_to_map(row)

    def _set_next_mission(self, row):
        """Set Next Mission - queue map without cycling."""
        if 0 <= row < len(self._rotation_maps):
            mission = self._mission_entry_at(row)
            if mission is None:
                self.server._log(
                    "Cannot queue selected map: mission row has no identity"
                )
                when_connected(self.server, self.server.refresh_missions, self, "Queue Next")
                return
            self._queue_mission(mission)

    def _set_side_switch(self, mission, switch_sides):
        """Change one queued map between x1 and x2 in place."""
        if self._feed_busy("Play Once / Twice"):
            return
        name = mission.filename
        if bool(mission.double_time) == bool(switch_sides):
            return
        label = "x2 (swap sides)" if switch_sides else "x1"
        shared = sum(
            1
            for item in self.server.mission_entries
            if item.filename.casefold() == name.casefold()
        )
        note = (
            f" (all {shared} entries of this map change: the server keeps "
            "one setting per map)"
            if shared > 1
            else ""
        )
        submit_admin(
            self,
            lambda: self.server.set_mission_side_switch(mission, switch_sides),
            lambda _result: self.server._log(
                f"Set {name} to {label}{note}"
            ),
            f"Set {name} to {label}",
        )

    def _remove_from_rotation_at(self, row):
        """Remove a specific map by row index."""
        if row >= len(self._rotation_maps):
            return
        mission = self._mission_entry_at(row)
        if mission is None:
            self.server._log(
                "Cannot remove selected map: mission row has no identity"
            )
            when_connected(self.server, self.server.refresh_missions, self, "Remove")
            return
        self._remove_mission(mission)

    def _remove_mission(self, mission):
        """Remove one identity-bearing queue occurrence."""
        if self._feed_busy("Remove"):
            return
        name = mission.filename
        submit_admin(
            self,
            lambda: self.server.remove_mission(mission),
            lambda _result: self.server._log(f"Removed {name} from rotation"),
            f"Remove mission {name}",
        )

    def _remove_from_rotation(self):
        """Remove selected map from rotation (button click)."""
        row = self.rotation_table.currentRow()
        if row >= 0 and self.rotation_table.selectionModel().hasSelection():
            self._remove_from_rotation_at(row)

    def _switch_to_map_by_name(self, filename):
        """Run a legacy filename only when it names one queue occurrence."""
        mission = self._find_unique_mission_entry(filename)
        if mission is not None:
            self._switch_to_mission(mission)

    def _set_next_mission_by_name(self, filename):
        """Queue a legacy filename only when it names one occurrence."""
        mission = self._find_unique_mission_entry(filename)
        if mission is not None:
            self._queue_mission(mission)

    def _remove_from_rotation_by_name(self, filename):
        """Remove a legacy filename only when it names one occurrence."""
        mission = self._find_unique_mission_entry(filename)
        if mission is not None:
            self._remove_mission(mission)

    def _clear_rotation(self):
        if self._feed_busy("Clear Rotation"):
            return
        reply = QMessageBox.question(
            self, "Clear Rotation",
            "Remove all maps from the server's rotation?\n\n"
            "The map being played stays in the list until the next map "
            "starts. The list as it is now is kept as the saved list "
            f"'{self.BACKUP_LIST}' (Load it to put it back).",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._run_feed(
                [], "clearing the rotation", replace=True,
                on_complete=lambda: self.server._log(
                    "Cleared mission rotation"
                ),
            )

    # ---- No MISSION CLEAR while a map plays (Dale, 2026-11-28) ----
    # In game, MISSION CLEAR frees the server's map queue
    # (MissionList_FreeBuffer @0x4FC480). The next MISSION ADD builds a new
    # one with the "playing" cursor at -1 (MissionRotation_Alloc @0x501960)
    # and no admin command repairs that. At the next map change
    # MissionList_GetCurrentEntry @0x4FC540 has no cursor < 0 test: it reads
    # the next-map word as a one-shot flag and slides the whole list down
    # one. The first map is removed, the last map is lost, the one before it
    # shows twice, the old second map plays (and is marked next as well, so
    # it repeats) and the chosen next map is thrown away (OpenNova
    # novaworld-net-re.md 5.70.1, "Retail defects in the list ops"). Dale's
    # server, 28 Nov: 18:04, 20:20 and 21:34, each the first map change
    # after a Replace. So the list is emptied with MISSION REMOVE instead,
    # every row but the map being played: the cursor stays on a real row.
    # That row is taken off once the server has moved on to another map.

    def _kept_rows(self, entries=None):
        """How many rows at the top of the server's list are old rows of
        the map being played, kept there by _empty_cycle (0 when none).
        They are not part of the list the admin loaded: Save and Edit Order
        leave them out."""
        left = self._leftover
        if left is None:
            return 0
        if entries is None:
            entries = self.server.mission_entries
        top = sorted(entries, key=lambda m: m.queue_index)[:left["rows"]]
        if len(top) < left["rows"] or any(
            m.filename.casefold() != left["file"] for m in top
        ):
            return 0
        return left["rows"]

    def _empty_cycle(self, label, on_done, on_failure, budget=None,
                     keep_top=0):
        """Empty the server's cycle before ``label`` and keep the map being
        played (its row, or rows when it is in the list more than once).
        ``on_done()`` when only that is left, ``on_failure(message)`` when
        the server refuses or the map changes part way."""
        entries = sorted(
            self.server.mission_entries, key=lambda m: m.queue_index
        )
        context = f"Clear rotation before {label}"
        if budget is None:
            # A second Replace on the same map: the server's place is on the
            # rows kept last time, so only those stay (the loaded list's own
            # copy of the map is marked as playing too, and goes).
            keep_top = self._kept_rows(entries)
            if not all(m.is_current for m in entries[:keep_top]):
                keep_top = 0   # the server has moved on: plain rows now
            self._leftover = None
            budget = len(entries)
            if not entries:
                on_done()
                return
            if not any(m.is_current for m in entries):
                # The server has lost its place already (a list cleared by
                # an older WolfRAT): nothing to keep, and the feed sets the
                # first map as next afterwards, which puts it right.
                self.server._log(
                    "No map in the server's list is marked as being played, "
                    "so the list is cleared in one go."
                )
                submit_admin(
                    self,
                    lambda: self.server.clear_missions(),
                    lambda _result: on_done(),
                    context,
                    on_failure=on_failure,
                )
                return
        if keep_top:
            playing, others = entries[:keep_top], entries[keep_top:]
            if len(playing) < keep_top or not all(
                m.is_current for m in playing
            ):
                playing = []
        else:
            playing = [m for m in entries if m.is_current]
            others = [m for m in entries if not m.is_current]
        if not playing:
            message = (
                "the map changed while the old list was being taken off"
            )
            self.server._log(f"{context} stopped: {message}.")
            on_failure(message)
            return
        if not others:
            name = playing[0].filename
            self._leftover = {
                "file": name.casefold(), "name": name,
                "rows": len(playing), "after": None, "tries": 0,
            }
            self.server._log(
                f"The old list is off the server. {name} is being played, "
                "so it stays at the top until the next map starts."
            )
            on_done()
            return
        if budget <= 0:
            message = "the server's list kept changing"
            self.server._log(f"{context} stopped: {message}.")
            on_failure(message)
            return
        target = others[-1]  # highest row first: the rows below keep their numbers
        submit_admin(
            self,
            lambda: self.server.remove_mission(target),
            lambda _result: self._empty_cycle(
                label, on_done, on_failure, budget - 1, keep_top
            ),
            context,
            on_failure=on_failure,
        )

    def _leftover_settle(self):
        """A feed ended: remember the list as it stands, so the kept row is
        only taken off a list that still starts the way this one does."""
        left = self._leftover
        if left is not None:
            left["after"] = tuple(
                m.filename.casefold()
                for m in sorted(
                    self.server.mission_entries, key=lambda m: m.queue_index
                )
            )
        self._store_leftover()

    def _take_off_leftover(self, entries):
        """Each time the server's list arrives: once the server has moved on
        to another map, remove the row kept by _empty_cycle."""
        left = self._leftover
        if left is None or self._feed is not None or self._leftover_busy:
            return
        entries = sorted(entries, key=lambda m: m.queue_index)
        if not entries or left["after"] is None:
            return  # between maps, or the feed has not settled yet
        names = tuple(m.filename.casefold() for m in entries)
        after = left["after"]
        if names[:len(after)] != after or names[0] != left["file"]:
            # Somebody changed the list (or it is another server's list):
            # leave it alone, the row can be removed by hand.
            self._leftover = None
            self._store_leftover()
            return
        first = entries[0]
        if first.is_current or first.is_next:
            return  # still being played, or picked as the next map
        if not any(m.is_current for m in entries):
            return
        if manual_mode.quiet():
            return

        def removed(_result):
            self._leftover_busy = False
            current = self._leftover
            if current is not left:
                return
            self.server._log(
                f"{left['name']} has finished: its old row is off the list."
            )
            left["rows"] -= 1
            left["after"] = after[1:]
            if left["rows"] <= 0:
                self._leftover = None
            self._store_leftover()

        def failed(_message):
            self._leftover_busy = False
            left["tries"] += 1
            if left["tries"] >= 3 and self._leftover is left:
                self._leftover = None
                self._store_leftover()

        self._leftover_busy = True
        submit_admin(
            self,
            lambda: self.server.remove_mission(first),
            removed,
            f"Remove the finished map {left['name']}",
            on_failure=failed,
            automatic=True,
        )

    def _pin_first_map_next(self):
        """A feed went into a list with no playing map marked (the server
        has lost its place). Next map = the first row is the one choice the
        server gets right from there, and it finds its place again."""
        entries = sorted(
            self.server.mission_entries, key=lambda m: m.queue_index
        )
        if not entries or any(m.is_current for m in entries):
            return
        first = entries[0]
        setter = getattr(self.server, "set_next_mission", None)
        if setter is None:
            return
        submit_admin(
            self,
            lambda: setter(first, add_if_missing=False),
            lambda _result: self.server._log(
                f"Next map set to the first one in the list ({first.filename})"
                ". Let that map start before picking another one: the "
                "server has no playing map marked until then."
            ),
            "Set the first map as next",
        )

    # ---- One feed at a time (SgtMudd, 2026-11-21) ----
    # A feed is a run of MISSION ADDs: Load Preset or Edit Order / Shuffle.
    # His log shows him pressing Clear while a Load was still adding (20 Nov
    # 20:31:44, map 42 of 219): Clear wiped the maps already added, the feed
    # carried on into the empty list, and 177 of 219 were left. So while a
    # feed runs, everything that changes or saves the list waits for it.

    @property
    def _feed_active(self):
        return self._feed is not None

    def _feed_busy_text(self):
        """Why the map list can't be changed right now (a feed is still
        running), or None."""
        feed = self._feed
        if feed is None:
            return None
        if feed.get("waiting"):
            return (
                f"WolfRAT is about to put maps on the server ({feed['label']}: "
                "waiting for an answer on the PC)."
            )
        return (
            f"WolfRAT is still putting maps on the server ({feed['label']}: "
            f"{feed['done']} of {feed['total']} done)."
        )

    def _reserve_feed(self, label):
        """05 A3: take the feed lock the moment Load is pressed, before the
        round trip and the boxes, so a second Load, the phone's load or an
        Edit Order can't start in between. Released by _release_feed (when
        nothing was loaded) or taken over by _run_feed(token=...)."""
        token = {"label": label, "done": 0, "total": 0, "waiting": True}
        self._feed = token
        self._feed_changed()
        return token

    def _release_feed(self, token):
        if token is not None and self._feed is token:
            self._feed = None
            self._feed_changed()

    def _backup_cycle(self):
        """05 A4: keep the cycle as it is now as the saved list
        '_before last change' (old row of the playing map left out), so a
        Replace / Edit Order / Clear that goes wrong, or that the owner
        regrets, is one Load away from undone."""
        entries = sorted(self.server.mission_entries, key=lambda m: m.queue_index)
        entries = entries[self._kept_rows(entries):]
        if not entries:
            return
        self._presets[self.BACKUP_LIST] = [
            {"file": m.filename, "count": 2 if m.double_time else 1} for m in entries
        ]
        saved = self._save_presets()
        if self.preset_combo.findText(self.BACKUP_LIST) < 0:
            self.preset_combo.addItem(self.BACKUP_LIST)
        if saved is False:
            self.server._log(
                f"[MISSIONS] Could not save the old cycle as '{self.BACKUP_LIST}' "
                "(the lists file could not be written); it is kept until WolfRAT closes.")
        else:
            self.server._log(
                f"The cycle as it was ({len(entries)} maps) is kept as the saved "
                f"list '{self.BACKUP_LIST}': Load it to put it back.")

    def _feed_busy(self, title):
        """True, after telling the admin, while a feed is still running."""
        text = self._feed_busy_text()
        if text is None:
            return False
        QMessageBox.information(
            self, title,
            f"{text}\n\nWait until it has finished, then try again.",
        )
        return True

    def _feed_changed(self):
        """A feed started, moved on or ended: tell whoever shows it."""
        callback = self.on_feed_changed
        if callback is not None:
            try:
                callback()
            except Exception:
                pass

    # A map change stalls the server for ~15 s (Dale's own log: WolfRAT's
    # commands time out 15-16 s after each map load), long enough to time
    # out a feed and drop the connection: SgtMudd's load of 219 stopped at
    # 205 that way (15 Nov 02:48). So a big list waits for a fresh map when
    # the clock says this one is nearly over (Dale, 2026-11-21).
    FEED_SECONDS_PER_MAP = 0.4   # his server: 219 maps in 44 s, so x2 to spare
    FEED_SAFETY_SECONDS = 60     # minutes arrive whole and up to a minute old

    def _feed_time_problem(self, count, removing=0):
        """Why ``count`` maps can't go on the server right now (the map ends
        too soon), or None. Unknown time (co-op) is allowed. ``removing`` =
        rows that come off one by one first (a Replace)."""
        try:
            minutes = self.minutes_left()
        except Exception:
            minutes = None
        if minutes is None:
            return None
        needed = 10 + self.FEED_SECONDS_PER_MAP * (count + removing)
        if minutes * 60 >= needed + self.FEED_SAFETY_SECONDS:
            return None
        left = "less than a minute" if minutes < 1 else (
            "about 1 minute" if minutes == 1 else f"about {minutes} minutes"
        )
        took = max(1, round(needed / 60))
        return (
            f"There is {left} left on this map. Putting {count} maps on the "
            f"server takes up to {took} minute{'s' if took != 1 else ''}, "
            "and a map change in the middle would cut it off.\n\n"
            "Wait until the next map has started, then try again."
        )

    def _feed_time_ok(self, count, title, removing=0):
        """False, after telling the admin, when the map ends too soon for
        ``count`` maps to go on the server. Unknown time (co-op) is allowed."""
        problem = self._feed_time_problem(count, removing)
        if problem is None:
            return True
        QMessageBox.information(self, title, problem)
        return False

    def _run_feed(self, entries, label, *, replace, on_complete=None,
                  report=None, on_stopped=None, token=None):
        """Put ``entries`` on the server in order (Load Preset, Edit Order);
        the old list comes off first when ``replace`` (see _empty_cycle: no
        MISSION CLEAR while a map plays). Holds the feed lock (``_feed``)
        until it ends, whether it finishes, the emptying fails or the
        connection drops.

        ``report(failed, disconnected)`` hears about the maps that did not
        go on instead of the box on the PC, and ``on_stopped(message)`` runs
        when the feed ends early (the phone page's loads: nobody is at the
        PC to press OK)."""
        entries = list(entries)
        if self._feed is not None and self._feed is not token:
            # 05 A3: the lock is tested where the load really starts (a box
            # or the order editor was open while another load began).
            busy = self._feed_busy_text()
            self.server._log(f"{label}: not started. {busy}")
            if report is None and on_stopped is None:
                QMessageBox.information(
                    self, "Map list busy",
                    f"{busy}\n\nNothing was changed. Wait until it has "
                    "finished, then try again.")
            return False
        if getattr(self, "_rescan_running", False):
            # 05 (suspected list): a Rescan renumbers the server's map list
            # under a load; Rescan already waits for a load, now the other way.
            busy = "Rescan Maps is still running (a few seconds)."
            self.server._log(f"{label}: not started. {busy}")
            if report is None and on_stopped is None:
                QMessageBox.information(self, "Map list busy",
                                        f"{busy}\n\nNothing was changed. Try again in a moment.")
            return False
        state = {"label": label, "done": 0, "total": len(entries)}
        self._feed = state
        self._feed_report = report
        if replace:
            self._backup_cycle()
        # No playing map marked in a list that has maps: the server has lost
        # its place (see _empty_cycle), and the feed ends by putting it right.
        on_server = self.server.mission_entries
        pin_first = bool(on_server) and not any(
            m.is_current for m in on_server
        )
        self._feed_changed()

        def finished():
            if self._feed is state:
                self._feed = None
                self._feed_report = None
            self._leftover_settle()
            if pin_first:
                self._pin_first_map_next()
            if on_complete is not None:
                on_complete()
            self._feed_changed()

        def stopped(message=None):
            if self._feed is state:
                self._feed = None
            if message is not None:
                # The emptying failed: nothing more comes. (A lost connection
                # stops with no message and reports the maps right after.)
                self._feed_report = None
            self._leftover_settle()
            if on_stopped is not None:
                on_stopped(message)
            elif message is not None and replace:
                # 05 A4: a Replace / Edit Order / Clear cut off while the old
                # rows came off used to leave a part list with no box.
                left = len(self.server.mission_entries)
                QMessageBox.warning(
                    self, "Map list",
                    f"Putting the new list on the server stopped part way "
                    f"({message}).\n\nThe server's Mission Cycle now holds "
                    f"{left} map{'s' if left != 1 else ''}. Your old cycle is kept "
                    f"as the saved list '{self.BACKUP_LIST}': pick it next to "
                    "Preset and press Load (Replace) to put it back.")
            self._feed_changed()

        def start(_result=None):
            feed = entries
            left = self._leftover
            if (
                replace and left is not None and feed
                and str(self._preset_entry_file(feed[0])).casefold()
                == left["file"]
            ):
                # The new list starts with the map being played: the row
                # that was kept is that entry (adding it again would play
                # the same map twice in a row).
                feed = feed[1:]
                left["rows"] -= 1
                if left["rows"] <= 0:
                    self._leftover = None
                self._store_leftover()
                state["total"] = len(feed)
            try:
                self._add_missions_in_sequence(
                    feed, on_complete=finished, on_stopped=stopped
                )
            except Exception as error:
                self.server._log(f"{label} stopped: {error}")
                stopped(str(error))

        if not replace:
            start()
            return True
        self._empty_cycle(label, start, stopped)
        return True

    # ---- Edit Order / Shuffle (SgtMudd, 2026-11-21) ----
    # Retail has no reorder verb (novaworld-net-re.md 5.70.8), so a new order
    # goes on the server as MISSION CLEAR, then every map added back in order
    # through _run_feed (the feed Load Preset uses).

    def _order_entries(self):
        """The server's Mission Cycle, in queue order, for the order editor."""
        missions = sorted(
            self.server.mission_entries, key=lambda m: m.queue_index
        )
        missions = missions[self._kept_rows(missions):]
        return [
            OrderEntry(
                filename=m.filename,
                title=self._find_display_name(m.filename),
                double_time=bool(m.double_time),
                is_current=bool(m.is_current),
            )
            for m in missions
        ]

    @staticmethod
    def _same_maps(first, second):
        """True when both lists hold the same maps (any order), x1/x2 too."""
        from collections import Counter

        def key(entry):
            return (entry.filename.casefold(), entry.double_time)

        return Counter(map(key, first)) == Counter(map(key, second))

    def _run_order_dialog(self, entries):
        """The edited order on OK, None on Cancel (tests replace this)."""
        return MapOrderDialog.ask(
            entries, self, save_name=getattr(self, "_order_save_name", None)
        )

    @staticmethod
    def _preset_as_entries(preset):
        """A saved list as OrderEntry-like keys, for _same_maps."""
        entries = []
        for item in preset or []:
            if isinstance(item, dict):
                filename, count = item.get("file", ""), item.get("count", 1)
            else:
                filename, count = str(item), 1
            entries.append(OrderEntry(filename=filename, double_time=count == 2))
        return entries

    def _preset_holds(self, name, entries):
        """True when saved list ``name`` holds exactly these maps (any order)."""
        preset = self._presets.get(name)
        return isinstance(preset, list) and self._same_maps(
            self._preset_as_entries(preset), entries
        )

    def _order_source_preset(self, entries):
        """The saved list the Mission Cycle came from (Dale, 2026-11-25: "save
        it to the preset it came from"). That is a saved list holding exactly
        the cycle's maps, in any order: the one picked next to Preset first,
        then the one loaded last, then any other. None when no saved list
        matches."""
        picked = self.preset_combo.currentText()
        tried = []
        for name in (picked, getattr(self, "_cycle_preset", None)):
            if name and name != "(none)" and name not in tried:
                tried.append(name)
                if self._preset_holds(name, entries):
                    return name
        others = sorted(
            (n for n in self._presets if n not in tried),
            key=lambda n: (n.startswith("_"), n.casefold()),
        )
        for name in others:
            if self._preset_holds(name, entries):
                return name
        return None

    def _saved_list_names(self):
        """The saved lists, in the order the Preset drop-down shows them."""
        return [
            self.preset_combo.itemText(i)
            for i in range(self.preset_combo.count())
            if self.preset_combo.itemText(i) != "(none)"
        ]

    def _ask_preset_name(self, suggestion=""):
        """The name to save under, or None. A drop-down of the saved lists
        that can also be typed in (Dale, 2026-11-25: retyping '18 map
        longlist' every time to overwrite it felt like it wasn't editing that
        list). The list picked next to Preset is ready, so OK saves over it;
        with none picked the box starts empty, so nothing is overwritten by
        just pressing OK."""
        from PyQt6.QtWidgets import QInputDialog
        names = self._saved_list_names()
        if suggestion not in names:
            names.insert(0, suggestion or "")
        name, ok = QInputDialog.getItem(
            self, "Save Rotation",
            "Pick a saved list to save over it, or type a new name:",
            names, names.index(suggestion or ""), True,
        )
        return name.strip() if ok and name.strip() else None

    def _save_edited_order(self, name, order, before):
        """OK and Save: write the edited list to saved list ``name``.
        False when the admin backs out (then nothing is sent either)."""
        if name is None:
            picked = self.preset_combo.currentText()
            name = self._ask_preset_name("" if picked == "(none)" else picked)
            if name is None:
                return False
            old = self._presets.get(name)
            if isinstance(old, list) and not self._preset_holds(name, before):
                reply = QMessageBox.question(
                    self, "Save Rotation",
                    f"You already have a saved list called '{name}' "
                    f"({len(old)} maps), with different maps in it.\n\n"
                    f"Replace it with this list ({len(order)} maps)?",
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return False
        self._presets[name] = [entry.as_preset() for entry in order]
        saved = self._save_presets()
        if self.preset_combo.findText(name) < 0:
            self.preset_combo.addItem(name)
        self.preset_combo.setCurrentText(name)
        self._cycle_preset = name
        removed = len(before) - len(order)
        extra = f", {removed} map{'s' if removed != 1 else ''} deleted" if removed > 0 else ""
        self._said_saved(saved, f"Saved the new list as '{name}' ({len(order)} maps{extra}).")
        return True

    def _open_order_editor(self):
        """Edit Order / Shuffle button."""
        if not self.server.is_connected:
            QMessageBox.information(
                self, "Edit Order", "Connect to a server first."
            )
            return
        if self._feed_busy("Edit Order"):
            return
        before = self._order_entries()
        if not before:
            QMessageBox.information(
                self, "Edit Order",
                "The Mission Cycle is empty: add some maps first.",
            )
            return
        if not self._feed_time_ok(len(before), "Edit Order"):
            return
        self._order_save_name = self._order_source_preset(before)
        order = self._run_order_dialog(before)
        if order is None:
            return
        # 05 A3: a phone load may have started while the editor was open.
        if self._feed_busy("Edit Order"):
            return
        save = bool(getattr(order, "save", False))
        if list(order) == before:
            if save:  # the server has it already; only the saved list changes
                self._save_edited_order(self._order_save_name, order, before)
            self.server._log("Map order unchanged; nothing sent to the server.")
            return
        if not order:
            return  # the editor never empties the list; Clear does that
        long = map_names.long_names(entry.filename for entry in order)
        if long:
            # 05 A1: a game.cfg row too long for the server is not added back.
            reply = QMessageBox.question(
                self, "Edit Order",
                map_names.why_list(long) + "\n\nPut the rest on the server "
                "in your order, without them?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            kept = [entry for entry in order if not map_names.too_long(entry.filename)]
            if not kept:
                return
            order = kept   # ``save`` was read above
        if not self._feed_time_ok(
            len(order), "Edit Order", removing=len(before)
        ):
            return  # the map ran down while the editor was open
        if not self._same_maps(before, self._order_entries()):
            reply = QMessageBox.question(
                self, "Edit Order",
                "The server's map list changed while the editor was open "
                "(a map was added or removed, or x1/x2 changed).\n\n"
                "Put your order on the server anyway? Changes made since "
                "you opened the editor will be lost.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        if save and not self._save_edited_order(
            self._order_save_name, order, before
        ):
            return
        self._apply_order(order)

    def _apply_order(self, order):
        """Clear the server's cycle and add the maps back in ``order``."""
        maps = [entry.as_preset() for entry in order]
        self.server._log(
            f"Putting the new map order on the server ({len(maps)} maps)..."
        )
        self._run_feed(
            maps, "the new map order", replace=True,
            on_complete=lambda: self.server._log(
                f"New map order is on the server: {len(maps)} maps."
            ),
        )

    def _set_next_map(self):
        """Set Next Mission button - queue selected map without cycling."""
        row = self.rotation_table.currentRow()
        if (0 <= row < len(self._rotation_maps)
                and self.rotation_table.selectionModel().hasSelection()):
            self._set_next_mission(row)

    def _confirm_overwrite(self, name, old_count, new_count):
        """Ask before a save changes which maps a saved list holds."""
        reply = QMessageBox.question(
            self, "Save Rotation",
            f"'{name}' already holds {old_count} maps, not the same ones as "
            f"the Mission Cycle ({new_count} maps now).\n\nReplace the saved "
            f"list with these {new_count} maps?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _save_preset(self):
        # Saving mid-feed stores a half-loaded list: that is how SgtMudd's
        # 221-map '1-coop' became 175 maps. Save stores the table as it is.
        if self._feed_busy("Save Rotation"):
            return
        try:
            picked = self.preset_combo.currentText()
            name = self._ask_preset_name("" if picked == "(none)" else picked)
            if name:
                # Read filename + play count from the table. The old row of
                # the map being played (kept at the top by a Replace until
                # the next map starts) is not part of the list.
                maps = []
                kept = self._kept_rows()
                if kept:
                    self.server._log(
                        f"Left out of '{name}': the old row of "
                        f"{self._leftover['name']} at the top (it comes off "
                        "the list when the next map starts)."
                    )
                for row in range(kept, self.rotation_table.rowCount()):
                    file_item = self.rotation_table.item(row, 2)
                    r_item = self.rotation_table.item(row, 1)
                    if file_item:
                        filename = file_item.text()
                        count = int(r_item.text()) if r_item else 1
                        maps.append({"file": filename, "count": count})
                old = self._presets.get(name)
                # 05 A9: the same-maps test Edit Order's save uses (a list
                # of the same length with other maps used to pass unasked).
                if (
                    isinstance(old, list)
                    and not self._same_maps(
                        self._preset_as_entries(old),
                        self._preset_as_entries(maps))
                    and not self._confirm_overwrite(name, len(old), len(maps))
                ):
                    self.server._log(f"Kept the saved '{name}' ({len(old)} maps).")
                    return
                self._presets[name] = maps
                saved = self._save_presets()
                if self.preset_combo.findText(name) < 0:
                    self.preset_combo.addItem(name)
                self.preset_combo.setCurrentText(name)
                self._said_saved(saved, f"Saved the list '{name}' ({len(maps)} maps).")
        except Exception as e:
            self.server._log(f"Save preset error: {e}")

    def _said_saved(self, saved, line):
        """Log ``line`` only when the lists file was really written: a save
        that fails says so instead (core-files: _save_presets returns False
        and has logged why)."""
        if saved is False:
            text = ("WolfRAT could not write its saved map lists file "
                    "(wolfrat_rotations.json), so this change is NOT saved "
                    "and will be gone after a restart. The log says why.")
            self.server._log(f"[MISSIONS] {text}")
            QMessageBox.warning(self, "Saved map lists", text)
            return False
        self.server._log(line)
        return True

    def _picked_saved_list(self, title):
        name = self.preset_combo.currentText()
        if name == "(none)" or name not in self._presets:
            QMessageBox.information(self, title, "Pick a saved list next to Preset first.")
            return None
        return name

    def _rename_preset(self):
        """Rename the saved list picked next to Preset (05 A16)."""
        if self._feed_busy("Rename List"):
            return
        old = self._picked_saved_list("Rename List")
        if old is None:
            return
        from PyQt6.QtWidgets import QInputDialog
        new, ok = QInputDialog.getText(
            self, "Rename List", f"New name for '{old}':", text=old)
        new = (new or "").strip()
        if not ok or not new or new == old:
            return
        if new == "(none)":
            QMessageBox.information(self, "Rename List", "Pick another name.")
            return
        if new in self._presets:
            QMessageBox.information(
                self, "Rename List",
                f"There is already a saved list called '{new}'. Delete it "
                "first, or pick another name.")
            return
        # Keep the drop-down's order: the renamed list takes the old place.
        self._presets = {(new if key == old else key): value
                         for key, value in self._presets.items()}
        if getattr(self, "_cycle_preset", None) == old:
            self._cycle_preset = new
        saved = self._save_presets()
        index = self.preset_combo.findText(old)
        if index >= 0:
            self.preset_combo.setItemText(index, new)
        self.preset_combo.setCurrentText(new)
        self._said_saved(saved, f"Renamed the saved list '{old}' to '{new}'.")

    def _delete_preset(self):
        """Delete the saved list picked next to Preset (05 A16)."""
        if self._feed_busy("Delete List"):
            return
        name = self._picked_saved_list("Delete List")
        if name is None:
            return
        count = len(self._presets.get(name) or [])
        reply = QMessageBox.question(
            self, "Delete List",
            f"Delete the saved list '{name}' ({count} maps)?\n\nThe server's "
            "rotation is not touched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._presets.pop(name, None)
        if getattr(self, "_cycle_preset", None) == name:
            self._cycle_preset = None
        saved = self._save_presets()
        index = self.preset_combo.findText(name)
        if index >= 0:
            self.preset_combo.removeItem(index)
        self.preset_combo.setCurrentText("(none)")
        self._said_saved(saved, f"Deleted the saved list '{name}'.")

    # ---- Import from the old WolfRAT (Dale, 2026-11-21) ----
    # Most admins still keep their rotations in the original WolfRAT. Its
    # list files (<title>[FILENAME]<file>[ROUNDS]<n>) become saved lists
    # here; map_list_import reads them. Importing never touches the server.

    def _choose_import_files(self):
        """The files picked to import (tests replace this)."""
        from PyQt6.QtWidgets import QFileDialog
        paths, _filter = QFileDialog.getOpenFileNames(
            self, "Import map lists from the old WolfRAT", "",
            "Map lists (*.txt *.lst *.mis *.ini);;All files (*)",
        )
        return paths

    def _confirm_import_overwrite(self, name, old_count, new_count):
        """Replace a saved list with an imported one of the same name?"""
        reply = QMessageBox.question(
            self, "Import",
            f"You already have a saved list called '{name}' ({old_count} "
            f"maps). Replace it with the imported one ({new_count} maps)?"
            f"\n\nNo keeps it and saves the import as '{name} (imported)'.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _free_preset_name(self, base):
        name, number = base, 2
        while name in self._presets:
            name = f"{base} {number}"
            number += 1
        return name

    def _import_old_lists(self):
        """Import Old WolfRAT List button."""
        paths = self._choose_import_files()
        if not paths:
            return
        server_files = [
            mission.filename for mission in self.server.available_mission_entries
        ]
        reports, last_name = [], None
        for path in paths:
            label = os.path.basename(path)
            try:
                imported = map_list_import.parse_map_list(
                    map_list_import.read_text(path), map_list_import.list_name(path)
                )
            except OSError as error:
                reports.append(f"{label}: could not read it ({error}).")
                continue
            if not imported.maps:
                reports.append(f"{label}: no maps found in it.")
                continue
            name = imported.name
            old = self._presets.get(name)
            if old == imported.maps:
                reports.append(f"'{name}' is already saved exactly like that.")
                last_name = name
                continue
            if isinstance(old, list) and not self._confirm_import_overwrite(
                name, len(old), len(imported.maps)
            ):
                name = self._free_preset_name(f"{name} (imported)")
            self._presets[name] = imported.maps
            if self.preset_combo.findText(name) < 0:
                self.preset_combo.addItem(name)
            last_name = name
            reports.append(self._import_report(name, imported, server_files))
        self._save_presets()
        if last_name is not None:
            self.preset_combo.setCurrentText(last_name)
        for line in reports:
            self.server._log(f"[IMPORT] {line}")
        QMessageBox.information(
            self, "Import",
            "\n\n".join(reports)
            + "\n\nPick the list next to Preset and press Load to put it on "
            "the server (Replace clears the cycle first).",
        )

    @staticmethod
    def _import_report(name, imported, server_files):
        parts = [f"'{name}': {len(imported.maps)} maps"]
        if imported.x2:
            parts.append(f"{imported.x2} played twice (x2)")
        if imported.twice:
            parts.append(f"{imported.twice} listed more than once")
        text = ", ".join(parts) + "."
        if imported.left_out:
            shown = "; ".join(
                f"line {number}: {why}" for number, _line, why in imported.left_out[:5]
            )
            more = len(imported.left_out) - 5
            text += f" Left out {len(imported.left_out)} line(s): {shown}"
            text += f" (+{more} more)." if more > 0 else "."
        if server_files:
            missing = map_list_import.not_on_server(imported.maps, server_files)
            if missing:
                shown = ", ".join(missing[:8])
                more = f" and {len(missing) - 8} more" if len(missing) > 8 else ""
                text += (
                    f" Not on this server: {shown}{more} (Load will ask "
                    "about them)."
                )
        else:
            text += " Not checked against the server's maps (not connected yet)."
        return text

    @staticmethod
    def _preset_entry_file(entry):
        return entry["file"] if isinstance(entry, dict) else entry

    def _load_preset(self):
        if self._feed_busy("Load Preset"):
            return
        name = self.preset_combo.currentText()
        if name == "(none)" or name not in self._presets:
            return
        if not self.server.is_connected:
            QMessageBox.information(
                self, "Load Preset", "Connect to a server first."
            )
            return

        # 05 A3: the lock is taken now, before the round trip and the boxes
        # (a double click on Load used to start two loads).
        token = self._reserve_feed(f"loading '{name}'")

        def go(result):
            started = False
            try:
                started = self._check_preset_maps(name, result, token=token)
            finally:
                if not started:
                    self._release_feed(token)

        # A map taken out of the JO folder is gone from the server's list
        # after a restart but stays in the preset, and the server refuses it.
        # Read the list now so those maps are found before anything is added.
        try:
            submit_admin(
                self,
                lambda: self.server.refresh_available_maps(),
                go,
                "Read the server's map list before loading a preset",
                on_failure=lambda _message: go(None),
                policy=CompletionPolicy.ACCEPTED,
            )
        except Exception:
            self._release_feed(token)
            raise

    def _check_preset_maps(self, name, result, token=None):
        """True when the load started (it then holds the feed lock)."""
        if name not in self._presets:
            return False
        preset = self._presets[name]
        # 05 A1: names that would crash the server never go on it; they
        # stay in the saved list (the owner renames the files).
        long = map_names.long_names(self._preset_entry_file(e) for e in preset)
        if long:
            self.server._log(f"[MISSIONS] Load '{name}' leaves out: {map_names.why_list(long)}")
            QMessageBox.warning(
                self, "Load Preset",
                map_names.why_list(long) + "\n\nThey stay in the saved list; "
                "the other maps are loaded.")
            preset = [e for e in preset
                      if not map_names.too_long(self._preset_entry_file(e))]
            if not preset:
                return False
        available = getattr(result, "value", None)
        if not isinstance(available, tuple) or not available:
            available = self.server.available_mission_entries
        if not available:
            # An empty list means the server has not answered yet, not that
            # every map is gone: never offer to remove maps on that.
            QMessageBox.warning(
                self, "Load Preset",
                "WolfRAT has not received the server's map list yet, so it "
                "cannot check the preset.\n\nWait a few seconds and press "
                "Load again.",
            )
            return False

        on_server = {mission.filename.casefold() for mission in available}
        missing = []
        for entry in preset:
            filename = self._preset_entry_file(entry)
            if filename.casefold() not in on_server and filename not in missing:
                missing.append(filename)

        if not missing:
            # The old "Add to current rotation? ... Click Clear at the bottom
            # right to remove it" box sent SgtMudd to Clear mid-load. Replace
            # or add is asked in _start_preset_load instead.
            return self._start_preset_load(name, preset, token=token)

        choice = self._ask_about_missing_maps(name, missing)
        if choice is None:
            return False
        gone = {filename.casefold() for filename in missing}
        keep = [
            entry for entry in preset
            if self._preset_entry_file(entry).casefold() not in gone
        ]
        if choice == "remove":
            self._presets[name] = [
                entry for entry in self._presets[name]
                if self._preset_entry_file(entry).casefold() not in gone
            ]
            saved = self._save_presets()
            self._said_saved(
                saved,
                f"Removed from preset '{name}' (no longer on the server): "
                + ", ".join(missing)
            )
        else:
            self.server._log(
                f"Skipped in preset '{name}' (no longer on the server, kept "
                f"in the preset): " + ", ".join(missing)
            )
        if not keep:
            QMessageBox.information(
                self, "Load Preset",
                f"None of the maps in '{name}' are on the server, so there "
                f"is nothing to load.",
            )
            return False
        return self._start_preset_load(name, keep, token=token)

    def _ask_about_missing_maps(self, name, missing):
        """'skip', 'remove' or None (Cancel) for maps the server no longer has."""
        shown = missing[:20]
        lines = "\n".join(f"  • {filename}" for filename in shown)
        if len(missing) > len(shown):
            lines += f"\n  ...and {len(missing) - len(shown)} more"
        if len(missing) == 1:
            intro = (
                f"This map in preset '{name}' is no longer on the server "
                f"(its file has been taken out of the Joint Ops folder):"
            )
        else:
            intro = (
                f"These {len(missing)} maps in preset '{name}' are no longer "
                f"on the server (their files have been taken out of the "
                f"Joint Ops folder):"
            )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Maps missing from the server")
        box.setText(f"{intro}\n\n{lines}")
        box.setInformativeText(
            "Skip and load: add the other maps to the rotation and keep "
            "these in the preset (for maps that are only off for a while).\n\n"
            "Remove and load: take these out of the preset for good, then "
            "add the other maps to the rotation."
        )
        skip_button = box.addButton(
            "Skip and load", QMessageBox.ButtonRole.AcceptRole
        )
        remove_button = box.addButton(
            "Remove and load", QMessageBox.ButtonRole.AcceptRole
        )
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(skip_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is skip_button:
            return "skip"
        if clicked is remove_button:
            return "remove"
        return None

    def _ask_replace_or_add(self, name, count):
        """'replace', 'add' or None (Cancel), when the cycle is not empty."""
        current = len(self.server.mission_entries)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Load Preset")
        box.setText(
            f"Load '{name}' ({count} maps)? The server has {current} maps "
            "in its cycle now."
        )
        box.setInformativeText(
            "Replace: clear the cycle, then add this list. The map being "
            "played stays at the top until the next map starts.\n"
            "Add to the end: keep the maps that are there and add this "
            "list after them.\n\n"
            "Leave the map list alone until it has finished loading."
        )
        replace_button = box.addButton(
            "Replace", QMessageBox.ButtonRole.AcceptRole
        )
        add_button = box.addButton(
            "Add to the end", QMessageBox.ButtonRole.AcceptRole
        )
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(replace_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is replace_button:
            return "replace"
        if clicked is add_button:
            return "add"
        return None

    def _start_preset_load(self, name, preset, token=None):
        """True when the load started."""
        if not self._feed_time_ok(len(preset), "Load Preset"):
            return False
        replace = False
        if self.server.mission_entries:
            choice = self._ask_replace_or_add(name, len(preset))
            if choice is None:
                return False
            replace = choice == "replace"
        if replace and not self._feed_time_ok(
            len(preset), "Load Preset",
            removing=len(self.server.mission_entries),
        ):
            return False  # taking the old list off first needs time as well
        how = "replacing the cycle, " if replace else ""
        self.server._log(
            f"Loading preset '{name}' - {how}adding {len(preset)} maps..."
        )
        tail = "" if replace else " Remove unwanted maps manually."
        whole_cycle = replace or not self.server.mission_entries

        def loaded():
            if whole_cycle:
                self._cycle_preset = name  # Edit Order's OK and Save target
            self.server._log(f"Preset '{name}' loaded.{tail}")

        return self._run_feed(
            preset, f"loading '{name}'", replace=replace, on_complete=loaded,
            token=token,
        )

    # ---- Saved lists from the phone page (Dale, 2026-11-26) ----
    # The phone's Maps screen offers the saved lists in a drop-down with
    # "Add to the end" and "Clear and add". Same feed and the same checks as
    # Load above, but nothing here opens a box: nobody is at the PC.

    def phone_lists(self):
        """The saved lists for the phone's drop-down, in the Preset
        drop-down's order: [{"name", "maps", "missing"}]. "missing" counts
        the maps the server no longer has (None while its list is unread)."""
        available = (
            self.server.available_mission_entries
            if self.server.is_connected else None
        )
        on_server = (
            {mission.filename.casefold() for mission in available}
            if available else None
        )
        rows = []
        for name in self._saved_list_names():
            preset = self._presets.get(name)
            if not isinstance(preset, list):
                continue
            try:
                files = [str(self._preset_entry_file(entry)) for entry in preset]
            except Exception:
                continue
            missing = None if on_server is None else len(
                {f.casefold() for f in files if f.casefold() not in on_server}
            )
            rows.append({"name": name, "maps": len(files), "missing": missing})
        return rows

    def phone_load_list(self, name, replace, who="Web Admin"):
        """Put saved list ``name`` on the server for the phone page: after
        the cycle when ``replace`` is False, instead of it when True.

        Returns (started, text, status). Maps the server no longer has are
        left out and stay in the saved list (Load's "Skip and load"). How it
        went is kept in ``_phone_last`` for the page."""
        busy = self._feed_busy_text()
        if busy is not None:
            return False, f"{busy} Wait until it has finished, then try again.", 409
        preset = self._presets.get(name) if isinstance(name, str) else None
        if name == "(none)" or not isinstance(preset, list):
            return False, "That list is no longer saved in WolfRAT", 409
        if not self.server.is_connected:
            return False, "Not connected to the game server", 409
        available = self.server.available_mission_entries
        if not available:
            # Empty means the server has not answered yet, not that every
            # map is gone (as in _check_preset_maps).
            return (
                False,
                "WolfRAT has not received the server's map list yet - try "
                "again in a moment",
                409,
            )
        on_server = {mission.filename.casefold() for mission in available}
        keep, missing, long = [], [], []
        try:
            for entry in preset:
                filename = str(self._preset_entry_file(entry))
                if map_names.too_long(filename):
                    # 05 A1: would crash the server; stays in the saved list.
                    if filename not in long:
                        long.append(filename)
                elif filename.casefold() in on_server:
                    keep.append(entry)
                elif filename not in missing:
                    missing.append(filename)
        except Exception:
            return False, f"The saved list '{name}' cannot be read", 409
        if long:
            self.server._log(
                f"[MISSIONS] Phone load of '{name}' leaves out: {map_names.why_list(long)}")
        if not keep:
            if long and not missing:
                return (False, f"Every map in '{name}' has a file name over "
                        f"{map_names.MAX_FILE_NAME} characters (it would crash "
                        "the server)", 409)
            return False, f"None of the maps in '{name}' are on the server", 409
        current = len(self.server.mission_entries)
        replace = bool(replace) and current > 0   # nothing to clear when empty
        problem = self._feed_time_problem(
            len(keep), removing=current if replace else 0
        )
        if problem is not None:
            return False, " ".join(problem.split()), 409
        whole_cycle = replace or current == 0
        previous = self._phone_last or {}
        last = {
            "id": int(previous.get("id", 0)) + 1,
            "name": name,
            "mode": "replace" if replace else "add",
            "total": len(keep),
            "missing": list(missing),
            "too_long": list(long),
            "failed": [],
            "lost": False,
            "state": "running",
            "error": "",
            "who": who,
        }
        self._phone_last = last
        how = "replacing the cycle, " if replace else ""
        self.server._log(
            f"Loading preset '{name}' from the phone ({who}) - {how}adding "
            f"{len(keep)} maps..."
        )
        if missing:
            self.server._log(
                f"Skipped in preset '{name}' (no longer on the server, kept "
                f"in the preset): " + ", ".join(missing)
            )

        def report(failed, disconnected):
            last["failed"] = list(failed)
            last["lost"] = bool(disconnected)
            self._feed_changed()

        def loaded():
            if whole_cycle:
                self._cycle_preset = name  # Edit Order's OK and Save target
            last["state"] = "done"
            self.server._log(f"Preset '{name}' loaded from the phone.")

        def stopped(message=None):
            last["state"] = "stopped"
            last["error"] = str(message or "")

        if not self._run_feed(
            keep, f"loading '{name}'", replace=replace, on_complete=loaded,
            report=report, on_stopped=stopped,
        ):
            last["state"] = "stopped"
            busy = self._feed_busy_text() or (
                "Rescan Maps is still running." if getattr(self, "_rescan_running", False)
                else "The map list is busy.")
            return False, f"{busy} Wait until it has finished, then try again.", 409
        text = (
            f"Clearing the rotation and adding '{name}'" if replace
            else f"Adding '{name}' to the end of the rotation"
        )
        text += f": {len(keep)} map{'s' if len(keep) != 1 else ''}"
        if missing:
            text += f" ({len(missing)} left out, not on the server)"
        if long:
            text += (f" ({len(long)} left out: file name over "
                     f"{map_names.MAX_FILE_NAME} characters)")
        return True, text, None

    def _add_missions_in_sequence(
        self, entries, index=0, on_complete=None, failed=None, on_stopped=None
    ):
        """Add a preset serially; a map the server refuses is skipped and
        listed at the end, it does not stop the rest of the preset.
        ``on_stopped`` runs instead of ``on_complete`` when the connection
        is lost part way."""

        if failed is None:
            failed = []
        if index >= len(entries):
            if failed:
                self._report_failed_preset_adds(failed)
            if on_complete is not None:
                on_complete()
            return
        entry = entries[index]
        if isinstance(entry, dict):
            filename = entry["file"]
            play_count = entry.get("count", 1)
        else:
            filename = entry
            play_count = 1

        submit_admin(
            self,
            lambda: self._send_mission_add(filename, play_count),
            lambda _result: self._mission_added_in_sequence(
                entries, index, filename, on_complete, failed, on_stopped
            ),
            f"Add preset mission {filename}",
            on_failure=lambda message: self._mission_failed_in_sequence(
                entries, index, filename, on_complete, failed, message,
                on_stopped,
            ),
        )

    def _mission_added_in_sequence(
        self, entries, index, filename, on_complete, failed=None,
        on_stopped=None,
    ):
        self.server._log(f"  [{index + 1}/{len(entries)}] Added {filename}")
        if self._feed is not None:
            self._feed["done"] = index + 1
            self._feed_changed()
        self._add_missions_in_sequence(
            entries, index + 1, on_complete, failed, on_stopped
        )

    def _mission_failed_in_sequence(
        self, entries, index, filename, on_complete, failed, message,
        on_stopped=None,
    ):
        self.server._log(
            f"  [{index + 1}/{len(entries)}] Skipped {filename}: {message}"
        )
        if self._feed is not None:
            self._feed["done"] = index + 1
            self._feed_changed()
        failed.append(filename)
        if not self.server.is_connected:
            # Connection gone: the rest would only fail the same way.
            failed.extend(
                self._preset_entry_file(entry) for entry in entries[index + 1:]
            )
            if on_stopped is not None:
                on_stopped()  # free the map list before the box below
            self._report_failed_preset_adds(failed, disconnected=True)
            return
        self._add_missions_in_sequence(
            entries, index + 1, on_complete, failed, on_stopped
        )

    def _report_failed_preset_adds(self, failed, disconnected=False):
        report, self._feed_report = self._feed_report, None
        if report is not None:
            # A load from the phone page: it hears about it, no box here.
            report(list(failed), disconnected)
            return
        shown = failed[:20]
        lines = "\n".join(f"  • {filename}" for filename in shown)
        if len(failed) > len(shown):
            lines += f"\n  ...and {len(failed) - len(shown)} more"
        reason = (
            "The connection to the server was lost, so these maps were not "
            "added:"
            if disconnected
            else "The server would not add these maps, so they were skipped "
            "(the rest of the preset was added):"
        )
        QMessageBox.warning(
            self, "Load Preset",
            f"{reason}\n\n{lines}\n\nThe console log says why.",
        )



class _WheelOnlyWhenFocused(QObject):
    """Scrolling the Settings page with the mouse wheel must not change the
    slider, number box or list under the pointer (each is a live server
    setting): the wheel only works on a control that has the focus, otherwise
    it scrolls the page (review 06-settings 3)."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and not obj.hasFocus():
            event.ignore()          # passed on to the scroll area
            return True
        return False


class SettingsTab(QWidget):
    """Server settings: tick boxes and limits on the left; ping limits, the
    players' !vote / !skip, time of day and passwords in the middle.  Every
    change goes to the server at once (numbers after an 800 ms pause), and the
    5 s refresh shows the server's values without touching a control the owner
    is changing."""

    DEBOUNCE_MS = 800
    NO_CHANGE = "(no change)"

    SETTING_TIPS = {
        "autoBalanceOnRecycle": "The game server's own team balance at each map change. This is "
                                "not WolfRAT's auto-balance (that is on the Players tab).",
        "friendlyFire": "Players can hurt their own team.",
        "friendlyTags": "Names over your team mates' heads.",
        "tracers": "Bullets leave visible tracer lines.",
        "fatBullets": "Bullets hit as if they were bigger (easier hits).",
        "oneShotKill": "Any hit kills.",
        "maxFriendlyKills": "Max team kills: a player who kills this many of his own team is "
                            "kicked by the game (0 = no limit).",
    }

    CHECKBOX_SETTINGS = {
        "autoBalanceOnRecycle": "AutoBalance on Recycle",
        "friendlyFire": "Friendly Fire",
        "friendlyTags": "Friendly Tags",
        "tracers": "Tracers",
        "fatBullets": "Fat Bullets",
        "oneShotKill": "One Shot Kills",
    }

    SLIDER_SETTINGS = {
        "startDelay": ("Start Delay", 0, 120, 1, "s"),
        "kothLimit": ("KOTH Limit", 0, 600, 1, "n"),
        "killLimit": ("Kill Limit", 0, 500, 1, "n"),
        "armoryTimer": ("Armory Timer", 0, 300, 1, "s"),
        "maxFriendlyKills": ("Max TKills", 0, 999, 1, "n"),
        "maxScore": ("Max Score", 0, 999, 1, "n"),
        "gameTime": ("Game Time", 1, 240, 1, "m"),
    }

    # Standard JO weapons (editable list)
    def __init__(self, server, runtime: DesktopRuntime | None = None):
        super().__init__()
        self.server = server
        self.runtime = runtime or DesktopRuntime.production()
        self._admin_futures = QtAdminDispatcher(
            parent=self, error_sink=self.server._log
        )
        self.mods_tab = None  # set by MainWindow after creation
        self._checkboxes = {}
        self._sliders = {}

        self._loading = False
        self._server_values = {}       # key -> the value the server last reported
        self._wheel_guard = _WheelOnlyWhenFocused(self)
        # One save of wolfrat_mods.json per threshold drag, not one per step
        # (39 writes from 51 to 90: review 06-settings 6).
        from functools import partial
        self._threshold_saves = {}
        for kind in ('vote', 'skip'):
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(self.DEBOUNCE_MS)
            timer.timeout.connect(partial(self._save_mods_file, kind))
            self._threshold_saves[kind] = timer
        self._build_ui()

    def _build_ui(self):
        from functools import partial
        main_layout = QHBoxLayout(self)
        main_layout.setSpacing(6)

        # ============================================================
        # LEFT COLUMN - Toggles + Sliders + Action Buttons
        # ============================================================
        left_col = QVBoxLayout()

        # --- Checkboxes ---
        toggle_group = QGroupBox("Server Settings")
        toggle_layout = QGridLayout()
        row = 0
        for key, label in self.CHECKBOX_SETTINGS.items():
            cb = QCheckBox(label)
            cb.setToolTip(self.SETTING_TIPS.get(key, f"Switch {label} on or off on the server now."))
            cb.stateChanged.connect(lambda state, k=key: self._on_toggle(k, state))
            toggle_layout.addWidget(cb, row, 0, 1, 2)
            self._checkboxes[key] = cb
            row += 1
        toggle_group.setLayout(toggle_layout)
        left_col.addWidget(toggle_group)

        # --- Sliders (proper sliders with synced spinbox, debounced) ---
        slider_group = QGroupBox("Limits & Timers")
        slider_layout = QGridLayout()
        self._debounce_timers = {}
        self._pending_values = {}
        self._slider_dragging = {}  # track which sliders are being dragged
        self._game_time_remaining = 0  # seconds remaining from server
        self._map_voting_tab = None  # set by MainWindow after creation
        row = 0
        for key, (label, min_val, max_val, step, unit) in self.SLIDER_SETTINGS.items():
            slider_layout.addWidget(QLabel(f"{label} [{unit}]:"), row, 0)

            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(min_val, max_val)
            slider.setSingleStep(step)
            slider.setStyleSheet("""
                QSlider::groove:horizontal {
                    background: #1a1a00;
                    height: 8px;
                    border-radius: 4px;
                }
                QSlider::handle:horizontal {
                    background: #e8c840;
                    width: 16px;
                    height: 16px;
                    margin: -4px 0;
                    border-radius: 8px;
                }
                QSlider::handle:horizontal:hover {
                    background: #ffd700;
                }
                QSlider::sub-page:horizontal {
                    background: #3a3a00;
                    border-radius: 4px;
                }
            """)

            spin = QSpinBox()
            spin.setRange(min_val, max_val)
            spin.setSingleStep(step)
            spin.setFixedWidth(70)
            spin.setStyleSheet("""
                QSpinBox {
                    background-color: #0a0a00;
                    color: #e8c840;
                    border: 1px solid #3a3a00;
                    padding: 4px;
                    border-radius: 4px;
                    font-size: 11pt;
                    font-weight: bold;
                }
                QSpinBox::up-button, QSpinBox::down-button {
                    width: 0;
                    height: 0;
                    border: none;
                }
                QSpinBox:focus {
                    border: 1px solid #e8c840;
                    background-color: #1a1a00;
                }
            """)

            # Sync slider <-> spinbox (visual only, no server spam)
            slider.valueChanged.connect(spin.setValue)
            spin.valueChanged.connect(slider.setValue)
            for control in (slider, spin):
                control.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                control.installEventFilter(self._wheel_guard)
            tip = self.SETTING_TIPS.get(key)
            if tip:
                slider.setToolTip(tip)
                spin.setToolTip(tip)
            # A typed number goes to the server when the owner presses Enter
            # or leaves the box, or 800 ms after the last key (review 06-settings 2).
            spin.editingFinished.connect(partial(self._send_now_if_pending, key))

            # Debounce: only send to server 800ms after last change
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(self.DEBOUNCE_MS)
            timer.timeout.connect(partial(self._send_debounced, key))
            self._debounce_timers[key] = timer

            # Track slider dragging state
            self._slider_dragging[key] = False
            slider.sliderPressed.connect(lambda k=key: self._on_slider_pressed(k))
            slider.sliderReleased.connect(lambda k=key: self._on_slider_released(k))

            # Spinbox: only debounce if slider is NOT being dragged
            spin.valueChanged.connect(lambda val, k=key: self._on_spinbox_changed(k, val))

            slider_layout.addWidget(slider, row, 1)
            slider_layout.addWidget(spin, row, 2)
            self._sliders[key] = (slider, spin)
            row += 1
        # Remaining time display for GameTime
        self.game_time_remaining_lbl = QLabel("Remaining: --:--")
        self.game_time_remaining_lbl.setStyleSheet("font-size: 10pt; font-weight: bold; color: #40e040;")
        slider_layout.addWidget(self.game_time_remaining_lbl, row, 0, 1, 3)
        slider_group.setLayout(slider_layout)
        left_col.addWidget(slider_group)
        self.left_col = left_col              # MainWindow adds the End of map scoreboard box here
        left_col.addStretch()

        # ============================================================
        # CENTER COLUMN - Rules, Voting, Ping, Time, Passwords
        # ============================================================
        center_col = QVBoxLayout()

        # --- Ping Restrictions ---
        ping_group = QGroupBox("Ping Restrictions")
        ping_layout = QGridLayout()

        self.ping_min_cb = QCheckBox("Do Minimum Ping Check")
        self.ping_min_cb.stateChanged.connect(lambda s: self._on_toggle("DoMinPingCheck", s))
        ping_layout.addWidget(self.ping_min_cb, 0, 0, 1, 2)
        self._checkboxes["DoMinPingCheck"] = self.ping_min_cb

        ping_layout.addWidget(QLabel("  Min ping [ms]:"), 1, 0)
        self.ping_min_val = QSpinBox()
        self.ping_min_val.setRange(0, 999)
        self.ping_min_val.setFixedWidth(80)
        _ping_min_timer = QTimer(self)
        _ping_min_timer.setSingleShot(True)
        _ping_min_timer.setInterval(self.DEBOUNCE_MS)
        _ping_min_timer.timeout.connect(partial(self._send_debounced, "MinPing"))
        self._debounce_timers["MinPing"] = _ping_min_timer
        self.ping_min_val.valueChanged.connect(
            lambda v: self._on_spinbox_changed("MinPing", v))
        ping_layout.addWidget(self.ping_min_val, 1, 1)
        self._sliders["MinPing"] = self.ping_min_val

        self.ping_max_cb = QCheckBox("Do Maximum Ping Check")
        self.ping_max_cb.stateChanged.connect(lambda s: self._on_toggle("DoMaxPingCheck", s))
        ping_layout.addWidget(self.ping_max_cb, 2, 0, 1, 2)
        self._checkboxes["DoMaxPingCheck"] = self.ping_max_cb

        ping_layout.addWidget(QLabel("  Max ping [ms]:"), 3, 0)
        self.ping_max_val = QSpinBox()
        self.ping_max_val.setRange(0, 999)
        self.ping_max_val.setFixedWidth(80)
        _ping_max_timer = QTimer(self)
        _ping_max_timer.setSingleShot(True)
        _ping_max_timer.setInterval(self.DEBOUNCE_MS)
        _ping_max_timer.timeout.connect(partial(self._send_debounced, "MaxPing"))
        self._debounce_timers["MaxPing"] = _ping_max_timer
        self.ping_max_val.valueChanged.connect(
            lambda v: self._on_spinbox_changed("MaxPing", v))
        ping_layout.addWidget(self.ping_max_val, 3, 1)
        self._sliders["MaxPing"] = self.ping_max_val

        for key, box in (("MinPing", self.ping_min_val), ("MaxPing", self.ping_max_val)):
            box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            box.installEventFilter(self._wheel_guard)
            box.editingFinished.connect(partial(self._send_now_if_pending, key))

        ping_group.setLayout(ping_layout)
        center_col.addWidget(ping_group)

        # --- Voting ---
        # The players' own !vote / !skip; the Map Voting TAB is the separate
        # end-of-map vote (review 06-settings 13).
        vote_group = QGroupBox("Player votes (!vote / !yes)")
        vote_group.setToolTip("Players' own map votes in chat. The Map Voting tab is the separate "
                              "automatic vote at the end of a map.")
        vote_layout = QGridLayout()

        self.vote_enabled_cb = QCheckBox("Enable Map Voting (!vote / !yes)")
        self.vote_enabled_cb.setChecked(True)
        self.vote_enabled_cb.setStyleSheet("font-size: 10pt; color: #e8c840;")
        self.vote_enabled_cb.stateChanged.connect(self._on_vote_enabled_changed)
        vote_layout.addWidget(self.vote_enabled_cb, 0, 0, 1, 2)

        vote_layout.addWidget(QLabel("  Vote threshold [%]:"), 1, 0)
        self.vote_threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.vote_threshold_slider.setRange(51, 90)
        self.vote_threshold_slider.setSingleStep(1)
        self.vote_threshold_slider.setValue(51)
        self.vote_threshold_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                background: #1a1a00;
                height: 8px;
                border-radius: 4px;
            }
            QSlider::handle:horizontal {
                background: #e8c840;
                width: 16px;
                height: 16px;
                margin: -4px 0;
                border-radius: 8px;
            }
            QSlider::handle:horizontal:hover {
                background: #ffd700;
            }
            QSlider::sub-page:horizontal {
                background: #3a3a00;
                border-radius: 4px;
            }
        """)
        self.vote_threshold_spin = QSpinBox()
        self.vote_threshold_spin.setRange(51, 90)
        self.vote_threshold_spin.setValue(51)
        self.vote_threshold_spin.setSuffix("%")
        self.vote_threshold_spin.setFixedWidth(70)
        self.vote_threshold_spin.setStyleSheet("""
            QSpinBox {
                background-color: #0a0a00;
                color: #e8c840;
                border: 1px solid #3a3a00;
                padding: 4px;
                border-radius: 4px;
                font-size: 11pt;
                font-weight: bold;
            }
            QSpinBox::up-button, QSpinBox::down-button {
                width: 0;
                height: 0;
                border: none;
            }
            QSpinBox:focus {
                border: 1px solid #e8c840;
                background-color: #1a1a00;
            }
        """)
        self.vote_threshold_slider.valueChanged.connect(self.vote_threshold_spin.setValue)
        self.vote_threshold_spin.valueChanged.connect(self.vote_threshold_slider.setValue)
        self.vote_threshold_spin.valueChanged.connect(self._on_vote_threshold_changed)
        for control in (self.vote_threshold_slider, self.vote_threshold_spin):
            control.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            control.installEventFilter(self._wheel_guard)
        vote_layout.addWidget(self.vote_threshold_slider, 1, 1)
        vote_layout.addWidget(self.vote_threshold_spin, 1, 2)

        vote_group.setLayout(vote_layout)
        center_col.addWidget(vote_group)

        # --- Skip Vote ---
        skip_group = QGroupBox("Player skip votes (!skip / !yes)")
        skip_layout = QGridLayout()

        self.skip_enabled_cb = QCheckBox("Enable Skip Voting (!skip / !yes)")
        self.skip_enabled_cb.setChecked(True)
        self.skip_enabled_cb.setStyleSheet("font-size: 10pt; color: #e8c840;")
        self.skip_enabled_cb.stateChanged.connect(self._on_skip_enabled_changed)
        skip_layout.addWidget(self.skip_enabled_cb, 0, 0, 1, 2)

        skip_layout.addWidget(QLabel("  Skip threshold [%]:"), 1, 0)
        self.skip_threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.skip_threshold_slider.setRange(51, 90)
        self.skip_threshold_slider.setSingleStep(1)
        self.skip_threshold_slider.setValue(51)
        self.skip_threshold_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                background: #1a1a00;
                height: 8px;
                border-radius: 4px;
            }
            QSlider::handle:horizontal {
                background: #e8c840;
                width: 16px;
                height: 16px;
                margin: -4px 0;
                border-radius: 8px;
            }
            QSlider::handle:horizontal:hover {
                background: #ffd700;
            }
            QSlider::sub-page:horizontal {
                background: #3a3a00;
                border-radius: 4px;
            }
        """)
        self.skip_threshold_spin = QSpinBox()
        self.skip_threshold_spin.setRange(51, 90)
        self.skip_threshold_spin.setValue(51)
        self.skip_threshold_spin.setSuffix("%")
        self.skip_threshold_spin.setFixedWidth(70)
        self.skip_threshold_spin.setStyleSheet("""
            QSpinBox {
                background-color: #0a0a00;
                color: #e8c840;
                border: 1px solid #3a3a00;
                padding: 4px;
                border-radius: 4px;
                font-size: 11pt;
                font-weight: bold;
            }
            QSpinBox::up-button, QSpinBox::down-button {
                width: 0;
                height: 0;
                border: none;
            }
            QSpinBox:focus {
                border: 1px solid #e8c840;
                background-color: #1a1a00;
            }
        """)
        self.skip_threshold_slider.valueChanged.connect(self.skip_threshold_spin.setValue)
        self.skip_threshold_spin.valueChanged.connect(self.skip_threshold_slider.setValue)
        self.skip_threshold_spin.valueChanged.connect(self._on_skip_threshold_changed)
        for control in (self.skip_threshold_slider, self.skip_threshold_spin):
            control.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            control.installEventFilter(self._wheel_guard)
        skip_layout.addWidget(self.skip_threshold_slider, 1, 1)
        skip_layout.addWidget(self.skip_threshold_spin, 1, 2)

        skip_group.setLayout(skip_layout)
        center_col.addWidget(skip_group)

        # --- Time Configurations ---
        time_group = QGroupBox("Time Configuration")
        time_layout = QGridLayout()

        time_layout.addWidget(QLabel("Set Time of Day:"), 0, 0)
        self.tod_combo = QComboBox()
        self.tod_combo.addItems([self.NO_CHANGE, "0000", "0100", "0200", "0300", "0400", "0500",
                                  "0600", "0700", "0800", "0900", "1000", "1100",
                                  "1200", "1300", "1400", "1500", "1600", "1700",
                                  "1800", "1900", "2000", "2100", "2200", "2300"])
        self.tod_combo.currentTextChanged.connect(self._on_time_of_day)
        time_layout.addWidget(self.tod_combo, 0, 1)
        tod_send = SatisfyingButton("Send")
        tod_send.setToolTip("Send the picked time again (e.g. after the Weather or Sky "
                            "features moved the clock).")
        tod_send.clicked.connect(lambda: self._on_time_of_day(self.tod_combo.currentText()))
        time_layout.addWidget(tod_send, 0, 2)

        time_layout.addWidget(QLabel("24hr passes in (min):"), 1, 0)
        self.game_pass_combo = QComboBox()
        self.game_pass_combo.addItems([self.NO_CHANGE, "5", "10", "15", "20", "30", "45", "60", "90", "120"])
        self.game_pass_combo.currentTextChanged.connect(self._on_time_rate)
        time_layout.addWidget(self.game_pass_combo, 1, 1)
        rate_send = SatisfyingButton("Send")
        rate_send.setToolTip("Send the picked speed again.")
        rate_send.clicked.connect(lambda: self._on_time_rate(self.game_pass_combo.currentText()))
        time_layout.addWidget(rate_send, 1, 2)
        clock_tip = ("The game server cannot report its clock, so this list shows what you "
                     "last picked, not the server's time. '(no change)' sends nothing.")
        for combo in (self.tod_combo, self.game_pass_combo):
            combo.setToolTip(clock_tip)
            combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            combo.installEventFilter(self._wheel_guard)

        time_group.setLayout(time_layout)
        center_col.addWidget(time_group)

        # --- Passwords & Title ---
        pw_group = QGroupBox("Passwords && Title")
        pw_layout = QGridLayout()

        pw_layout.addWidget(QLabel("Server Password:"), 0, 0)
        # Length caps mirror ServerManager._VALUE_LIMITS: the server stores these
        # in fixed buffers that it never bounds-checks on the way back out.
        self.pw_server = QLineEdit()
        self.pw_server.setMaxLength(16)
        self.pw_server.setPlaceholderText("Server password (max 16)...")
        pw_layout.addWidget(self.pw_server, 0, 1)
        pw_set1 = SatisfyingButton("Set")
        pw_set1.clicked.connect(lambda: self._set_password("serverPassword", self.pw_server.text()))
        pw_layout.addWidget(pw_set1, 0, 2)
        pw_clr1 = SatisfyingButton("Clear")
        pw_clr1.clicked.connect(lambda: self._clear_password("serverPassword", self.pw_server))
        pw_layout.addWidget(pw_clr1, 0, 3)

        pw_layout.addWidget(QLabel("Side A Password:"), 1, 0)
        self.pw_sideA = QLineEdit()
        self.pw_sideA.setMaxLength(16)
        self.pw_sideA.setPlaceholderText("Side A password (max 16)...")
        pw_layout.addWidget(self.pw_sideA, 1, 1)
        pw_set2 = SatisfyingButton("Set")
        pw_set2.clicked.connect(lambda: self._set_password("sideAPassword", self.pw_sideA.text()))
        pw_layout.addWidget(pw_set2, 1, 2)
        pw_clr2 = SatisfyingButton("Clear")
        pw_clr2.clicked.connect(lambda: self._clear_password("sideAPassword", self.pw_sideA))
        pw_layout.addWidget(pw_clr2, 1, 3)

        pw_layout.addWidget(QLabel("Side B Password:"), 2, 0)
        self.pw_sideB = QLineEdit()
        self.pw_sideB.setMaxLength(16)
        self.pw_sideB.setPlaceholderText("Side B password (max 16)...")
        pw_layout.addWidget(self.pw_sideB, 2, 1)
        pw_set3 = SatisfyingButton("Set")
        pw_set3.clicked.connect(lambda: self._set_password("sideBPassword", self.pw_sideB.text()))
        pw_layout.addWidget(pw_set3, 2, 2)
        pw_clr3 = SatisfyingButton("Clear")
        pw_clr3.clicked.connect(lambda: self._clear_password("sideBPassword", self.pw_sideB))
        pw_layout.addWidget(pw_clr3, 2, 3)

        pw_layout.addWidget(QLabel("Server Title:"), 3, 0)
        self.pw_title = QLineEdit()
        self.pw_title.setMaxLength(27)
        self.pw_title.setPlaceholderText("Server name (max 27)...")
        pw_layout.addWidget(self.pw_title, 3, 1)
        pw_set4 = SatisfyingButton("Set")
        pw_set4.clicked.connect(lambda: self._set_password("serverName", self.pw_title.text()))
        pw_layout.addWidget(pw_set4, 3, 2)
        pw_clr4 = SatisfyingButton("Clear")
        pw_clr4.setToolTip("Retail does not support an empty server title")
        pw_clr4.setEnabled(False)
        pw_layout.addWidget(pw_clr4, 3, 3)

        # Passwords hidden on screen (streams, shared screens), with a Show
        # tick (review 06-settings 9).
        self._password_fields = (self.pw_server, self.pw_sideA, self.pw_sideB)
        for field in self._password_fields:
            field.setEchoMode(QLineEdit.EchoMode.Password)
        self.pw_show_cb = QCheckBox("Show passwords")
        self.pw_show_cb.toggled.connect(self._show_passwords)
        pw_layout.addWidget(self.pw_show_cb, 4, 1)

        pw_group.setLayout(pw_layout)
        center_col.addWidget(pw_group)

        center_col.addStretch()

        # ============================================================
        # ============================================================
        # ASSEMBLE MAIN LAYOUT
        # ============================================================
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        scroll_content = QWidget()
        scroll_layout = QHBoxLayout(scroll_content)
        scroll_layout.setContentsMargins(0, 0, 0, 0)
        scroll_layout.addLayout(left_col, 2)
        scroll_layout.addLayout(center_col, 3)

        scroll_content.setMinimumWidth(800)
        scroll_content.setMinimumHeight(650)
        scroll_area.setWidget(scroll_content)

        main_layout.addWidget(scroll_area, 1)

    # ---- Weapon table helpers ----

    # ---- Settings action helpers ----

    def _show_passwords(self, shown):
        mode = QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        for field in self._password_fields:
            field.setEchoMode(mode)

    def _put_back(self, key, reason=""):
        """A change that did not reach the server: show the server's value
        again and say so (review 06-settings 8)."""
        value = self._server_values.get(key)
        self._loading = True
        try:
            if value is not None:
                if key in self._checkboxes:
                    self._checkboxes[key].setChecked(bool(value))
                elif key in self._sliders:
                    control = self._sliders[key]
                    (control[1] if isinstance(control, tuple) else control).setValue(int(value))
        finally:
            self._loading = False
        self._pending_values.pop(key, None)
        label = self.CHECKBOX_SETTINGS.get(key) or self.SLIDER_SETTINGS.get(key, (key,))[0]
        text = f"{label} was NOT changed"
        if reason:
            text += f": {reason}"
        self._show_feedback(text)

    def _on_toggle(self, key, state):
        if self._loading:
            return
        val = "1" if state == 2 else "0"
        label = self.CHECKBOX_SETTINGS.get(key, key)
        submit_admin(
            self,
            lambda: self.server.set_setting(key, val),
            lambda _result: self._show_feedback(
                f"{label} = {'ON' if val == '1' else 'OFF'}"
            ),
            f"Set {label}",
            lambda message, k=key: self._put_back(k, message),
        )

    PASSWORD_NAMES = {
        "serverPassword": "Server password",
        "sideAPassword": "Side A password",
        "sideBPassword": "Side B password",
        "serverName": "Server title",
    }

    def _set_password(self, key, value):
        name = self.PASSWORD_NAMES.get(key, key)
        field = {"serverPassword": self.pw_server, "sideAPassword": self.pw_sideA,
                 "sideBPassword": self.pw_sideB, "serverName": self.pw_title}.get(key)
        submit_admin(
            self,
            lambda: self.server.set_setting(key, value),
            # never the password itself in the status bar (review 06-settings 9)
            lambda _result: self._text_set(field, f"{name} set" if value else f"{name} cleared"),
            f"Set {key}",
        )

    def _text_set(self, field, message):
        if field is not None:
            field.setModified(False)        # the refresh may show the server's value again
        self._show_feedback(message)

    def _clear_password(self, key, field):
        submit_admin(
            self,
            lambda: self.server.set_setting(key, ""),
            lambda _result: self._password_cleared(key, field),
            f"Clear {key}",
        )

    def _password_cleared(self, key, field):
        field.clear()
        field.setModified(False)
        self._show_feedback(f"{self.PASSWORD_NAMES.get(key, key)} cleared")

    def _on_time_of_day(self, value):
        if value in ("Def", self.NO_CHANGE) or self._loading:
            return
        submit_admin(
            self,
            lambda: self.server.set_time_of_day(value),
            lambda _result: self._show_feedback(
                f"Time-of-day request accepted for {value}; "
                "retail exposes no CMD readback"
            ),
            "Set time of day",
            policy=CompletionPolicy.ACCEPTED,
        )

    def _on_time_rate(self, value):
        if value in ("Def", self.NO_CHANGE) or self._loading:
            return
        submit_admin(
            self,
            lambda: self.server.set_time_rate(int(value)),
            lambda _result: self._show_feedback(
                f"Time-rate request accepted for {value} minutes; "
                "retail exposes no CMD readback"
            ),
            "Set time rate",
            policy=CompletionPolicy.ACCEPTED,
        )

    def _do_refresh(self):
        """Re-fetch settings from server."""
        if when_connected(self.server, self.server.refresh_settings, self, "Refresh") is None:
            return
        self._show_feedback("Settings refreshed")

    def _on_slider_pressed(self, key):
        """Slider drag started — block all sends until release."""
        self._slider_dragging[key] = True
        # Cancel any pending debounce from spinbox
        if key in self._debounce_timers:
            self._debounce_timers[key].stop()

    def _on_slider_released(self, key):
        """Slider drag ended — send the final value immediately."""
        self._slider_dragging[key] = False
        if key in self._sliders:
            slider, spin = self._sliders[key]
            val = slider.value()
            self._pending_values[key] = val
            self._send_debounced(key)

    def _on_spinbox_changed(self, key, value):
        """Spinbox value changed — only debounce if slider is NOT being dragged."""
        if self._loading:
            return
        if self._slider_dragging.get(key, False):
            return
        self._pending_values[key] = value
        self._debounce_timers[key].start()

    def _send_now_if_pending(self, key):
        """Enter pressed or the box left: send the waiting value now."""
        timer = self._debounce_timers.get(key)
        if timer is not None and timer.isActive():
            self._send_debounced(key)

    def _flush_pending(self):
        """The tab is left or closed with a number still waiting its 800 ms:
        send it now rather than later from a page nobody is looking at."""
        for key, timer in list(getattr(self, "_debounce_timers", {}).items()):
            if timer.isActive():
                timer.stop()
                self._send_debounced(key)
        for kind, timer in getattr(self, "_threshold_saves", {}).items():
            if timer.isActive():
                timer.stop()
                self._save_mods_file(kind)

    def hideEvent(self, event):
        self._flush_pending()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._flush_pending()
        super().closeEvent(event)

    def _send_debounced(self, key):
        if key not in self._pending_values:
            return
        val = self._pending_values[key]
        # Go through set_setting like every other write path: it maps the key
        # back to the exact spelling the server reported in GET GAMESETTINGS.
        # Hand-patching one key here left the rest as camelCase guesses, and
        # some of them (KOTHLimit) no camelCase transform reproduces.
        self._debounce_timers[key].stop()
        submit_admin(
            self,
            lambda: self.server.set_setting(key, val),
            lambda _result: self._debounced_setting_applied(key, val),
            f"Set {key}",
            lambda message, k=key, v=val: (self._put_back(k, message)
                                           if self._pending_values.get(k) == v else None),
        )

    def _debounced_setting_applied(self, key, val):
        self._show_feedback(f"Set {key} to {val}")
        if self._pending_values.get(key) == val:
            del self._pending_values[key]

    def _show_feedback(self, msg):
        try:
            window = self.window()
            if hasattr(window, 'show_feedback'):
                window.show_feedback(msg)
        except Exception:
            pass

    # ---- Update from server ----

    def _being_edited(self, key) -> bool:
        """True while the owner is changing this control: a slider held or
        with a change waiting to go, or a number box with the keyboard focus.
        The 5 s refresh must not put the old value back under him
        (review 06-settings 1)."""
        if self._slider_dragging.get(key):
            return True
        if key in self._pending_values:
            return True
        timer = self._debounce_timers.get(key)
        if timer is not None and timer.isActive():
            return True
        control = self._sliders.get(key)
        parts = control if isinstance(control, tuple) else (control,)
        return any(part is not None and part.hasFocus() for part in parts)

    def _fit_range(self, key, control, value):
        """Show the server's real value even when it is outside WolfRAT's usual
        range (Kill Limit 1000, Game Time 0): widen the control instead of
        showing a clamped number a nudge would then send (review 06-settings 7)."""
        parts = control if isinstance(control, tuple) else (control,)
        for part in parts:
            if value > part.maximum():
                part.setMaximum(value)
                part.setToolTip(f"The server holds {value}, above WolfRAT's usual range.")
            elif value < part.minimum():
                part.setMinimum(value)
                part.setToolTip(f"The server holds {value}, below WolfRAT's usual range.")

    def update_settings(self, settings: dict):
        """Update all UI controls from server settings dict."""
        # Build case-insensitive lookup (server sends CamelCase, we use camelCase)
        settings_lower = {k.lower(): v for k, v in settings.items()}
        self._loading = True
        try:
            # Checkboxes
            for key, cb in self._checkboxes.items():
                if key.lower() in settings_lower:
                    val = settings_lower[key.lower()]
                    on = str(val).lower() in ("1", "true", "on")
                    self._server_values[key] = on
                    cb.setChecked(on)

            # Sliders
            for key, spin in self._sliders.items():
                if key.lower() in settings_lower:
                    try:
                        raw_val = settings_lower[key.lower()]
                        # GameTime comes as "remaining/total" (e.g. "21/25")
                        if key == 'gameTime' and '/' in str(raw_val):
                            parts = str(raw_val).split('/')
                            total = int(float(parts[1]))
                            remaining = int(float(parts[0]))
                            self._game_time_remaining = remaining * 60  # store as seconds
                            # Update remaining time label
                            self.game_time_remaining_lbl.setText(f"Remaining: {remaining}m / Total: {total}m")
                            # Update slider to total value
                            val = total
                            # Push to map voting tab if connected
                            if self._map_voting_tab:
                                self._map_voting_tab.update_game_time(total, remaining)
                        else:
                            val = int(float(raw_val))
                        self._server_values[key] = val
                        if self._being_edited(key):
                            continue
                        self._fit_range(key, spin, val)
                        if isinstance(spin, tuple):
                            spin[1].setValue(val)  # spinbox is index 1, slider auto-syncs
                        else:
                            spin.setValue(val)
                    except (ValueError, TypeError, OverflowError) as e:
                        wire_log(f"Settings: {key} has an odd value from the server ({e})")

            # Passwords & Title
            pw_keys = {
                "serverPassword": self.pw_server,
                "sideAPassword": self.pw_sideA,
                "sideBPassword": self.pw_sideB,
                "serverName": self.pw_title,
            }
            for key, field in pw_keys.items():
                if key.lower() in settings_lower:
                    # never under the owner's typing (review 06-settings 1)
                    if field.hasFocus() or field.isModified():
                        continue
                    value = settings_lower[key.lower()]
                    if field.text() != value:
                        field.setText(value)
        finally:
            self._loading = False

    # ---- Vote settings ----

    def _vote_skip_values(self):
        """The vote / skip values: the Mods tab's (it owns wolfrat_mods.json and
        has already checked each value), else the file, field by field."""
        mods = self.mods_tab
        if mods is not None:
            return (mods._vote_enabled, mods._vote_threshold, mods._skip_enabled, mods._skip_threshold)
        cfg = safe_store.peek(self.runtime.path("wolfrat_mods.json"))
        label = "Your moderators and ranks (wolfrat_mods.json)"
        return read_vote_settings(cfg, label)

    def _save_mods_file(self, kind):
        """Vote / skip changes are saved by the Mods tab with everything else in
        wolfrat_mods.json (one writer, safe_store: review-1215 06 / 11-mods 3.6)."""
        if self.mods_tab is not None:
            if kind == 'vote':
                self.mods_tab._vote_enabled = self.vote_enabled_cb.isChecked()
                self.mods_tab._vote_threshold = self.vote_threshold_spin.value()
            else:
                self.mods_tab._skip_enabled = self.skip_enabled_cb.isChecked()
                self.mods_tab._skip_threshold = self.skip_threshold_spin.value()
            self.mods_tab._save_config()

    def load_vote_settings(self):
        """Load vote settings from mods config. Called on init."""
        vote_on, vote_at, _skip_on, _skip_at = self._vote_skip_values()
        self._loading = True
        try:
            self.vote_enabled_cb.setChecked(vote_on)
            self.vote_threshold_spin.setValue(vote_at)
        finally:
            self._loading = False

    def _save_vote_settings(self):
        """Save vote settings to mods config."""
        self._save_mods_file('vote')

    def _on_vote_enabled_changed(self, state):
        if self._loading:
            return
        enabled = bool(state)
        if self.mods_tab:
            if not enabled and self.mods_tab._vote_active:
                say_public(
                    self, "Vote cancelled: voting disabled", tone=chat_out.VOTE,
                    context="Cancel active map vote", by_hand=True,
                    on_sent=lambda _line: self._vote_disable_succeeded(),
                    on_failed=lambda _message: self._vote_disable_failed(),
                )
                return
            self.mods_tab._vote_enabled = enabled
        self._save_vote_settings()

    def _vote_disable_succeeded(self):
        if self.vote_enabled_cb.isChecked():
            return
        self.mods_tab._vote_timer.stop()
        self.mods_tab._vote_active = False
        self.mods_tab._vote_enabled = False
        self._save_vote_settings()

    def _vote_disable_failed(self):
        # 08 3.7: the owner's untick wins even when the 'vote cancelled' line
        # can't be sent (not connected); the box used to tick itself back on.
        self.server._log("Map votes switched off; the 'vote cancelled' line could not be sent.")
        self._vote_disable_succeeded()

    def _on_vote_threshold_changed(self, val):
        if self._loading:
            return
        if self.mods_tab:
            self.mods_tab._vote_threshold = val
        self._threshold_saves['vote'].start()

    def load_skip_settings(self):
        """Load skip vote settings from mods config. Called on init."""
        _vote_on, _vote_at, skip_on, skip_at = self._vote_skip_values()
        self._loading = True
        try:
            self.skip_enabled_cb.setChecked(skip_on)
            self.skip_threshold_spin.setValue(skip_at)
        finally:
            self._loading = False

    def _save_skip_settings(self):
        """Save skip vote settings to mods config."""
        self._save_mods_file('skip')

    def _on_skip_enabled_changed(self, state):
        if self._loading:
            return
        enabled = bool(state)
        if self.mods_tab:
            if not enabled and self.mods_tab._skip_active:
                say_public(
                    self, "Skip vote cancelled: voting disabled", tone=chat_out.VOTE,
                    context="Cancel active skip vote", by_hand=True,
                    on_sent=lambda _line: self._skip_disable_succeeded(),
                    on_failed=lambda _message: self._skip_disable_failed(),
                )
                return
            self.mods_tab._skip_enabled = enabled
        self._save_skip_settings()

    def _skip_disable_succeeded(self):
        if self.skip_enabled_cb.isChecked():
            return
        self.mods_tab._skip_timer.stop()
        self.mods_tab._skip_active = False
        self.mods_tab._skip_enabled = False
        self._save_skip_settings()

    def _skip_disable_failed(self):
        # 08 3.7: as for map votes, the untick wins.
        self.server._log("Skip votes switched off; the 'vote cancelled' line could not be sent.")
        self._skip_disable_succeeded()

    def _on_skip_threshold_changed(self, val):
        if self._loading:
            return
        if self.mods_tab:
            self.mods_tab._skip_threshold = val
        self._threshold_saves['skip'].start()

class ChatBotTab(QWidget):
    """Chat monitor and auto-moderation tab."""

    def __init__(
        self,
        server: ServerManager,
        runtime: DesktopRuntime | None = None,
    ):
        super().__init__()
        self.server = server
        self.runtime = runtime or DesktopRuntime.production()
        self._admin_futures = QtAdminDispatcher(
            parent=self, error_sink=self.server._log
        )
        self.bad_words = {}  # {word: action} e.g. {"nigger": "Kick", "cunt": "Warn"}
        self._swap_cooldowns = {}  # player_name -> timestamp of last swap
        self._swap_pending = set()
        self._player_chat_times = {} # player_name -> list of timestamps
        self._last_chat_read = 0.0   # 08 3.13: when the previous chat batch arrived
        self._spam_kick_cooldowns = {}  # player_name -> timestamp of last kick
        self._spam_kick_pending = set()
        self._chat_config = self._load_chat_config()
        # Long chat is only for servers running the long-chat exe patch; a
        # stock server cuts every line at 59 (Dale 2026-09-26: off by default).
        set_extended_chat(self._chat_config.get('extended_chat', False))
        # No team swaps on co-op maps (the other team is the bots). The main
        # window points game_type_source at the Bans tab's memory reader.
        self.coop_guard = coop_guard.CoopGuard(
            enabled=self._chat_config.get('coop_block_swaps', True),
        )
        self.server.swap_guard = self.coop_guard
        self._coop_refused = {}  # player_name -> timestamp of the last co-op refusal
        self._build_ui()

    # 08 3.9: read live from the box and field (they were fixed copies made
    # at start, so !mycmd kept advertising !switch after it was changed).
    @property
    def auto_swap_enabled(self):
        box = getattr(self, 'auto_swap_cb', None)
        if box is not None:
            return box.isChecked()
        return bool(self._chat_config.get('auto_swap_enabled', True))

    @property
    def swap_trigger(self):
        field = getattr(self, 'trigger_input', None)
        text = field.text() if field is not None else self._chat_config.get('swap_trigger', '!switch')
        return str(text or '').strip().lower() or '!switch'

    def live_switch_word(self):
        """The team-switch word players type now, or None when it is off."""
        return self.swap_trigger if self.auto_swap_enabled else None

    # Words a player must never be able to use as the switch word: a mod or
    # player command (08 3.8: with '!swap' set, a mod typing '!swap Griefer'
    # was swapped and killed himself).
    @staticmethod
    def _trigger_clash(word):
        word = str(word or '').strip().lower()
        if not word or word == '!switch':
            return False
        return word in ModsTab._mod_commands() or word in ModsTab.PLAYER_COMMANDS

    def _trigger_edited(self):
        word = self.trigger_input.text().strip().lower()
        if self._trigger_clash(word):
            QMessageBox.warning(
                self, "Team switch word",
                f"'{word}' is already a chat command, so it can't be the team "
                "switch word (a mod typing it would be swapped too). Put back "
                "to !switch.")
            self.trigger_input.setText('!switch')
        self._save_chat_config()

    def _bad_words_in(self, said):
        """[(word, action)] of the listed words in ``said`` (the words after
        the speaker's name), each matched as a whole word (08 3.2: 'ass' hit
        'pass', 'assault' and a player called Bass)."""
        import re
        low = str(said or '').lower()
        hits = []
        for word, action in self.bad_words.items():
            word = str(word).strip().lower()
            if word and re.search(rf"(?<![\w]){re.escape(word)}(?![\w])", low):
                hits.append((word, action))
        return hits

    def reset_chat(self):
        """Reset the per-player counters on reconnect.  Which chat lines are new
        is the server manager's job now (review 2026-12-15 pattern 7): no
        first batch is skipped here any more (08-chat-bot 3.17)."""
        self._player_chat_times = {}
        self._spam_kick_cooldowns = {}
        self._swap_pending = set()
        self._spam_kick_pending = set()

    def _chat_config_path(self):
        return str(self.runtime.path("wolfrat_chat.json"))

    _CHAT_LABEL = "Chat Bot settings (wolfrat_chat.json)"

    def _load_chat_config(self):
        """safe_store + one check per value (review-1215 08-chat-bot 3.6,
        17-core pattern 1): a damaged file is kept aside and the owner told; a
        wrong value falls back to its own default instead of stopping WolfRAT."""
        cfg = safe_store.load_data(self._chat_config_path(), label=self._CHAT_LABEL)
        label = self._CHAT_LABEL
        out = dict(cfg)
        for key, default, kind, lo, hi in (('extended_chat', False, bool, None, None),
                                           ('coop_block_swaps', True, bool, None, None),
                                           ('auto_swap_enabled', True, bool, None, None),
                                           ('swap_trigger', '!switch', str, None, None),
                                           ('spam_enabled', True, bool, None, None),
                                           ('spam_msg_count', 6, int, 3, 20),
                                           ('spam_seconds', 5, int, 2, 20)):
            if key in cfg:
                out[key] = safe_store.pick(cfg, key, default, kind, lo=lo, hi=hi, label=label)
        words = cfg.get('bad_words', {})
        if not isinstance(words, dict):
            safe_store.pick(cfg, 'bad_words', {}, dict, label=label)      # logs it
            words = {}
        out['bad_words'] = {str(w): str(a) for w, a in words.items() if isinstance(a, str)}
        return out

    def _save_chat_config(self):
        try:
            cfg = self._chat_config.copy() if hasattr(self, '_chat_config') else {}
            if hasattr(self, 'auto_swap_cb'):
                cfg['auto_swap_enabled'] = self.auto_swap_cb.isChecked()
            if hasattr(self, 'trigger_input'):
                cfg['swap_trigger'] = self.trigger_input.text()
            if hasattr(self, 'coop_block_cb'):
                cfg['coop_block_swaps'] = self.coop_block_cb.isChecked()
            cfg['extended_chat'] = extended_chat()
            if hasattr(self, 'spam_cb'):
                cfg['spam_enabled'] = self.spam_cb.isChecked()
            if hasattr(self, 'spam_msg_spin'):
                cfg['spam_msg_count'] = self.spam_msg_spin.value()
            if hasattr(self, 'spam_time_spin'):
                cfg['spam_seconds'] = self.spam_time_spin.value()
            cfg['bad_words'] = dict(self.bad_words)
            self._chat_config = cfg
        except Exception:
            return
        safe_store.save(self._chat_config_path(), cfg, label=self._CHAT_LABEL)

    def _long_chat_toggled(self, on):
        set_extended_chat(on)
        self._save_chat_config()

    def note_server_long_chat(self, state):
        """What the Patches page read from the server's exe: 'colour', 'plain',
        'off', or None when it cannot tell (server_patches.long_chat)."""
        self._detected_long_chat = state
        self._show_long_chat_warning()

    def _show_long_chat_warning(self):
        label = getattr(self, "long_chat_warn", None)
        if label is None:
            return
        state, ticked = self._detected_long_chat, self.long_chat_cb.isChecked()
        text = ""
        if ticked and state == "off":
            text = (f"The Server tab's Patches page says this server does NOT have the long chat "
                    f"patch: lines are cut at {STOCK_CHAT_LEN} characters and colours are lost. "
                    "Untick this box.")
        elif not ticked and state in ("colour", "plain"):
            text = (f"The Server tab's Patches page says this server HAS the long chat patch: "
                    f"tick this box to use up to {EXTENDED_CHAT_LEN} characters.")
        label.setText(text)
        label.setVisible(bool(text))

    def _show_chat_limit(self, limit):
        self.chat_input.setMaxLength(limit)
        self.chat_input.setPlaceholderText(f"Type a message (max {limit} chars)...")
        self.char_count.setText(f"{len(self.chat_input.text())}/{limit}")

    def _build_ui(self):
        layout = QVBoxLayout(self)

        # Chat display
        chat_group = QGroupBox("Live Chat")
        chat_layout = QVBoxLayout()
        self.chat_display = QTextEdit()
        self.chat_display.setReadOnly(True)
        # 08 3.14: keep the last few thousand lines (it grew for ever).
        self.chat_display.document().setMaximumBlockCount(3000)
        chat_layout.addWidget(self.chat_display)

        # Send chat
        send_layout = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.textChanged.connect(
            lambda t: self.char_count.setText(f"{len(t)}/{chat_limit()}"))
        self.chat_input.returnPressed.connect(self._send_chat)
        send_layout.addWidget(self.chat_input)
        self.char_count = QLabel()
        self.char_count.setStyleSheet("color: #666;")
        send_layout.addWidget(self.char_count)

        send_btn = SatisfyingButton("Send")
        send_btn.clicked.connect(self._send_chat)
        send_layout.addWidget(send_btn)
        chat_layout.addLayout(send_layout)

        long_layout = QHBoxLayout()
        self.long_chat_cb = QCheckBox(
            f"My server has the long chat patch ({EXTENDED_CHAT_LEN} characters + colours)")
        self.long_chat_cb.setToolTip(
            f"Joint Ops cuts every chat line at {STOCK_CHAT_LEN} characters and takes the colour\n"
            f"codes out. Only tick this if your game server exe carries the long chat patch:\n"
            f"then WolfRAT lets you type up to {EXTENDED_CHAT_LEN} characters and <cRRGGBB> colours\n"
            f"reach the players. On a normal server, leave it off.")
        self.long_chat_cb.setChecked(extended_chat())
        self.long_chat_cb.toggled.connect(self._long_chat_toggled)
        long_layout.addWidget(self.long_chat_cb)
        long_link = QLabel(f'<a href="{LONG_CHAT_URL}">What is this?</a>')
        long_link.setOpenExternalLinks(True)
        long_layout.addWidget(long_link)
        long_layout.addStretch()
        chat_layout.addLayout(long_layout)
        # What the Patches page read from the server's exe (review 01-server
        # 19): a warning when the tick says otherwise.
        self._detected_long_chat = None
        self.long_chat_warn = QLabel("")
        self.long_chat_warn.setWordWrap(True)
        self.long_chat_warn.setStyleSheet("color: #ff9040; font-size: 9pt;")
        self.long_chat_warn.setVisible(False)
        chat_layout.addWidget(self.long_chat_warn)
        self.long_chat_cb.toggled.connect(lambda _on: self._show_long_chat_warning())
        self._show_chat_limit(chat_limit())
        on_chat_limit_changed(self._show_chat_limit)

        chat_group.setLayout(chat_layout)
        layout.addWidget(chat_group)

        # Auto-swap feature
        swap_group = QGroupBox("Team Swaps")
        swap_layout = QGridLayout()

        self.auto_swap_cb = QCheckBox("Enable auto-swap on chat trigger")
        self.auto_swap_cb.setToolTip("When a player types the trigger word in chat, they get auto-swapped")
        self.auto_swap_cb.setChecked(self._chat_config.get('auto_swap_enabled', True))
        self.auto_swap_cb.stateChanged.connect(self._save_chat_config)
        swap_layout.addWidget(self.auto_swap_cb, 0, 0, 1, 2)

        swap_layout.addWidget(QLabel("Trigger word:"), 1, 0)
        self.trigger_input = QLineEdit(self._chat_config.get('swap_trigger', '!switch'))
        self.trigger_input.setPlaceholderText("e.g. !switch or !team")
        self.trigger_input.setToolTip(
            "The whole message a player types to change team (e.g. !switch). "
            "It must be the entire message; a chat command can't be used.")
        if self._trigger_clash(self.trigger_input.text()):
            self.trigger_input.setText('!switch')
        self.trigger_input.editingFinished.connect(self._trigger_edited)
        swap_layout.addWidget(self.trigger_input, 1, 1)

        self.coop_block_cb = QCheckBox("Block team swaps on co-op maps (stops players joining the bots)")
        self.coop_block_cb.setToolTip(
            "On a co-op map this stops !switch, mods' !swap / !mixteams / !balanceteams\n"
            "and the web admin's Swap. The Players tab's Swap button asks first.\n"
            "WolfRAT reads the game mode from the server when both are on this PC.")
        self.coop_block_cb.setChecked(self.coop_guard.enabled)
        self.coop_block_cb.stateChanged.connect(self._coop_settings_changed)
        swap_layout.addWidget(self.coop_block_cb, 2, 0, 1, 2)

        swap_group.setLayout(swap_layout)
        layout.addWidget(swap_group)

        # Bad words filter - per-word actions
        filter_group = QGroupBox("Bad Words Filter")
        filter_layout = QVBoxLayout()

        # Anti-Spam row
        spam_layout = QHBoxLayout()
        self.spam_cb = QCheckBox("Enable Anti-Spam (Kick players who send")
        self.spam_cb.setChecked(self._chat_config.get('spam_enabled', True))
        self.spam_cb.stateChanged.connect(self._save_chat_config)
        spam_layout.addWidget(self.spam_cb)

        self.spam_msg_spin = QSpinBox()
        self.spam_msg_spin.setRange(3, 20)
        self.spam_msg_spin.setValue(self._chat_config.get('spam_msg_count', 6))
        self.spam_msg_spin.valueChanged.connect(self._save_chat_config)
        spam_layout.addWidget(self.spam_msg_spin)

        spam_layout.addWidget(QLabel("msgs in"))

        self.spam_time_spin = QSpinBox()
        self.spam_time_spin.setRange(2, 20)
        self.spam_time_spin.setValue(self._chat_config.get('spam_seconds', 5))
        self.spam_time_spin.valueChanged.connect(self._save_chat_config)
        spam_layout.addWidget(self.spam_time_spin)

        spam_layout.addWidget(QLabel("secs)"))
        spam_layout.addStretch()
        self.spam_cb.setToolTip(
            "Exact only when WolfRAT runs on the server's own PC (it reads chat "
            "10 times a second there). From another PC chat is read about every "
            "5 seconds, and lines that arrive together are spread over that time.")

        filter_layout.addLayout(spam_layout)

        self.bad_words_list = QListWidget()
        for word, action in self._chat_config.get('bad_words', {}).items():
            self.bad_words[word] = action
            self.bad_words_list.addItem(f"{word} → {action}")
        filter_layout.addWidget(self.bad_words_list)

        add_layout = QHBoxLayout()
        self.bad_word_input = QLineEdit()
        self.bad_word_input.setPlaceholderText("Add a bad word...")
        add_layout.addWidget(self.bad_word_input)

        self.bad_word_action = QComboBox()
        self.bad_word_action.addItems(["Warn", "Kick", "Ban"])
        self.bad_word_action.setFixedWidth(80)
        add_layout.addWidget(self.bad_word_action)

        add_btn = QPushButton("Add")
        add_btn.clicked.connect(self._add_bad_word)
        add_layout.addWidget(add_btn)

        remove_btn = QPushButton("Remove Selected")
        remove_btn.clicked.connect(self._remove_bad_word)
        add_layout.addWidget(remove_btn)

        filter_layout.addLayout(add_layout)

        hint = QLabel("Each word can have its own action: Warn, Kick, or Ban (Ban puts the "
                      "player on WolfRAT's Bans list, name and address). Whole words only; "
                      "a player's name is never checked.")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size: 9pt; color: #6a6a20;")
        filter_layout.addWidget(hint)

        filter_group.setLayout(filter_layout)
        layout.addWidget(filter_group)

    def _send_chat(self):
        msg = self.chat_input.text().strip()
        if msg:
            # Typed by the admin: sent as written (its own colour codes or none).
            say_public(
                self, msg, tone=chat_out.KEEP, context="Send admin chat", by_hand=True,
                on_sent=lambda _line: self._admin_chat_sent(msg),
                on_failed=lambda reason: self.chat_display.append(
                    f"<span style='color: #ff6040'>[ADMIN] Not sent: "
                    f"{_html.escape(str(reason))}</span>"),
            )

    def _admin_chat_sent(self, message):
        import html as _esc
        self.chat_display.append(
            f"<span style='color: #e8c840'>[ADMIN] {_esc.escape(message)}</span>"
        )
        if self.chat_input.text().strip() == message:
            self.chat_input.clear()

    def _add_bad_word(self):
        word = self.bad_word_input.text().strip().lower()
        action = self.bad_word_action.currentText()
        if word:
            try:
                word.encode('latin-1')
            except UnicodeEncodeError:
                # 08 3.2: game chat can't carry these letters, so it would
                # never match.
                QMessageBox.warning(
                    self, "Bad Words Filter",
                    f"'{word}' has letters Joint Ops chat can't carry, so no "
                    "player's line could ever match it. Not added.")
                return
        if word and word not in self.bad_words:
            self.bad_words[word] = action
            self.bad_words_list.addItem(f"{word} → {action}")
            self.bad_word_input.clear()
            self._save_chat_config()

    def _remove_bad_word(self):
        row = self.bad_words_list.currentRow()
        if row >= 0:
            item = self.bad_words_list.item(row)
            word = item.text().split(' → ')[0].strip()
            self.bad_words.pop(word, None)
            self.bad_words_list.takeItem(row)
            self._save_chat_config()

    def update_chat(self, messages: list):
        """The NEW chat lines, each once, with a checked speaker (the server
        manager does both: review 2026-12-15 patterns 7 and 11)."""
        import html as _esc
        now_read = time.time()
        previous_read, self._last_chat_read = self._last_chat_read, now_read
        # 08 3.13: lines that arrive in one read are spread over the time
        # since the last read, not all stamped 'now' (a remote WolfRAT reads
        # chat every ~5 s, so 6 lines typed over 5 s read as '6 in 0 s').
        gap = min(10.0, now_read - previous_read) if previous_read else 0.0
        per_player, seen_count = {}, {}
        for msg in messages or ():
            if isinstance(msg, dict) and msg.get('speaker'):
                key = str(msg['speaker']).lower()
                per_player[key] = per_player.get(key, 0) + 1
        for msg in messages or ():
            if not isinstance(msg, dict):
                continue
            text = msg.get('text', '')
            # A line of only spaces has no sender to read (the name guess
            # below crashed on it, abandoning the rest of the batch).
            if not text.strip():
                continue
            # 08 3.14: a player's text is shown as text (a '<' used to hide
            # the rest of the line, and '<font size=40>' or a fake [FILTER]
            # line were drawn as formatting); the time WolfRAT read it.
            time_str = msg.get('time', '') or time.strftime('%H:%M:%S')
            formatted = _esc.escape(f"[{time_str}] {text}")
            self.chat_display.append(f"<span style='color: #a89830'>{formatted}</span>")

            # Manual mode: the chat log is all this WolfRAT does with chat.
            if manual_mode.quiet():
                continue
            # WolfRAT's own line handed back by the server: not a player's
            # words (the name guesses below would pin it on whoever it names).
            if msg.get('own'):
                continue
            # Who said it: a player on the server, matched by name (never the
            # words before a colon), or nobody - a console line, a wrapped tail
            # of someone's long line, a name no player here has.  Nobody's
            # lines are shown, never acted on.  ``said`` is the words after
            # the name, so a player's own name never trips the filter.
            speaker, said = chat_speaker.speaker_and_said(msg, self.server.players)
            if not speaker:
                continue

            # Check for auto-swap trigger: the WHOLE message (08 3.8: 'never
            # type !switch, it kills you' used to swap the speaker).
            if self.auto_swap_cb.isChecked():
                trigger = self.swap_trigger
                if trigger and said.strip().lower() == trigger:
                    player_name = speaker
                    # Find player in current player list
                    found = False
                    for p in self.server.players:
                        if speaker_is(p, player_name, self.server.players):
                            player_target = player_entry_from_legacy(p)
                            name = player_target.name
                            # Cooldown: ignore if this player triggered within last 2 minutes
                            now = time.time()
                            last_swap = self._swap_cooldowns.get(name.lower(), 0)
                            if self.coop_guard.blocks_swaps():
                                self._refuse_coop_switch(name, now)
                            elif now - last_swap < 120:
                                remaining = int(120 - (now - last_swap))
                                self.chat_display.append(
                                    f"<span style='color: #a89830'>[SWAP] {_esc.escape(name)} on cooldown ({remaining}s remaining)</span>")
                            elif name.lower() in self._swap_pending:
                                self.chat_display.append(
                                    f"<span style='color: #a89830'>[SWAP] {_esc.escape(name)} switch is already pending</span>"
                                )
                            else:
                                self._swap_pending.add(name.lower())
                                submit_admin(
                                    self,
                                    lambda player_target=player_target, player_name=name: self.server.swap_and_kill(
                                        player_target, player_name
                                    ),
                                    lambda _result, player_name=name, timestamp=now: self._swap_succeeded(
                                        player_name, timestamp
                                    ),
                                    f"Auto-swap {name}",
                                    lambda _message, player_name=name: self._swap_pending.discard(
                                        player_name.lower()
                                    ),
                                    automatic=True,
                                )
                            found = True
                            break
                    if not found:
                        self.chat_display.append(
                            f"<span style='color: #a89830'>[SWAP] Trigger detected but player '{_esc.escape(player_name)}' not found in player list</span>")

            # Bad words: whole words, in the words after the name only, and
            # the STRONGEST action once per line (08 3.2: three listed words
            # used to fire warn, kick and ban, with two announcements).
            hits = self._bad_words_in(said)
            if hits:
                strength = {'Warn': 0, 'Kick': 1, 'Ban': 2}
                word, action = max(hits, key=lambda hit: strength.get(hit[1], 0))
                if word:
                    player_name = speaker
                    # Find player in player list
                    player_target = None
                    display_name = player_name
                    for p in self.server.players:
                        if speaker_is(p, player_name, self.server.players):
                            player_target = player_entry_from_legacy(p)
                            display_name = player_target.name
                            break

                    self.chat_display.append(
                        f"<span style='color: #ff6040'>[FILTER] Bad word '{_esc.escape(word)}' from "
                        f"{_esc.escape(display_name)} - Action: {action}</span>")

                    if player_target is not None:
                        if action == 'Warn':
                            submit_admin(
                                self,
                                lambda player_target=player_target: self.server.warn_player(
                                    player_target, "Watch your language!"
                                ),
                                lambda _result, player_name=display_name: self.chat_display.append(
                                    f"<span style='color: #e8c840'>"
                                    f"[FILTER] Warning delivered to "
                                    f"{_esc.escape(player_name)}</span>"
                                ),
                                f"Warn {display_name} for bad language",
                                automatic=True,
                            )
                        elif action == 'Kick':
                            submit_admin(
                                self,
                                lambda player_target=player_target: self.server.punt_player(
                                    player_target, "Bad language"
                                ),
                                lambda _result, player_name=display_name: self._send_automod_announcement(
                                    f"{player_name} was kicked for bad language"
                                ),
                                f"Kick {display_name} for bad language",
                                automatic=True,
                            )
                        elif action == 'Ban':
                            # 08 3.1: WolfRAT's own ban list (name + address)
                            # then a kick, as the Players tab and !ban do (with
                            # the game's own ban when safe: game_ban.py).
                            bans_tab = getattr(self.server, '_bans_tab', None)
                            banned = False
                            if bans_tab is not None:
                                try:
                                    banned = bool(bans_tab.ban_now(
                                        display_name, reason=f"Bad language ({word})",
                                        added_by="Chat Bot filter", kind="both"))
                                except Exception as error:
                                    self.server._log(f"[FILTER] Could not ban {display_name}: {error}")
                            if not banned:
                                self.chat_display.append(
                                    f"<span style='color: #ff6040'>[FILTER] No ban list to add "
                                    f"{_esc.escape(display_name)} to: kicked only</span>")
                            outcome = "banned" if banned else "kicked"
                            submit_admin(
                                self,
                                (lambda player_target=player_target: game_ban.kick_after_ban(
                                    self.server, player_target, "Bad language"
                                )) if banned else (
                                lambda player_target=player_target: self.server.punt_player(
                                    player_target, "Bad language"
                                )),
                                lambda _result, player_name=display_name, outcome=outcome: self._send_automod_announcement(
                                    f"{player_name} was {outcome} for bad language"
                                ),
                                f"Ban {display_name} for bad language",
                                automatic=True,
                            )

            # Anti-Spam Check
            if self.spam_cb.isChecked():
                player_name = speaker
                if player_name and player_name != 'Server':
                    now = time.time()
                    # Cooldown: skip if this player was kicked in the last 30 seconds.
                    # continue, not return: this is inside the per-message loop,
                    # and returning here abandoned every later message in the
                    # batch, taking bad-word filtering and !commands with it.
                    last_kick = self._spam_kick_cooldowns.get(player_name.lower(), 0)
                    if now - last_kick < 30:
                        continue
                    history = self._player_chat_times.get(player_name.lower(), [])
                    window = self.spam_time_spin.value()
                    key = player_name.lower()
                    count = per_player.get(key, 1)
                    seen_count[key] = seen_count.get(key, 0) + 1
                    if count > 1 and gap > 0:
                        now = now_read - gap + gap * seen_count[key] / count
                    # keep only messages within the time window
                    history = [t for t in history if now - t <= window]
                    history.append(now)
                    self._player_chat_times[player_name.lower()] = history

                    if len(history) >= self.spam_msg_spin.value():
                        player_target = None
                        display_name = player_name
                        for p in self.server.players:
                            if speaker_is(p, player_name, self.server.players):
                                player_target = player_entry_from_legacy(p)
                                display_name = player_target.name
                                break

                        if player_target is not None:
                            player_key = player_name.lower()
                            if player_key in self._spam_kick_pending:
                                continue
                            self._spam_kick_pending.add(player_key)
                            submit_admin(
                                self,
                                lambda player_target=player_target: self.server.punt_player(
                                    player_target, "Chat spam"
                                ),
                                lambda _result, key=player_key, player_name=display_name, timestamp=now: self._spam_kick_succeeded(
                                    key, player_name, timestamp
                                ),
                                f"Kick {display_name} for chat spam",
                                lambda _message, key=player_key: self._spam_kick_pending.discard(
                                    key
                                ),
                                automatic=True,
                            )

        # Scroll to bottom
        cursor = self.chat_display.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.chat_display.setTextCursor(cursor)

    def _coop_settings_changed(self):
        self.coop_guard.enabled = self.coop_block_cb.isChecked()
        self._save_chat_config()

    def _refuse_coop_switch(self, name, now):
        import html as _esc
        self.chat_display.append(
            f"<span style='color: #ff6040'>[SWAP] {_esc.escape(name)} asked to switch - "
            f"refused, co-op map</span>"
        )
        key = name.lower()
        if now - self._coop_refused.get(key, 0) < 60:
            return  # told them already; don't let them spam the server chat
        self._coop_refused[key] = now
        # 08 3.18: a long name used to cut the line ('...on co-op map').
        self._send_automod_announcement(
            one_chat_line(f"{name}: {coop_guard.REFUSAL}", coop_guard.REFUSAL)
        )

    def _swap_succeeded(self, name, timestamp):
        key = name.lower()
        self._swap_pending.discard(key)
        self._swap_cooldowns[key] = timestamp
        import html as _esc
        self.chat_display.append(
            f"<span style='color: #e8c840'>[SWAP] {_esc.escape(name)} requested team switch - swapped and respawned</span>"
        )

    def _send_automod_announcement(self, message):
        if manual_mode.skip("Auto-moderation announcement"):
            return
        say_public(self, message, tone=chat_out.WARN,
                   context="Send auto-moderation announcement")

    def _spam_kick_succeeded(self, player_key, display_name, timestamp):
        self._spam_kick_pending.discard(player_key)
        self._spam_kick_cooldowns[player_key] = timestamp
        self._player_chat_times[player_key] = []
        import html as _esc
        self.chat_display.append(
            f"<span style='color: #ff6040'>[ANTI-SPAM] {_esc.escape(display_name)} kicked for spam</span>"
        )
        self._send_automod_announcement(
            f"{display_name} was kicked for spamming the chat"
        )


class StatsStore:
    """SQLite-backed persistent player stats (kills, deaths, KD, streaks)."""

    def __init__(self, runtime: DesktopRuntime | None = None):
        self.runtime = runtime or DesktopRuntime.production()
        self._db = None
        self._looked_at = {}   # name_lower -> monotonic time of the last update (death-loop guard)
        self._clock = time.monotonic
        self._init_db()

    def _db_path(self):
        return str(self.runtime.path("wolfrat_stats.db"))

    def _init_db(self):
        try:
            import sqlite3
            self._db = sqlite3.connect(self._db_path())
            self._db.execute('''
                CREATE TABLE IF NOT EXISTS players (
                    name TEXT NOT NULL,
                    name_lower TEXT PRIMARY KEY,
                    kills INTEGER DEFAULT 0,
                    deaths INTEGER DEFAULT 0,
                    kd REAL DEFAULT 0.0,
                    best_streak INTEGER DEFAULT 0,
                    last_seen TEXT,
                    baseline_k INTEGER DEFAULT 0,
                    baseline_d INTEGER DEFAULT 0
                )
            ''')
            self._db.commit()
            # Add baseline columns to existing databases
            try:
                self._db.execute('ALTER TABLE players ADD COLUMN baseline_k INTEGER DEFAULT 0')
                self._db.commit()
            except Exception:
                pass  # column already exists
            try:
                self._db.execute('ALTER TABLE players ADD COLUMN baseline_d INTEGER DEFAULT 0')
                self._db.commit()
            except Exception:
                pass  # column already exists
            # Migrate: if old table exists without name_lower, rebuild
            cols = [r[1] for r in self._db.execute('PRAGMA table_info(players)').fetchall()]
            if 'name_lower' not in cols:
                self._db.execute('DROP TABLE IF EXISTS players')
                self._db.commit()
                self._init_db()  # recreate with new schema
        except Exception as e:
            wire_log(f"[KD] could not open wolfrat_stats.db: {e}")

    def update_players(self, rows):
        """Several players' (name, kills, deaths, streak) in one write (10-sprees
        15: one commit per player per list stuttered the window)."""
        if not self._db:
            return
        for name, kills, deaths, streak in rows:
            self.update_player(name, kills, deaths, streak, commit=False)
        try:
            self._db.commit()
        except Exception as e:
            wire_log(f"[KD] could not save the kills / deaths: {e}")

    def update_player(self, name, kills, deaths, streak=0, commit=True):
        """Upsert a player's stats. Accumulates across map changes."""
        if not self._db or not name:
            return
        try:
            name_key = name.strip().lower()
            now = time.strftime('%Y-%m-%dT%H:%M:%S')

            # Check existing record
            existing = self._db.execute(
                'SELECT kills, deaths, baseline_k, baseline_d FROM players WHERE name_lower = ?',
                (name_key,)
            ).fetchone()

            looked = self._clock()
            gap = looked - self._looked_at.get(name_key, looked - 3600.0)
            self._looked_at[name_key] = looked
            if existing:
                old_k, old_d, old_bk, old_bd = existing
                # A new map is the server's kills OR deaths going down (04-players #16: a map
                # ended on 0 kills lost its deaths when only kills were watched).
                if kills < old_k - old_bk or deaths < old_d - old_bd:
                    wire_log(f"[KD] Map reset detected for {name}: server K={kills} D={deaths}, "
                             f"stored K={old_k} D={old_d} - setting the baseline to them")
                    old_bk = old_k
                    old_bd = old_d
                else:
                    # The spawn death loop (04-players #1): a jump in deaths the time since the
                    # last look can't hold is never added; the baseline takes it up.
                    from wolfrat.career import max_deaths
                    gained = deaths - (old_d - old_bd)
                    if gained > max_deaths(gap):
                        wire_log(f"[KD] {name}: deaths jumped by {gained} in {gap:.0f} s "
                                 f"(spawn death loop?) - not added")
                        old_bd -= gained
                # Accumulated = baseline + current server stats
                total_k = old_bk + kills
                total_d = old_bd + deaths
            else:
                total_k = kills
                total_d = deaths
                old_bk = 0
                old_bd = 0

            kd = round(total_k / total_d, 2) if total_d > 0 else float(total_k)
            self._db.execute('''
                INSERT INTO players (name, name_lower, kills, deaths, kd, best_streak, last_seen, baseline_k, baseline_d)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name_lower) DO UPDATE SET
                    name = ?,
                    kills = ?,
                    deaths = ?,
                    kd = ?,
                    best_streak = MAX(players.best_streak, ?),
                    last_seen = ?,
                    baseline_k = ?,
                    baseline_d = ?
            ''', (name, name_key, total_k, total_d, kd, streak, now, old_bk, old_bd,
                  name, total_k, total_d, kd, streak, now, old_bk, old_bd))
            if commit:
                self._db.commit()
        except Exception as e:
            wire_log(f"[KD] could not save {name}'s kills / deaths: {e}")

    def note_restored(self, name, kills, deaths):
        """A rejoining player's score just went back (keep_stats).  Their rejoin at
        zero looked like a map reset, so move the baseline: the lifetime total
        already holds those kills and must not count them twice."""
        if not self._db or not name:
            return
        try:
            name_key = name.strip().lower()
            existing = self._db.execute(
                'SELECT kills, deaths FROM players WHERE name_lower = ?', (name_key,)
            ).fetchone()
            if existing:
                self._db.execute(
                    'UPDATE players SET baseline_k = ?, baseline_d = ? WHERE name_lower = ?',
                    (existing[0] - kills, existing[1] - deaths, name_key))
                self._db.commit()
        except Exception as e:
            wire_log(f"[KD] could not move {name}'s baseline after a restore: {e}")

    def get_player(self, name):
        """Look up a player by name (case-insensitive). Returns dict or None."""
        if not self._db or not name:
            return None
        try:
            name_key = name.strip().lower()
            row = self._db.execute(
                'SELECT name, kills, deaths, kd, best_streak, last_seen FROM players WHERE name_lower = ?',
                (name_key,)
            ).fetchone()
            if row:
                return {
                    'name': row[0], 'kills': row[1], 'deaths': row[2],
                    'kd': row[3], 'best_streak': row[4], 'last_seen': row[5]
                }
        except Exception as e:
            wire_log(f"[KD] could not look up {name}: {e}")
        return None

    def get_top_players(self, limit=10):
        """Return top players by kills."""
        if not self._db:
            return []
        try:
            rows = self._db.execute(
                'SELECT name, kills, deaths, kd FROM players ORDER BY kills DESC LIMIT ?',
                (limit,)
            ).fetchall()
            return [{'name': r[0], 'kills': r[1], 'deaths': r[2], 'kd': r[3]} for r in rows]
        except Exception:
            return []

    def get_player_count(self):
        """Total tracked players."""
        if not self._db:
            return 0
        try:
            return self._db.execute('SELECT COUNT(*) FROM players').fetchone()[0]
        except Exception:
            return 0

    @property
    def is_open(self):
        return self._db is not None

    def close(self):
        """Close the owned SQLite connection. Safe to call repeatedly."""

        if self._db is None:
            return
        self._db.close()
        self._db = None


DEFAULT_WELCOME = "Welcome to the server, {player}! Enjoy your stay."
PREVIEW_NAME = "Badger"             # the fixed name every WolfRAT preview uses (Dale)
WELCOME_DELAY_MS = 40000            # a welcome 40 s after the player appears
WELCOME_RETRY_MS = 10000            # one tried again after a lost link
WELCOME_KEEP_SECONDS = 600          # ... for up to 10 minutes
MESSAGE_LOG_LINES = 1000            # Message Log / Spree Activity Log caps (09 #18, 10 #17)
WELCOMED_ROWS = 200                 # 'Recently welcomed' rows kept
_PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")


def unknown_placeholders(text, known) -> list:
    """The {...} in ``text`` that are not one of ``known`` (sent as typed)."""
    return [p for p in _PLACEHOLDER_RE.findall(str(text or "")) if p not in known]


def cap_log(widget, lines=MESSAGE_LOG_LINES):
    """A QTextEdit / QPlainTextEdit keeps its last ``lines`` lines only."""
    widget.document().setMaximumBlockCount(lines)


class MessagesTab(QWidget):
    """Server messaging - direct, recurring, and welcome messages."""

    def __init__(
        self,
        server: ServerManager,
        stats_store: StatsStore = None,
        runtime: DesktopRuntime | None = None,
    ):
        super().__init__()
        self.server = server
        self.runtime = runtime or DesktopRuntime.production()
        self._admin_futures = QtAdminDispatcher(
            parent=self, error_sink=self.server._log
        )
        self.stats_store = stats_store
        self._recurring_messages = []
        self._recurring_index = 0
        self._recurring_timer = QTimer(self)
        self._recurring_timer.timeout.connect(self._send_next_recurring)
        # A tick that found no connection: the line goes out on the next
        # player list (= connected again), once; nothing piles up (09 #13).
        self._recurring_waiting = False
        # 'Seen' = welcomed (or decided never to be): lower-case names, kept per
        # server (09 #20).  Names saved before that are seen on every server.
        self._seen_legacy = set()
        self._seen_by_server = {}
        # Welcomes on their way (not seen until sent), names whose welcome the
        # server refused this run, names whose where-from line was queued.
        self._welcome_pending = set()
        self._welcome_refused = set()
        self._country_queued = set()
        # Join detection (review 2026-12-15, 09 #6 / #7 / #8 / #12): a welcome
        # goes to a player who ARRIVES, never to everyone already on the server
        # when WolfRAT starts, switches server, or the Manual question is
        # answered 'Full'.
        self._join_clock = time.monotonic
        self._joins = private_welcome.JoinWatch(
            lambda: self._join_clock(), warmup=private_welcome.JOIN_WARMUP_SECONDS)
        self._present = set()           # the latest player list
        self._had_list = False
        self._server_key = None
        self._welcome_gen = 0           # bumped on a server switch: old timers do nothing
        self._welcome_retry = {}        # name -> since: link lost / not on the list when due
        self._held_joins = {}           # name -> since: arrived while the question was up
        self._welcome_due = {}          # server key -> names owed a welcome (kept over a restart)
        self._carried = set()           # owed from before this start, this server
        self._welcome_enabled = True
        self._welcome_message = DEFAULT_WELCOME
        self._kd_enabled = True
        self._player_stats = {}
        self._recurring_interval_idx = 2
        self._recurring_running = False
        self._country_enabled = False
        self._country_message = join_country.DEFAULT_TEMPLATE
        self._country_vpn_enabled = False
        self._country_vpn_message = join_country.DEFAULT_VPN_TEMPLATE
        self.bans_tab = None      # set by the main window; the country line reads its checks
        self.country = join_country.CountryAnnouncer(
            connection=lambda name: self.bans_tab.connection_for(name) if self.bans_tab else ("", None),
            request=lambda name: self.bans_tab.look_up(name) if self.bans_tab else None,
            say=self._send_country,
            log=lambda text: self.log_text.append(f"[{time.strftime('%H:%M:%S')}] {text}"),
            present=self._still_here,
        )
        self._country_timer = QTimer(self)
        self._country_timer.timeout.connect(self._country_tick)
        self._load_config()
        self._apply_country_settings()
        self._build_ui()
        # Auto-start recurring messages if they were running
        if self._recurring_running and self._recurring_messages:
            self._toggle_recurring()

    def _config_path(self):
        return str(self.runtime.path("wolfrat_messages.json"))

    _MESSAGES_LABEL = "Messages settings (wolfrat_messages.json)"

    def _load_config(self):
        """safe_store + one check per value (review-1215 09-messages 3 / 4,
        17-core pattern 1): a damaged file is kept aside and the owner told
        (the start-up save waits for that message); one wrong value falls back
        to its own default and the rest are kept."""
        cfg = safe_store.load_data(self._config_path(), label=self._MESSAGES_LABEL)
        if not cfg:
            return
        label = self._MESSAGES_LABEL
        pick = safe_store.pick
        self._recurring_messages = safe_store.str_list(cfg.get('recurring'))
        self._recurring_index = pick(cfg, 'recurring_index', 0, int, lo=0, hi=100000, label=label)
        # Same default as a first start (09 #4): a file that lacks the key
        # came from a hand edit, and the welcome only greets arrivals now.
        self._welcome_enabled = pick(cfg, 'welcome_enabled', True, bool, label=label)
        self._welcome_message = pick(cfg, 'welcome_msg', self._welcome_message, str, label=label)
        self._seen_legacy = {n.lower() for n in safe_store.str_list(cfg.get('seen_players'))}
        for field, target in (('seen_by_server', self._seen_by_server),
                              ('welcome_due', self._welcome_due)):
            value = cfg.get(field)
            if isinstance(value, dict):
                for key, names in value.items():
                    target[str(key)] = set(safe_store.str_list(names))
        self._kd_enabled = pick(cfg, 'kd_enabled', True, bool, label=label)
        self._recurring_interval_idx = pick(cfg, 'recurring_interval_idx', 2, int, lo=0, hi=5, label=label)
        self._recurring_running = pick(cfg, 'recurring_running', False, bool, label=label)
        self._country_enabled = pick(cfg, 'country_enabled', False, bool, label=label)
        self._country_message = pick(cfg, 'country_msg', '', str, label=label) or self._country_message
        self._country_vpn_enabled = pick(cfg, 'country_vpn_enabled', False, bool, label=label)
        self._country_vpn_message = pick(cfg, 'country_vpn_msg', '', str, label=label) or self._country_vpn_message

    def _save_config(self):
        try:
            # Safely grab UI values if they exist yet
            interval_idx = self.interval_combo.currentIndex() if hasattr(self, 'interval_combo') else getattr(self, '_recurring_interval_idx', 2)
            is_running = self._recurring_timer.isActive() if hasattr(self, '_recurring_timer') else getattr(self, '_recurring_running', False)

            due = {key: set(names) for key, names in self._welcome_due.items()}
            if self._server_key is not None:
                due[self._server_key] = (set(self._welcome_pending) | set(self._welcome_retry)
                                         | set(self._carried))
            cfg = {
                'recurring': self._recurring_messages,
                'recurring_index': self._recurring_index,
                'welcome_enabled': self._welcome_enabled,
                'welcome_msg': self._welcome_message,
                'seen_players': sorted(self._seen_legacy),
                'seen_by_server': {key: sorted(names)
                                   for key, names in self._seen_by_server.items() if names},
                'welcome_due': {key: sorted(names) for key, names in due.items() if names},
                'kd_enabled': self._kd_enabled,
                'recurring_interval_idx': interval_idx,
                'recurring_running': is_running,
                'country_enabled': self._country_enabled,
                'country_msg': self._country_message,
                'country_vpn_enabled': self._country_vpn_enabled,
                'country_vpn_msg': self._country_vpn_message,
            }
        except Exception:
            return
        safe_store.save(self._config_path(), cfg, label=self._MESSAGES_LABEL)

    def _build_ui(self):
        # Three pages (Dale, 2026-11-21: "split that ... rather than having to
        # scroll everywhere"): Welcome (first-time joiners, where they're
        # from, the VPN line), Private welcome, and Recurring messages last
        # (the least used). The message log stays underneath. Player stats
        # (KD tracking) moved to the Sprees tab; its setting is still kept
        # here, see set_stats_tracking.
        main_layout = QVBoxLayout(self)

        # The log first: the pages can write to it while they are built.
        log_group = QGroupBox("Message Log")
        log_layout = QVBoxLayout()
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumHeight(120)
        cap_log(self.log_text)
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)

        self.pages = QTabWidget()
        welcome_area, welcome_page = scroll_column()
        private_area, private_page = scroll_column()
        recur_area, recur_page = scroll_column()
        self.pages.addTab(welcome_area, "Welcome")
        self.pages.addTab(private_area, "Private welcome")
        self.pages.addTab(recur_area, "Recurring messages")
        main_layout.addWidget(self.pages, 1)

        # --- Recurring messages ---
        recur_group = QGroupBox("Recurring Messages (rotates through list)")
        recur_layout = QVBoxLayout()

        self.recur_list = QListWidget()
        for msg in self._recurring_messages:
            self.recur_list.addItem(msg)
        recur_layout.addWidget(self.recur_list)

        # Add/remove
        add_layout = QHBoxLayout()
        self.recur_input = QLineEdit()
        add_layout.addWidget(self.recur_input)
        add_btn = QPushButton("Add")
        add_btn.clicked.connect(self._add_recurring)
        add_layout.addWidget(add_btn)
        del_btn = QPushButton("Remove")
        del_btn.clicked.connect(self._remove_recurring)
        add_layout.addWidget(del_btn)
        recur_layout.addLayout(add_layout)
        # Characters the game has no letter for (curly quotes from Word, long
        # dashes): said before Add what will be sent instead (review 2026-12-15).
        self.recur_text_warn = _text_warning_label()
        recur_layout.addWidget(self.recur_text_warn)
        self.recur_input.textChanged.connect(self._show_recur_warning)
        # As players see it, with a Colours button (09 #9: these boxes had none).
        recur_preview_row = QHBoxLayout()
        self.recur_preview = ChatPreview()
        recur_preview_row.addWidget(self.recur_preview, 1)
        recur_colours_btn = QPushButton("Colours...")
        recur_colours_btn.clicked.connect(lambda: show_colour_codes(self))
        recur_preview_row.addWidget(recur_colours_btn)
        recur_layout.addLayout(recur_preview_row)

        # Timer controls
        timer_layout = QHBoxLayout()
        timer_layout.addWidget(QLabel("Send every:"))
        self.interval_combo = QComboBox()
        self.interval_combo.addItems(["5 minutes", "10 minutes", "15 minutes", "30 minutes", "45 minutes", "60 minutes"])
        self.interval_combo.setCurrentIndex(getattr(self, '_recurring_interval_idx', 2))
        self.interval_combo.currentIndexChanged.connect(self._on_interval_changed)
        timer_layout.addWidget(self.interval_combo)

        self.start_recur_btn = QPushButton("Start")
        self.start_recur_btn.clicked.connect(self._toggle_recurring)
        timer_layout.addWidget(self.start_recur_btn)

        self.recur_status = QLabel("Stopped")
        self.recur_status.setStyleSheet("color: #6a6a20;")
        timer_layout.addWidget(self.recur_status)
        recur_layout.addLayout(timer_layout)

        recur_group.setLayout(recur_layout)
        recur_page.addWidget(recur_group)
        recur_page.addStretch(1)

        # --- Welcome messages ---
        welcome_group = QGroupBox("Welcome Messages (first-time joiners)")
        welcome_layout = QVBoxLayout()

        self.welcome_cb = QCheckBox("Enable welcome messages")
        self.welcome_cb.setChecked(self._welcome_enabled)
        self.welcome_cb.toggled.connect(self._toggle_welcome)
        welcome_layout.addWidget(self.welcome_cb)

        welcome_layout.addWidget(QLabel("Welcome message ({player} = player name):"))
        self.welcome_input = QLineEdit(self._welcome_message)
        self.welcome_input.textChanged.connect(self._update_welcome_msg)
        welcome_layout.addWidget(self.welcome_input)
        self.welcome_text_warn = _text_warning_label()
        welcome_layout.addWidget(self.welcome_text_warn)
        self.welcome_input.textChanged.connect(lambda _text: self._show_welcome_warning())
        welcome_preview_row = QHBoxLayout()
        self.welcome_preview = ChatPreview()
        welcome_preview_row.addWidget(self.welcome_preview, 1)
        welcome_colours_btn = QPushButton("Colours...")
        welcome_colours_btn.clicked.connect(lambda: show_colour_codes(self))
        welcome_preview_row.addWidget(welcome_colours_btn)
        welcome_layout.addLayout(welcome_preview_row)

        # Second line: where they're from, read from the Bans tab's connection checks.
        self.country_cb = QCheckBox("Then say where they're from (a second line everyone sees)")
        self.country_cb.setChecked(self._country_enabled)
        self.country_cb.toggled.connect(self._country_edited)
        welcome_layout.addWidget(self.country_cb)
        self.country_input = QLineEdit(self._country_message)
        self.country_input.setMaxLength(CHAT_MAX_LEN)
        self.country_input.setPlaceholderText(join_country.DEFAULT_TEMPLATE)
        self.country_input.textChanged.connect(self._country_edited)
        welcome_layout.addWidget(self.country_input)
        country_hint = QLabel(
            "{place} = Scotland / England / Wales for UK players, \"Texas, United States\" "
            "for others ({country} and {region} work too). Uses the Bans tab's connection "
            "check, so no extra lookups; needs the game server on this PC."
        )
        country_hint.setWordWrap(True)
        country_hint.setStyleSheet("color: #6a6a30; font-size: 8pt;")
        welcome_layout.addWidget(country_hint)
        self.country_vpn_cb = QCheckBox("VPN players: say this instead of keeping quiet")
        self.country_vpn_cb.setChecked(self._country_vpn_enabled)
        self.country_vpn_cb.toggled.connect(self._country_edited)
        welcome_layout.addWidget(self.country_vpn_cb)
        self.country_vpn_input = QLineEdit(self._country_vpn_message)
        self.country_vpn_input.setMaxLength(CHAT_MAX_LEN)
        self.country_vpn_input.setPlaceholderText(join_country.DEFAULT_VPN_TEMPLATE)
        self.country_vpn_input.textChanged.connect(self._country_edited)
        welcome_layout.addWidget(self.country_vpn_input)
        self.country_text_warn = _text_warning_label()
        welcome_layout.addWidget(self.country_text_warn)
        for box in (self.country_input, self.country_vpn_input):
            box.textChanged.connect(lambda _text: _show_text_warning(
                self.country_text_warn,
                f"{self.country_input.text()} {self.country_vpn_input.text()}"))
        self.country_last = QLabel("Last: nobody new yet.")
        self.country_last.setWordWrap(True)
        self.country_last.setStyleSheet("color: #e8c840;")
        welcome_layout.addWidget(self.country_last)
        self._country_edited()
        # The lines Dale types follow the Chat tab's long-chat tick box (the
        # where-from boxes too, 09 #19).
        self._follow_chat_limit(chat_limit())
        on_chat_limit_changed(self._follow_chat_limit)

        welcome_layout.addWidget(QLabel("Recently welcomed:"))
        self.welcome_log = QListWidget()
        self.welcome_log.setMaximumHeight(100)
        welcome_layout.addWidget(self.welcome_log)

        welcome_group.setLayout(welcome_layout)
        welcome_page.addWidget(welcome_group)
        welcome_page.addStretch(1)

        # --- Private welcome (only the joiner sees it; private-line helper) ---
        self.private_welcome = PrivateWelcomePanel(
            self.runtime.path("wolfrat_private_welcome.json"),
            self._game_server_dir,
            log=lambda text: self.log_text.append(f"[{time.strftime('%H:%M:%S')}] {text}"),
        )
        private_page.addWidget(self.private_welcome)

        main_layout.addWidget(log_group)

    def _add_recurring(self):
        msg = self.recur_input.text().strip()
        if msg and chat_markup.visible(msg).strip() and msg not in self._recurring_messages:
            self._recurring_messages.append(msg)
            self.recur_list.addItem(msg)
            self.recur_input.clear()
            self._save_config()

    def _remove_recurring(self):
        row = self.recur_list.currentRow()
        if row >= 0:
            self._recurring_messages.pop(row)
            self.recur_list.takeItem(row)
            count = len(self._recurring_messages)
            if count:
                # The line that was next stays next.
                position = self._recurring_index % (count + 1)
                if row < position:
                    position -= 1
                self._recurring_index = position % count
            else:
                self._recurring_index = 0
                if self._recurring_timer.isActive():
                    self._toggle_recurring()          # nothing left to send: Stopped
            self._save_config()

    def _welcome_row(self, text):
        self.welcome_log.addItem(f"[{time.strftime('%H:%M:%S')}] {text}")
        while self.welcome_log.count() > WELCOMED_ROWS:
            self.welcome_log.takeItem(0)

    def _line_notes(self, text, known=()):
        """What the owner should know about a line he typed, before it is sent:
        letters the game hasn't got, {...} that is not a placeholder, and a
        line that goes out as two (with a 16-letter name)."""
        notes = []
        problem = wire_text.problem(text) if str(text or "").strip() else ""
        if problem:
            notes.append(problem)
        unknown = unknown_placeholders(text, known)
        if unknown:
            notes.append(f"{', '.join(unknown)} is not a placeholder here: it is sent as typed.")
        sample = str(text or "")
        for placeholder in known:
            sample = sample.replace(placeholder, "X" * 16)
        limit = chat_limit()
        length = len(chat_markup.visible(sample)) if limit <= CHAT_MAX_LEN else len(
            chat_out.coloured(sample, chat_out.WELCOME))
        if sample.strip() and length > limit:
            named = " with a 16-letter name" if known and any(p in text for p in known) else ""
            notes.append(f"{length} characters{named}, more than this server's {limit}: "
                         "it goes out as two lines.")
        return notes

    def _show_welcome_warning(self):
        """Under the welcome box, as it is typed (09 #2 / #15)."""
        if not hasattr(self, 'welcome_text_warn'):
            return
        text = self.welcome_input.text()
        notes = []
        if not text.strip() or not chat_markup.visible(text).strip():
            if self._welcome_enabled:
                notes.append("The box is empty: nobody is welcomed until you type a line.")
        else:
            notes = self._line_notes(text, ("{player}",))
        self.welcome_text_warn.setText(" ".join(notes))
        self.welcome_text_warn.setVisible(bool(notes))
        preview = getattr(self, 'welcome_preview', None)
        if preview is not None:
            # The welcome's own colour when the line has none (green, chat_out).
            preview.show_line(chat_out.coloured(
                wire_text.fold(text.replace('{player}', PREVIEW_NAME)), chat_out.WELCOME)
                if text.strip() else "")

    def _show_recur_warning(self, text):
        notes = self._line_notes(text) if str(text or "").strip() else []
        self.recur_text_warn.setText(" ".join(notes))
        self.recur_text_warn.setVisible(bool(notes))
        preview = getattr(self, 'recur_preview', None)
        if preview is not None:
            preview.show_line(chat_out.coloured(wire_text.fold(text), chat_out.INFO)
                              if str(text or "").strip() else "")

    def _on_interval_changed(self):
        self._save_config()
        if self._recurring_timer.isActive():
            intervals = {0: 300000, 1: 600000, 2: 900000, 3: 1800000, 4: 2700000, 5: 3600000}
            ms = intervals.get(self.interval_combo.currentIndex(), 600000)
            self._recurring_timer.start(ms)
            self.refresh_recur_status()

    def refresh_recur_status(self):
        """'Active - every N min'; '(held: Manual mode)' while quiet (06-settings M5)."""
        if not self._recurring_timer.isActive():
            return
        text = f"Active - every {self.interval_combo.currentText()}"
        if manual_mode.quiet():
            text += " (held: Manual mode, nothing is sent)"
        self.recur_status.setText(text)

    def _toggle_recurring(self):
        if self._recurring_timer.isActive():
            self._recurring_timer.stop()
            self._recurring_waiting = False
            self.start_recur_btn.setText("Start")
            self.recur_status.setText("Stopped")
            self.recur_status.setStyleSheet("color: #6a6a20;")
            self._save_config()
        else:
            if not self._recurring_messages:
                self.log_text.append("[{0}] No recurring messages to send".format(time.strftime('%H:%M:%S')))
                return
            intervals = {0: 300000, 1: 600000, 2: 900000, 3: 1800000, 4: 2700000, 5: 3600000}  # 5, 10, 15, 30, 45, 60 min in ms
            ms = intervals.get(self.interval_combo.currentIndex(), 600000)
            self._recurring_timer.start(ms)
            self.start_recur_btn.setText("Stop")
            self.refresh_recur_status()
            self.recur_status.setStyleSheet("color: #e8c840; font-weight: bold;")
            self._save_config()
            # The first one now - or, at start-up before the link is up, as soon
            # as it is (09 #13: it used to fail into the Console at once).
            self._send_next_recurring()

    def _send_next_recurring(self):
        if not self._recurring_messages:
            return
        if manual_mode.skip("Timed messages"):
            return
        if not getattr(self.server, "is_connected", True):
            # No link (starting, a map change, a drop): this tick's line waits
            # for the next player list; later ticks add nothing (09 #13).
            if not self._recurring_waiting:
                self.log_text.append(
                    f"[{time.strftime('%H:%M:%S')}] Timed messages: not connected - the "
                    "next line goes out when WolfRAT is connected again")
            self._recurring_waiting = True
            return
        self._recurring_waiting = False
        msg = self._recurring_messages[self._recurring_index % len(self._recurring_messages)]
        say_public(
            self, msg, tone=chat_out.INFO, context="Send recurring message",
            on_sent=lambda _line: self._recurring_sent(msg),
            on_failed=lambda reason: self._recurring_failed(msg, reason),
        )

    def _recurring_sent(self, message):
        self.log_text.append(
            f"[{time.strftime('%H:%M:%S')}] RECURRING: {message}"
        )
        self._recurring_index += 1
        self._save_config()         # the place in the rotation survives a restart (09 #13)

    def _recurring_failed(self, message, reason):
        """One line the server (or the check before it) refused must not stop
        the rotation for good (review 2026-12-15, 09 #1): move on to the next
        line.  Only a lost connection tries the same line again next time."""
        outcome = send_outcome(reason)
        retry = outcome == UNSENT
        if outcome == MAYBE_SENT:
            # In flight when the answer was late / the link dropped: it may
            # be on screen.  Counted as sent, never repeated (verify V1b).
            self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] RECURRING (no answer, may have been shown): "
                f"{message} - {reason}")
        else:
            self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] RECURRING not sent: {message} - {reason}"
                + (" (tried again when connected)" if retry else ""))
        if retry and self._recurring_timer.isActive():
            self._recurring_waiting = True          # once, on the next player list
        if not retry:
            self._recurring_index += 1
            self._save_config()

    def _game_server_dir(self) -> str:
        weather_tab = getattr(self.server, '_weather_tab', None)
        return weather_tab._server_dir() if weather_tab is not None else ""

    def _toggle_welcome(self, checked):
        self._welcome_enabled = checked
        self._save_config()
        self._show_welcome_warning()

    def _follow_chat_limit(self, limit):
        # Never below what the box already holds: Qt cuts the text to a new
        # max length, and that would save a chopped welcome. Longer lines are
        # split into lines that fit when they are sent.
        self.recur_input.setMaxLength(max(limit, len(self.recur_input.text())))
        self.recur_input.setPlaceholderText(f"Add a recurring message (max {limit} chars)...")
        self.welcome_input.setMaxLength(max(limit, len(self.welcome_input.text())))
        # The where-from line too (09 #19): its place is picked to fit the line
        # this server shows (the colour code counts on a long-chat server).
        for box in (self.country_input, self.country_vpn_input):
            box.setMaxLength(max(limit, len(box.text())))
        self.country.limit = limit if limit <= CHAT_MAX_LEN else limit - len(
            chat_out.coloured("", chat_out.WELCOME))
        self._show_welcome_warning()
        self._show_recur_warning(self.recur_input.text())

    def _update_welcome_msg(self, text):
        self._welcome_message = text
        self._save_config()

    def set_stats_tracking(self, on):
        """Player Stats, the first box on the Sprees tab (moved there
        2026-11-21). The setting stays in this tab's config as 'kd_enabled',
        beside the stats store that !kd reads, so nobody's choice is lost."""
        self._kd_enabled = bool(on)
        self._save_config()

    def _country_edited(self, *_args):
        if not hasattr(self, 'country_vpn_input'):
            return
        self._country_enabled = self.country_cb.isChecked()
        self._country_message = self.country_input.text().strip() or join_country.DEFAULT_TEMPLATE
        self._country_vpn_enabled = self.country_vpn_cb.isChecked()
        self._country_vpn_message = self.country_vpn_input.text().strip() or join_country.DEFAULT_VPN_TEMPLATE
        self.country_input.setEnabled(self._country_enabled)
        self.country_vpn_cb.setEnabled(self._country_enabled)
        self.country_vpn_input.setEnabled(self._country_enabled and self._country_vpn_enabled)
        self._apply_country_settings()
        if not self._country_enabled:
            self.country.clear()
        self._save_config()

    def _apply_country_settings(self):
        self.country.template = self._country_message
        self.country.mention_vpn = self._country_vpn_enabled
        self.country.vpn_template = self._country_vpn_message

    def _country_tick(self):
        self.country.tick()
        if self.country.last and hasattr(self, 'country_last'):
            self.country_last.setText(f"Last: {self.country.last}")
        if not self.country.pending():
            self._country_timer.stop()

    def _send_country(self, text):
        """False when the line was held or refused at once (the where-from
        'Last:' line then says 'not sent', never 'said')."""
        if manual_mode.skip("Where-from line"):
            return False
        return say_public(
            self, text, tone=chat_out.WELCOME, context="Send where-from line",
            on_failed=lambda reason: self._country_failed(text, reason),
        )

    def _country_failed(self, text, reason):
        self.country.last = f'not sent "{text}" - {reason}'
        self.log_text.append(
            f"[{time.strftime('%H:%M:%S')}] Where from not sent: {text} - {reason}")
        if hasattr(self, 'country_last'):
            self.country_last.setText(f"Last: {self.country.last}")

    # ---- first-time joiners ------------------------------------------------
    def _key(self):
        return self._server_key if self._server_key is not None else ""

    def _is_seen(self, name):
        low = str(name).lower()
        return low in self._seen_legacy or low in self._seen_by_server.get(self._key(), ())

    def _mark_seen(self, name):
        self._seen_by_server.setdefault(self._key(), set()).add(str(name).lower())
        self._carried.discard(name)
        self._welcome_retry.pop(name, None)

    def _still_here(self, name):
        """On the latest player list (True before the first list: tests, and a
        line queued by hand)."""
        return not self._had_list or name in self._present

    def _note_server(self):
        """The server WolfRAT reads now (manual_mode's key, set before the
        socket opens).  A different one: its players are 'already here', and
        welcomes queued for the old server's players are dropped."""
        key = manual_mode.state.key or ""
        if key == self._server_key:
            return
        first = self._server_key is None
        if not first:
            self._welcome_due[self._server_key] = (
                set(self._welcome_pending) | set(self._welcome_retry) | set(self._carried))
            self._welcome_gen += 1
            self._welcome_pending.clear()
            self._welcome_retry.clear()
            self._held_joins.clear()
            self._welcome_refused.clear()
            self._country_queued.clear()
            self.country.clear()
            self._joins.reset()
            self._present = set()
            self.private_welcome.server_changed()
            self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] Another server: players already on it are "
                "not welcomed, only players who join from now on")
        self._server_key = key
        self._carried = set(self._welcome_due.pop(key, set()))

    def check_new_players(self, players):
        """Called with every player list (5 s): welcome players who ARRIVE.

        Review 2026-12-15 (09 #6 / #7 / #8 / #12 / #13 / #20):
          * the lists of the first 30 s after WolfRAT starts or switches server
            are 'already here' (no burst of welcomes on a first start, after a
            restart while players load back, or after the Manual question);
          * back within 10 minutes is the same visit (a map change, a reconnect);
          * a welcome promised before a restart is still given once;
          * seen only once sent; a lost link tries again for 10 minutes.
        """
        self._note_server()
        self.private_welcome.players_updated(players)   # every join, its own page
        names = []
        for p in players:
            name = str(p.get('name', '') or '').strip()
            if name and name not in names:
                names.append(name)
        self._present = set(names)
        self._had_list = True
        joined = self._joins.update(names)
        if self._recurring_waiting and self._recurring_timer.isActive():
            self._send_next_recurring()                 # connected again: the waiting line
        now = self._join_clock()
        arrivals = list(joined)
        # Owed from before a restart: still here, so give it now (once).
        for name in names:
            if name in self._carried and name not in arrivals:
                arrivals.append(name)
        if not self._joins.learning():
            self._carried &= self._present          # gone while WolfRAT was down: next visit
        for name, since in list(self._welcome_retry.items()):
            if now - since > WELCOME_KEEP_SECONDS:
                self._welcome_retry.pop(name, None)
            elif name in self._present and name not in arrivals:
                arrivals.append(name)
        if not (self._welcome_enabled or self._country_enabled):
            self._welcome_retry.clear()
            self._carried.clear()
            return
        if manual_mode.state.mode == manual_mode.UNDECIDED:
            # The question is up: hold who ARRIVES (never who was already
            # here); a 'Full' answer welcomes them, 'Manual' marks them seen.
            for name in arrivals:
                self._held_joins.setdefault(name, now)
            return
        for name, since in list(self._held_joins.items()):
            if name in self._present and now - since <= WELCOME_KEEP_SECONDS and name not in arrivals:
                arrivals.append(name)
        self._held_joins.clear()
        for name in arrivals:
            retry = name in self._welcome_retry
            self._arrived(name, WELCOME_RETRY_MS if retry else WELCOME_DELAY_MS)

    def _arrived(self, name, delay_ms):
        if (self._is_seen(name) or name in self._welcome_pending
                or name in self._welcome_refused):
            self._carried.discard(name)
            return
        if manual_mode.skip("Welcome messages"):
            # The other WolfRAT welcomes him: seen here too.
            self._mark_seen(name)
            self._save_config()
            return
        if self._country_enabled and name not in self._country_queued:
            # Once a run: a welcome tried again after a lost link does
            # not repeat the where-from line.
            self._country_queued.add(name)
            if self.bans_tab is not None and self.bans_tab.returning_player(name):
                self.log_text.append(
                    f"[{time.strftime('%H:%M:%S')}] Where from: {name} - skipped, "
                    "the Bans tab has seen them before"
                )
            else:
                # After the welcome (40 s), so the two lines arrive in order.
                self.country.queue(name, delay_ms / 1000 + 2 if self._welcome_enabled else 40)
                if not self._country_timer.isActive():
                    self._country_timer.start(2000)
        if not self._welcome_enabled:
            self._mark_seen(name)
            self._save_config()
            return
        # Seen (and saved) only once the welcome went out (review
        # 2026-12-15, 09 #2 / #5): a refused line no longer marks him
        # as welcomed for good.
        self._welcome_retry.pop(name, None)
        self._welcome_pending.add(name)
        self._save_config()                  # owed, even over a restart
        self._welcome_row(f"{name} (sending in {delay_ms // 1000}s)")
        self.log_text.append(f"[{time.strftime('%H:%M:%S')}] WELCOME QUEUED: {name}")
        timer = QTimer(self)
        timer.setSingleShot(True)
        generation = self._welcome_gen
        timer.timeout.connect(lambda n=name, g=generation: self._welcome_due_now(n, g))
        timer.timeout.connect(timer.deleteLater)
        timer.start(delay_ms)

    def _welcome_text(self, name):
        # A '<' in a name would start a colour code in the line (09 #16).
        return self._welcome_message.replace('{player}', chat_markup.safe_name(name))

    def _welcome_due_now(self, name, generation):
        if generation != self._welcome_gen or name not in self._welcome_pending:
            return                                # another server since, or done
        self._send_welcome(self._welcome_text(name), name)

    def _send_welcome(self, msg, name):
        """Actually send the welcome message after the delay."""
        if manual_mode.skip("Welcome messages"):
            # Held, not refused: the other WolfRAT welcomes him.
            self._welcome_pending.discard(name)
            self._mark_seen(name)
            self._save_config()
            return
        if not self._still_here(name):
            # Not on the latest list (09 #8): left, or the list is between
            # maps.  Not welcomed and not seen; if he is still about within
            # 10 minutes it goes then, otherwise at his next visit.
            self._welcome_pending.discard(name)
            self._welcome_retry[name] = self._join_clock()
            self._welcome_row(f"{name} (not on the server when due - waits)")
            return
        say_public(
            self, msg, tone=chat_out.WELCOME, context=f"Send welcome to {name}",
            about=name,
            on_sent=lambda _line: self._welcome_sent(name),
            on_failed=lambda reason: self._welcome_failed(name, reason),
        )

    def _welcome_failed(self, name, reason):
        """Not welcomed: never marked as seen.  A lost connection (map change)
        tries again on a later player list (for 10 minutes); a refused text is
        not tried again until WolfRAT restarts (so a bad text cannot repeat
        every 5 s).  A line in flight when the answer was late or the link
        dropped may be on screen: counted as welcomed, never sent again
        (round 2, verify V1: 5 copies of one welcome)."""
        outcome = send_outcome(reason)
        reason = str(reason)
        self._welcome_pending.discard(name)
        if outcome == MAYBE_SENT:
            self._mark_seen(name)
            self._save_config()
            self._welcome_row(f"{name} (no answer from the server - probably shown, not repeated)")
            self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] WELCOME probably sent: {name} - {reason}")
            return
        if outcome == UNSENT:
            self._welcome_retry.setdefault(name, self._join_clock())
        else:
            self._welcome_refused.add(name)
            self._carried.discard(name)
        self._save_config()
        self._welcome_row(f"{name} (not sent: {reason})")
        self.log_text.append(
            f"[{time.strftime('%H:%M:%S')}] WELCOME NOT SENT: {name} - {reason}")

    def _welcome_sent(self, name):
        self._welcome_pending.discard(name)
        self._mark_seen(name)
        self._save_config()
        self._welcome_row(f"{name} (sent)")
        self.log_text.append(
            f"[{time.strftime('%H:%M:%S')}] WELCOME SENT: {name}"
        )

STATS_RESTORE_SETTLE_SECONDS = 12.0          # the player list comes every 5 s


class SpreeTab(QWidget):
    """Killing Spree Announcer Tab"""

    FIRST_BLOOD_POLL = 1.0          # seconds between player reads while first blood is due
    FIRST_BLOOD_FAST_FOR = 180.0    # ...for at most this long after a map change
    FIRST_BLOOD_MEMORY_POLL = 0.5   # seconds between server memory reads while first blood is due
    KILL_FEED_POLL = 0.5            # seconds between server memory reads for sprees + "spree ended"
    UNWATCHED_GAP = 120.0           # no mission list this long: a map change may have gone unseen (10 #5)
    MAX_KILLS_PER_READ = 4          # more kills than this in one half-second read is not believed (10 #8)
    FIRST_BLOOD_RETRY_MS = 5000     # a first blood lost to the link: tried once more, same player (10 #1)
    CHAT_WINDOW = 10.0              # the announcement budget's window in seconds (10 #16)
    DEFAULT_CHAT_BUDGET = 5         # ... and how many announcements it allows (0 = no limit)

    def __init__(
        self,
        server,
        messages_tab,
        runtime: DesktopRuntime | None = None,
    ):
        super().__init__()
        self.server = server
        self.runtime = runtime or DesktopRuntime.production()
        self._admin_futures = QtAdminDispatcher(
            parent=self, error_sink=self.server._log
        )
        self.messages_tab = messages_tab
        self._spree_enabled = True
        # Plain words saved; coloured as sent (Dale 2026-11-29: same steps and
        # words, "a hell of a lot better" to look at).  _say: through the helper
        # in colour when it can, else the old CHAT SEND way (announce_lines).
        self._spree_thresholds = dict(announce_lines.SPREE_DEFAULTS)
        # Spree ended (Dale 2026-11-29: "quite interesting ... configurable, so
        # that we can turn it off in case it gets a bit spammy").
        self._spree_end_enabled = True
        self._spree_end_min = announce_lines.SPREE_END_MIN
        self._spree_end_with_killer = announce_lines.SPREE_END_WITH_KILLER
        self._spree_end_without = announce_lines.SPREE_END_WITHOUT
        self._teams = {}                  # player name -> team, from the last player list
        self._players_now = []            # names in the last player list
        # Rounds (10 #3 / #5): bumped at every new round, the same map again included.
        self._round = 0
        self._fb_retried = False
        self._latch_round_over = False    # the kill feed saw a round end since this round began
        self._missions_seen_at = None
        self._spree_server_key = None
        # Team Deathmatch: each team's kills as they are made (10 #10), not a
        # fresh sum of whoever is on the list now; Deathmatch: who was on it.
        self._tdm_totals = None
        self._tdm_last = {}
        self._dm_roster = None
        # Advance and Secure lead lines held and spaced like Team Deathmatch's (10 #16).
        self._aas_pending = None
        self._aas_announced = None
        self._aas_last_said = float("-inf")
        self._aas_timer = QTimer(self)
        self._aas_timer.setSingleShot(True)
        self._aas_timer.timeout.connect(self._aas_due)
        # The announcement budget (10 #16): at most N lines in CHAT_WINDOW seconds.
        self._chat_budget = self.DEFAULT_CHAT_BUDGET
        self._said_times = []
        self._jump_noted = {}             # name -> when a 'not believed' kill jump was last logged
        self._kd_written = {}             # name lower -> (kills, deaths, streak, time) (10 #15)
        # The helper (rank_tone.py), wired by the main window: one line to every
        # player, colour and 118 characters on any server.  False = not sent.
        self.broadcast_line = lambda _name, _text: False
        self.broadcast_ready = lambda: False
        self._first_blood_enabled = True
        # Dale 2026-09-27: dark grey words, red BLOOD, yellow name, no white.
        # Colour tags only reach players on a long-chat server (a stock one
        # strips them and cuts at 59), so stock servers get the plain words.
        grey, red, yellow = "<c808080>", "<cFF0000>", "<cFFFF00>"
        head = f"{grey}FIRST {red}BLOOD{grey}: "
        self._first_blood_templates = [
            (f"{head}{yellow}{{player}}{grey} drew first blood",
             "FIRST BLOOD: {player} drew first blood"),
            (f"{head}First blood to {yellow}{{player}}",
             "FIRST BLOOD: First blood to {player}"),
            (f"{head}{yellow}{{player}}{grey} secured first blood",
             "FIRST BLOOD: {player} secured first blood"),
            (f"{head}{yellow}{{player}}{grey} claims first blood",
             "FIRST BLOOD: {player} claims first blood"),
        ]
        self._first_blood_ready = True
        self._first_blood_pending = False
        # First blood remembers each map across WolfRAT restarts (Dale
        # 2026-12-09, first_blood_state.py).  After a start, first blood waits
        # until the running map and its GameTime are known, then the saved
        # record (or the server's memory) says whether it is still due.
        self._fb_store = first_blood_state.FirstBloodStore(
            self.runtime.path(first_blood_state.FILE_NAME))
        self._fb_restart_pending = True
        self._fb_restart_since = None
        self._fb_gametime = (None, None)
        self._fb_map_changed_at = None
        # A new map: the next player list that shows its scores reset is
        # read against 0 kills, not the last map's totals (2026-11-08: the
        # first kill of a map was swallowed and the second killer got first
        # blood, one poll late).  None = no map change waiting.
        self._new_map_since = None
        # Until first blood is said, the player list is read every
        # FIRST_BLOOD_POLL seconds instead of every 5 (for FIRST_BLOOD_FAST_FOR
        # seconds after a map change), so it is said within a second or two.
        self._fast_poll_until = 0.0
        self._fast_poll_timer = QTimer(self)
        self._fast_poll_timer.setInterval(int(self.FIRST_BLOOD_POLL * 1000))
        self._fast_poll_timer.timeout.connect(self._fast_poll)
        # With the server on this PC, first blood comes from its memory
        # (first_blood_memory.py, Dale 2026-11-22): the map's first kill in the
        # order the kills really happened, said within a second, for as long as
        # first blood is due (players may join long after the map change).  The
        # player list decides it only while the memory can't be read.
        self._fb_memory = first_blood_memory.FirstBloodMemory()
        self._fb_memory_live = False
        self._memory_timer = QTimer(self)
        self._memory_timer.setInterval(int(self.FIRST_BLOOD_MEMORY_POLL * 1000))
        self._memory_timer.timeout.connect(self._memory_tick)
        # Sprees and "spree ended" from the server's memory (kill_feed_memory.py,
        # Dale 2026-12-03): every kill and death in the order it happened, twice a
        # second, with who killed whom.  The 5 s player list miscounted busy maps
        # (DM-RedneckChristmas 3 Dec: 25 sprees never said, counts one short).
        # The list counts them only while the memory can't be read (WolfRAT on
        # another PC); then "spree ended" has no killer name.
        self._feed = kill_feed_memory.KillFeedMemory()
        self._feed_live = False
        self._mem_streaks = {}            # name (lower case) -> streak, while the feed is live
        self._end_timer = QTimer(self)
        self._end_timer.setInterval(int(self.KILL_FEED_POLL * 1000))
        self._end_timer.timeout.connect(self._feed_tick)
        self._zone_capture_enabled = True
        self._zone_line_player = announce_lines.ZONE_LINE_PLAYER
        self._zone_line_team = announce_lines.ZONE_LINE_TEAM
        self._lead_enabled = True
        self._lead_lines = list(announce_lines.LEAD_LINES)
        # CTF / Flagball / TDM / DM lead lines (2.8.1, Dale 2026-09-23)
        self._score_lead_enabled = {m: True for m in score_lead.MODES}
        self._score_lead_lines = {m: list(v) for m, v in score_lead.DEFAULT_LINES.items()}
        self._score_first_enabled = True
        self._score_first_lines = dict(score_lead.DEFAULT_FIRST)
        self._lead_watch = score_lead.LeadWatch(time.time)
        self._lead_rng = random.Random()
        self.score_mode_source = lambda: None     # vote_rules family, wired by the main window
        self.team_caps_source = lambda: None      # {1: caps, 2: caps} on CTF / Flagball
        self._spree_table_loading = False
        self._player_stats = {}
        self._stats_restored_until = {}           # name -> time: their score just came back (keep_stats)
        self._load_config()
        self._build_ui()

    def _config_path(self):
        return str(self.runtime.path("wolfrat_sprees.json"))

    _SPREES_LABEL = "Sprees settings (wolfrat_sprees.json)"

    def _load_config(self):
        """safe_store + one check per value (review-1215 10-sprees 2 / 9,
        17-core pattern 1): a damaged file is kept aside and the owner told;
        one wrong value falls back to its own default and the keys after it
        still load."""
        path = self._config_path()
        label = self._SPREES_LABEL
        pick = safe_store.pick
        if not os.path.exists(path) and not os.path.exists(path + ".bak"):
            # First run after the split: the old wolfrat_messages.json held the sprees.
            old_cfg = safe_store.peek(os.path.join(os.path.dirname(path), 'wolfrat_messages.json'))
            if isinstance(old_cfg, dict):
                self._spree_enabled = pick(old_cfg, 'spree_enabled', self._spree_enabled, bool, label=label)
                self._spree_thresholds = self._clean_thresholds(old_cfg.get('spree_thresholds'))
            return
        cfg = safe_store.load_data(path, label=label)
        if not cfg:
            return
        self._spree_enabled = pick(cfg, 'spree_enabled', True, bool, label=label)
        self._first_blood_enabled = pick(cfg, 'first_blood_enabled', True, bool, label=label)
        self._zone_capture_enabled = pick(cfg, 'zone_capture_enabled', True, bool, label=label)
        self._zone_line_player = pick(cfg, 'zone_line_player', self._zone_line_player, str, label=label)
        self._zone_line_team = pick(cfg, 'zone_line_team', self._zone_line_team, str, label=label)
        self._lead_enabled = pick(cfg, 'lead_enabled', True, bool, label=label)
        lines = [x.strip() for x in safe_store.str_list(cfg.get('lead_lines')) if x.strip()]
        if lines:
            self._lead_lines = lines
        modes = cfg.get('score_lead_enabled')
        for mode, on in (modes.items() if isinstance(modes, dict) else ()):
            if mode in self._score_lead_enabled and isinstance(on, bool):
                self._score_lead_enabled[mode] = on
        modes = cfg.get('score_lead_lines')
        for mode, mode_lines in (modes.items() if isinstance(modes, dict) else ()):
            mode_lines = [x.strip() for x in safe_store.str_list(mode_lines) if x.strip()]
            if mode in self._score_lead_lines and mode_lines:
                self._score_lead_lines[mode] = mode_lines
        self._score_first_enabled = pick(cfg, 'score_first_enabled', True, bool, label=label)
        modes = cfg.get('score_first_lines')
        for mode, line in (modes.items() if isinstance(modes, dict) else ()):
            if mode in self._score_first_lines and isinstance(line, str) and line.strip():
                self._score_first_lines[mode] = line.strip()
        if cfg.get('spree_thresholds') is not None:
            self._spree_thresholds = self._clean_thresholds(cfg.get('spree_thresholds'))
        self._spree_end_enabled = pick(cfg, 'spree_end_enabled', True, bool, label=label)
        self._spree_end_min = pick(cfg, 'spree_end_min', self._spree_end_min, int, lo=1, label=label)
        self._spree_end_with_killer = (pick(cfg, 'spree_end_with_killer', '', str, label=label).strip()
                                       or self._spree_end_with_killer)
        self._spree_end_without = (pick(cfg, 'spree_end_without', '', str, label=label).strip()
                                   or self._spree_end_without)
        self._chat_budget = pick(cfg, 'chat_budget', self.DEFAULT_CHAT_BUDGET, int,
                                 lo=0, hi=50, label=label)

    def _clean_thresholds(self, raw):
        """{kills: line}: a step whose count or line is not usable is left out
        (a line edited to a number gave a crash box every few seconds)."""
        if not isinstance(raw, dict):
            return dict(self._spree_thresholds)
        out = {}
        for k, v in raw.items():
            try:
                kills = int(k)
            except (TypeError, ValueError):
                continue
            if kills > 0 and isinstance(v, str):
                out[kills] = v
        if len(out) != len(raw):
            safe_store.pick({'spree_thresholds': None}, 'spree_thresholds', {}, dict,
                            label=self._SPREES_LABEL)      # one log line
        return out if out or not raw else dict(self._spree_thresholds)

    def _save_config(self):
        try:
            cfg = {
                'spree_enabled': self._spree_enabled,
                'first_blood_enabled': self._first_blood_enabled,
                'zone_capture_enabled': self._zone_capture_enabled,
                'zone_line_player': self._zone_line_player,
                'zone_line_team': self._zone_line_team,
                'lead_enabled': self._lead_enabled,
                'lead_lines': self._lead_lines,
                'score_lead_enabled': self._score_lead_enabled,
                'score_lead_lines': self._score_lead_lines,
                'score_first_enabled': self._score_first_enabled,
                'score_first_lines': self._score_first_lines,
                'spree_thresholds': {str(k): v for k, v in sorted(self._spree_thresholds.items())},
                'spree_end_enabled': self._spree_end_enabled,
                'spree_end_min': self._spree_end_min,
                'spree_end_with_killer': self._spree_end_with_killer,
                'spree_end_without': self._spree_end_without,
                'chat_budget': self._chat_budget,
            }
        except Exception:
            return
        safe_store.save(self._config_path(), cfg, label=self._SPREES_LABEL)

    def _build_ui(self):
        # Two pages (Dale, 2026-09-22): the kill-spree announcer as it always
        # was, and the Advance-and-Secure announcer on its own page so it is
        # not buried.
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        self.pages = QTabWidget()
        root.addWidget(self.pages, 1)

        # Scrolls: with Player Stats on top it is taller than a 720-high screen.
        spree_page, layout = scroll_column()
        self.pages.addTab(spree_page, "Killing sprees")

        # Player Stats first (Dale, 2026-11-21: "that's what people are going to
        # be looking for straight away"). It was "Player KD Tracking" under the
        # Messages pages. check_sprees counts the kills from the player list into
        # the stats store and !kd reads them; MessagesTab keeps the setting.
        stats_group = QGroupBox("Player Stats")
        stats_box = QVBoxLayout(stats_group)
        self.stats_checkbox = QCheckBox("Enable stats tracking")
        self.stats_checkbox.setChecked(bool(self.messages_tab._kd_enabled))
        self.stats_checkbox.toggled.connect(self._stats_toggled)
        stats_box.addWidget(self.stats_checkbox)
        stats_about = QLabel(
            "Keeps every player's kills and deaths, added up over maps and visits "
            "(saved on this PC). Players type !kd in game chat to see theirs, or "
            "!kd PlayerName for someone else's. It counts from the player list "
            "WolfRAT already reads, so it works from any PC: WolfRAT does not have "
            "to run on the server's PC.")
        stats_about.setWordWrap(True)
        stats_about.setStyleSheet("color: #a89830; font-size: 9pt;")
        stats_box.addWidget(stats_about)
        self.stats_hint_label = QLabel()
        self.stats_hint_label.setStyleSheet("color: #6a6a30; font-size: 8pt;")
        stats_box.addWidget(self.stats_hint_label)
        self.refresh_stats_hint()
        layout.addWidget(stats_group)

        spree_group = QGroupBox("Killing Spree Announcer")
        spree_layout = QVBoxLayout()

        self.spree_checkbox = QCheckBox("Enable Announcer")
        self.spree_checkbox.setChecked(self._spree_enabled)
        self.spree_checkbox.stateChanged.connect(self._toggle_spree)
        spree_layout.addWidget(self.spree_checkbox)

        self.first_blood_checkbox = QCheckBox("Enable First Blood announcements")
        self.first_blood_checkbox.setChecked(self._first_blood_enabled)
        self.first_blood_checkbox.stateChanged.connect(self._toggle_first_blood)
        spree_layout.addWidget(self.first_blood_checkbox)
        # Where the kills are counted from, and what that changes (10 #12).
        self.source_label = QLabel()
        self.source_label.setWordWrap(True)
        self.source_label.setStyleSheet("color: #a89830; font-size: 8pt;")
        spree_layout.addWidget(self.source_label)
        budget_row = QHBoxLayout()
        budget_row.addWidget(QLabel("At most"))
        self.chat_budget_spin = QSpinBox()
        self.chat_budget_spin.setRange(0, 20)
        self.chat_budget_spin.setValue(self._chat_budget)
        self.chat_budget_spin.setSpecialValueText("no limit")
        self.chat_budget_spin.valueChanged.connect(self._chat_budget_changed)
        budget_row.addWidget(self.chat_budget_spin)
        budget_label = QLabel(
            f"announcements in {self.CHAT_WINDOW:.0f} seconds (sprees, spree ended, lead "
            "lines). Over that, 'spree ended' is left out first, then the lower steps. "
            "First blood always goes.")
        budget_label.setWordWrap(True)
        budget_label.setStyleSheet("color: #6a6a30; font-size: 8pt;")
        budget_row.addWidget(budget_label, 1)
        spree_layout.addLayout(budget_row)

        # Scrolls when the window is short: AAS + four more modes do not fit 1024x768.
        lead_page, lead_layout = scroll_column()
        self.pages.addTab(lead_page, "Lead announcer")
        lead_intro = QLabel(
            "Advance and Secure: WolfRAT reads every zone's owner from the server running on this PC "
            "(the same way the Bans tab reads IPs), so it can say who took the first zone and when the "
            "lead changes hands. Capture the Flag and Flagball captures are read the same way; Team "
            "Deathmatch and Deathmatch use the kills in the player list, so they work from any PC.")
        lead_intro.setWordWrap(True); lead_intro.setStyleSheet("color: #a89830; font-size: 9pt; padding: 4px;")
        lead_layout.addWidget(lead_intro)
        lead_colour_row = QHBoxLayout()
        lead_colour_note = QLabel(
            "Plain lines are coloured as they are sent: {team} and {player} in the team's colour, "
            "scores and zones yellow, 'Lead change!' and 'first flag' orange, the rest grey. Or "
            "type your own colour codes like <cFF8000> (9 characters each, up to "
            f"{announce_lines.HELPER_LIMIT} in all). They go out like the killing sprees: through WolfRAT's helper in colour "
            f"when WolfRAT runs on the server's PC, else as server chat (plain, {STOCK_CHAT_LEN} "
            "characters, on a stock server).")
        lead_colour_note.setTextFormat(Qt.TextFormat.PlainText)
        lead_colour_note.setWordWrap(True)
        lead_colour_note.setStyleSheet("color: #6a6a30; font-size: 8pt;")
        lead_colour_row.addWidget(lead_colour_note, 1)
        lead_colours_btn = QPushButton("Colours...")
        lead_colours_btn.clicked.connect(lambda: show_colour_codes(self))
        lead_colour_row.addWidget(lead_colours_btn)
        lead_layout.addLayout(lead_colour_row)
        capture_group = QGroupBox("First zone of the map")
        zone_layout = QVBoxLayout(capture_group)
        self.zone_capture_checkbox = QCheckBox(
            "Announce the first zone captured on each Advance and Secure map")
        self.zone_capture_checkbox.setChecked(self._zone_capture_enabled)
        self.zone_capture_checkbox.stateChanged.connect(self._toggle_zone_capture)
        zone_layout.addWidget(self.zone_capture_checkbox)
        zone_row = QHBoxLayout()
        zone_row.addWidget(QLabel("With a name:"))
        self.zone_line_player_edit = QLineEdit(self._zone_line_player)
        self.zone_line_player_edit.editingFinished.connect(self._zone_lines_changed)
        zone_row.addWidget(self.zone_line_player_edit, 1)
        zone_row.addWidget(QLabel("Without:"))
        self.zone_line_team_edit = QLineEdit(self._zone_line_team)
        self.zone_line_team_edit.editingFinished.connect(self._zone_lines_changed)
        zone_row.addWidget(self.zone_line_team_edit, 1)
        zone_layout.addLayout(zone_row)
        zone_hint = QLabel("{team} = Joint Ops / Rebels, {zone} = Alpha, Bravo..., {player} = the nearest player "
                           "of that team when it flipped (a good guess, not gospel - the second line is used when nobody was near).")
        zone_hint.setWordWrap(True); zone_hint.setStyleSheet("font-size: 9pt; color: #a89830;")
        zone_layout.addWidget(zone_hint)
        self.zone_lines_warn = _text_warning_label()
        zone_layout.addWidget(self.zone_lines_warn)
        for edit in (self.zone_line_player_edit, self.zone_line_team_edit):
            edit.textChanged.connect(lambda *_a: self._check_lines())
        lead_layout.addWidget(capture_group)

        lead_group = QGroupBox("Lead changes")
        lead_box = QVBoxLayout(lead_group)
        self.lead_checkbox = QCheckBox("Announce when the lead changes (the team holding more zones) - "
                                       "one line picked at random from:")
        self.lead_checkbox.setChecked(self._lead_enabled)
        self.lead_checkbox.stateChanged.connect(self._toggle_lead)
        lead_box.addWidget(self.lead_checkbox)
        self.lead_lines_edit = QPlainTextEdit("\n".join(self._lead_lines))
        self.lead_lines_edit.setMinimumHeight(90)
        self.lead_lines_edit.setPlaceholderText("{team} take the lead! ({owned} of {total} zones)")
        self.lead_lines_edit.textChanged.connect(self._lead_lines_changed)
        lead_box.addWidget(self.lead_lines_edit)
        lead_hint = QLabel("One line per row. {team} = Joint Ops / Rebels, {owned} = zones they hold, {total} = zones on the map. "
                           "A tie is nobody's lead, so neutralising a zone back to even says nothing. A new "
                           f"lead is said once it has held for {score_lead.HOLD_SECONDS[score_lead.TDM]:.0f} "
                           f"seconds, at most one every {score_lead.MIN_GAP_SECONDS[score_lead.TDM]:.0f} "
                           "seconds. An empty box uses the default lines: untick the box to stop them.")
        lead_hint.setWordWrap(True); lead_hint.setStyleSheet("font-size: 9pt; color: #a89830;")
        lead_box.addWidget(lead_hint)
        self.lead_lines_warn = _text_warning_label()
        lead_box.addWidget(self.lead_lines_warn)
        lead_layout.addWidget(lead_group)
        lead_layout.addWidget(self._build_score_lead_group())
        lead_layout.addStretch(1)

        spree_layout.addWidget(QLabel("Streak Thresholds (kill count → announcement message):"))
        self.spree_table = QTableWidget(0, 2)
        self.spree_table.setHorizontalHeaderLabels(["Kills", "Announcement Message"])
        self.spree_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.spree_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.spree_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.spree_table.setMinimumHeight(300)
        self._populate_spree_table()
        self.spree_table.cellChanged.connect(self._on_spree_cell_changed)
        spree_layout.addWidget(self.spree_table)

        hint = QLabel(
            "Use {player} for the player's name. Plain lines are coloured as they are sent: "
            "the name in its team's colour (Joint Ops light blue, Rebels red), the CAPITAL "
            "words in a colour that climbs with each step, the rest grey. Or type your own "
            "colour codes like <cFF8000>: a line with codes goes out exactly as written, and "
            f"codes count towards the {announce_lines.HELPER_LIMIT} characters (9 each). With WolfRAT on the "
            "server's PC the lines go to everyone through WolfRAT's helper, in colour, on "
            "any server. Otherwise they go as server chat: in colour on a long-chat "
            f"server, the plain words cut to {STOCK_CHAT_LEN} on a stock one.")
        hint.setTextFormat(Qt.TextFormat.PlainText)     # or Qt reads <cFF8000> as HTML
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #6a6a30; font-size: 8pt;")
        spree_layout.addWidget(hint)
        self.spree_lines_warn = _text_warning_label()
        spree_layout.addWidget(self.spree_lines_warn)
        preview_row = QHBoxLayout()
        self.spree_preview = ChatPreview()
        preview_row.addWidget(self.spree_preview, 1)
        spree_colours_btn = QPushButton("Colours...")
        spree_colours_btn.clicked.connect(lambda: show_colour_codes(self))
        preview_row.addWidget(spree_colours_btn)
        spree_layout.addLayout(preview_row)
        self.spree_table.currentCellChanged.connect(lambda *_a: self._show_spree_preview())
        self._show_spree_preview()

        spree_btn_layout = QHBoxLayout()
        add_spree_btn = QPushButton("+ Add")
        add_spree_btn.clicked.connect(self._add_spree_threshold)
        remove_spree_btn = QPushButton("Remove Selected")
        remove_spree_btn.clicked.connect(self._remove_spree_threshold)
        reset_spree_btn = QPushButton("Reset to Defaults")
        reset_spree_btn.clicked.connect(self._reset_spree_defaults)
        spree_btn_layout.addWidget(add_spree_btn)
        spree_btn_layout.addWidget(remove_spree_btn)
        spree_btn_layout.addWidget(reset_spree_btn)
        spree_btn_layout.addStretch()
        spree_layout.addLayout(spree_btn_layout)

        spree_group.setLayout(spree_layout)
        layout.addWidget(spree_group)
        layout.addWidget(self._build_spree_end_group())

        # Log for sprees
        log_group = QGroupBox("Spree Activity Log")
        log_layout = QVBoxLayout()
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        cap_log(self.log_text)                       # 10 #17: weeks of uptime stay quick
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)
        layout.addWidget(log_group)
        self._show_source()
        self._check_lines()

    def _toggle_spree(self, state):
        self._spree_enabled = (state == 2)
        self._save_config()
        if self._feed_wanted():
            self._start_end_watch(new_map=False)
        else:
            self._stop_end_watch()

    def _toggle_first_blood(self, state):
        self._first_blood_enabled = (state == 2)
        self._save_config()
        if self._first_blood_enabled and self._first_blood_ready:
            self._start_memory_watch(new_map=False)
        if self._feed_wanted():
            self._start_end_watch(new_map=False)
        else:
            self._stop_end_watch()

    def _stats_toggled(self, on):
        self.messages_tab.set_stats_tracking(on)

    def refresh_stats_hint(self, *_players):
        """The 'Tracked: N players' line under Player Stats (every player list
        and whenever the tab is shown)."""
        label = getattr(self, 'stats_hint_label', None)
        if label is None:
            return
        count_players = getattr(getattr(self.messages_tab, 'stats_store', None),
                                'get_player_count', None)
        label.setText(f"Tracked: {count_players() if count_players else 0} players")

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_stats_hint()

    def _populate_spree_table(self):
        self._spree_table_loading = True
        self.spree_table.setRowCount(0)
        for kills, msg in sorted(self._spree_thresholds.items()):
            row = self.spree_table.rowCount()
            self.spree_table.insertRow(row)
            k_item = QTableWidgetItem(str(kills))
            m_item = QTableWidgetItem(msg)
            self.spree_table.setItem(row, 0, k_item)
            self.spree_table.setItem(row, 1, m_item)
        self._spree_table_loading = False

    def _add_spree_threshold(self):
        row = self.spree_table.rowCount()
        self.spree_table.insertRow(row)
        self.spree_table.setItem(row, 0, QTableWidgetItem("15"))
        self.spree_table.setItem(row, 1, QTableWidgetItem(announce_lines.SPREE_ADD))

    def _remove_spree_threshold(self):
        row = self.spree_table.currentRow()
        if row >= 0:
            self.spree_table.removeRow(row)
            self._save_config_from_table()

    def _reset_spree_defaults(self):
        self._spree_thresholds = dict(announce_lines.SPREE_DEFAULTS)
        self._populate_spree_table()
        self._save_config()

    PREVIEW_NAME = "Badger"         # the fixed name every WolfRAT preview uses (Dale)

    def _show_spree_preview(self):
        """The selected step (or the first) as players will see it."""
        preview = getattr(self, 'spree_preview', None)
        if preview is None:
            return
        row = max(self.spree_table.currentRow(), 0)
        item = self.spree_table.item(row, 1) if self.spree_table.rowCount() else None
        kills_item = self.spree_table.item(row, 0) if self.spree_table.rowCount() else None
        try:
            step = sorted(self._spree_thresholds).index(int(kills_item.text()))
        except Exception:
            step = row
        template = announce_lines.auto_spree(item.text(), step) if item else ""
        line = announce_lines.fill(template, {"player": self.PREVIEW_NAME},
                                   {"player": announce_lines.team_colour(1)})
        preview.show_line(self._as_seen(line))

    def _as_seen(self, line):
        """The line as players get it here: through the helper (or on a
        long-chat server) in colour within 118; else the plain words within
        59, which is what a stock server shows (10 #19).  Before WolfRAT is
        connected it can't tell, and shows the colours."""
        connected = bool(getattr(self.server, "is_connected", False))
        if not connected or self._helper_ready() or extended_chat():
            return announce_lines.fit(line, announce_lines.HELPER_LIMIT)
        return announce_lines.render(line, chat_limit(), False)

    def _build_spree_end_group(self):
        """Spree ended: its own switch (Dale 2026-11-29, in case it is spammy)."""
        group = QGroupBox("Spree ended")
        box = QVBoxLayout(group)
        top = QHBoxLayout()
        self.spree_end_checkbox = QCheckBox("Announce when a killing spree ends, for sprees of at least")
        self.spree_end_checkbox.setChecked(self._spree_end_enabled)
        self.spree_end_checkbox.toggled.connect(self._toggle_spree_end)
        top.addWidget(self.spree_end_checkbox)
        self.spree_end_min_spin = QSpinBox()
        self.spree_end_min_spin.setRange(1, 99)
        self.spree_end_min_spin.setValue(self._spree_end_min)
        self.spree_end_min_spin.setSuffix(" kills")
        self.spree_end_min_spin.valueChanged.connect(self._spree_end_min_changed)
        top.addWidget(self.spree_end_min_spin)
        top.addStretch()
        box.addLayout(top)
        form = QGridLayout()
        form.addWidget(QLabel("Killed by someone:"), 0, 0)
        self.spree_end_killer_edit = QLineEdit(self._spree_end_with_killer)
        self.spree_end_killer_edit.setMaxLength(announce_lines.HELPER_LIMIT)
        self.spree_end_killer_edit.editingFinished.connect(self._spree_end_lines_changed)
        self.spree_end_killer_edit.textChanged.connect(lambda *_a: self._show_spree_end_preview())
        form.addWidget(self.spree_end_killer_edit, 0, 1)
        form.addWidget(QLabel("Otherwise:"), 1, 0)
        self.spree_end_plain_edit = QLineEdit(self._spree_end_without)
        self.spree_end_plain_edit.setMaxLength(announce_lines.HELPER_LIMIT)
        self.spree_end_plain_edit.editingFinished.connect(self._spree_end_lines_changed)
        form.addWidget(self.spree_end_plain_edit, 1, 1)
        box.addLayout(form)
        self.spree_end_warn = _text_warning_label()
        box.addWidget(self.spree_end_warn)
        for edit in (self.spree_end_killer_edit, self.spree_end_plain_edit):
            edit.textChanged.connect(lambda *_a: self._check_lines())
        self.spree_end_preview = ChatPreview()
        box.addWidget(self.spree_end_preview)
        about = QLabel(
            "{killer} = who ended it, {player} = whose spree it was, {kills} = how many kills it "
            "reached. Who ended it is read from the server's memory, so it needs WolfRAT on the "
            "server's PC; a suicide, a team kill or WolfRAT on another PC uses the second line.")
        about.setTextFormat(Qt.TextFormat.PlainText)
        about.setWordWrap(True)
        about.setStyleSheet("color: #6a6a30; font-size: 8pt;")
        box.addWidget(about)
        self._show_spree_end_preview()
        if self._feed_wanted():
            self._start_end_watch(new_map=False)
        return group

    def _show_spree_end_preview(self):
        preview = getattr(self, 'spree_end_preview', None)
        if preview is None:
            return
        line = announce_lines.fill(
            announce_lines.auto_lead(self.spree_end_killer_edit.text()),
            {"killer": "Spaghetti", "player": self.PREVIEW_NAME, "kills": 7},
            {"killer": announce_lines.team_colour(2), "player": announce_lines.team_colour(1)})
        preview.show_line(self._as_seen(line))

    def _toggle_spree_end(self, on):
        self._spree_end_enabled = bool(on)
        self._save_config()
        if self._feed_wanted():
            self._start_end_watch(new_map=False)
        else:
            self._stop_end_watch()

    def _spree_end_min_changed(self, value):
        self._spree_end_min = int(value)
        self._save_config()

    def _spree_end_lines_changed(self):
        self._spree_end_with_killer = (self.spree_end_killer_edit.text().strip()
                                       or announce_lines.SPREE_END_WITH_KILLER)
        self._spree_end_without = (self.spree_end_plain_edit.text().strip()
                                   or announce_lines.SPREE_END_WITHOUT)
        self._save_config()

    def _on_spree_cell_changed(self, row, col):
        if self._spree_table_loading:
            return
        self._save_config_from_table()
        self._show_spree_preview()
        self._check_lines()

    # ---- the owner's lines, checked as they are typed (10 #11) -------------------------
    SPREE_KEYS = ("{player}",)
    END_KEYS = ("{killer}", "{player}", "{kills}")
    LEAD_KEYS = ("{team}", "{owned}", "{total}")
    ZONE_KEYS = ("{team}", "{zone}", "{player}")
    SCORE_KEYS = ("{team}", "{player}", "{score}", "{other}")

    @staticmethod
    def _line_notes(lines, known):
        notes = []
        for line in lines:
            text = str(line or "")
            if not chat_markup.visible(text).strip():
                continue
            unknown = unknown_placeholders(text, known)
            if unknown:
                notes.append(f"{', '.join(unknown)} is not a placeholder here: it is sent as typed.")
            problem = wire_text.problem(text)
            if problem:
                notes.append(problem)
            words = len(wire_text.words(chat_markup.visible(text)))
            if words > 23:
                notes.append(f"A line has {words} words: the game shows at most 23 on a line.")
        return list(dict.fromkeys(notes))

    @staticmethod
    def _show_notes(label, notes):
        if label is None:
            return
        label.setText(" ".join(notes))
        label.setVisible(bool(notes))

    def _check_lines(self):
        if not hasattr(self, 'spree_lines_warn'):
            return
        notes = []
        for kills, line in sorted(self._spree_thresholds.items()):
            if not chat_markup.visible(str(line or "")).strip():
                notes.append(f"The {kills}-kill step is empty: nothing is said at that step.")
        notes += self._line_notes(self._spree_thresholds.values(), self.SPREE_KEYS)
        self._show_notes(self.spree_lines_warn, notes)
        end_notes = self._line_notes((self.spree_end_killer_edit.text(),
                                      self.spree_end_plain_edit.text()), self.END_KEYS)
        if "{killer}" in self.spree_end_plain_edit.text():
            end_notes.insert(0, "The 'Otherwise' line is for a spree nobody ended (a suicide, a team "
                                "kill, or WolfRAT not on the server's PC): it can't use {killer}, so "
                                "nothing would be said.")
        self._show_notes(self.spree_end_warn, end_notes)
        self._show_notes(getattr(self, 'lead_lines_warn', None),
                         self._line_notes(self._lead_lines, self.LEAD_KEYS))
        self._show_notes(getattr(self, 'zone_lines_warn', None), self._line_notes(
            (self.zone_line_player_edit.text(), self.zone_line_team_edit.text()), self.ZONE_KEYS))
        mode = getattr(self, '_showing_score_mode', None)
        score = list(self._score_lead_lines.get(mode, [])) if mode else []
        self._show_notes(getattr(self, 'score_lines_warn', None), self._line_notes(
            score + list(self._score_first_lines.values()), self.SCORE_KEYS))

    def _chat_budget_changed(self, value):
        self._chat_budget = int(value)
        self._save_config()

    def _show_source(self):
        """Where kills are counted from, in plain words (10 #12)."""
        label = getattr(self, 'source_label', None)
        if label is None:
            return
        if self._feed_live:
            text = (f"Counting kills from the server's memory: {self._feed.status} Sprees are "
                    "said within a second, with who ended a spree.")
        else:
            why = self._feed.status if self._end_timer.isActive() else "sprees are switched off"
            text = ("Counting kills from the player list every 5 seconds (" + why.rstrip(".") +
                    "). Sprees can be a few seconds late and a kill short on busy maps, and "
                    "'spree ended' has no killer's name. WolfRAT on the server's PC reads the "
                    "server's memory instead.")
        label.setText(text)

    def _save_config_from_table(self):
        new_thresh = {}
        for row in range(self.spree_table.rowCount()):
            try:
                k_item = self.spree_table.item(row, 0)
                m_item = self.spree_table.item(row, 1)
                if k_item and m_item:
                    kills = int(k_item.text().strip())
                    msg = m_item.text().strip()
                    new_thresh[kills] = msg
            except ValueError:
                pass
        self._spree_thresholds = new_thresh
        self._save_config()

    def on_missions_updated(self, missions):
        """Detect real map changes via <CURRENT MISSION> tag. Reset first blood + streaks."""
        import re
        current = None
        for m in missions:
            if '<CURRENT MISSION>' in m:
                # The whole file name up to its extension: splitting on ' - '
                # turned 'AS - Black Rock TAC.npj' into 'AS' (2026-11-08).
                found = re.search(r'^\s*(?:\d+\s*[:.]\s*)?(.+?\.(?:bms|npj|npz|mis))\b', m, re.IGNORECASE)
                if found:
                    current = found.group(1).strip()
                else:
                    current = m.split(' - ')[0].strip()
                    if ':' in current[:5]:
                        current = current.split(':', 1)[1].strip()
                current = re.sub(r'<[^>]*>', '', current).strip()
                break

        if not current:
            return

        previous = getattr(self, '_last_map', None)
        now = time.monotonic()
        key = manual_mode.state.key or ""
        gap = None if self._missions_seen_at is None else now - self._missions_seen_at
        self._missions_seen_at = now
        switched = self._spree_server_key is not None and key != self._spree_server_key
        self._spree_server_key = key
        if previous is not None and (switched or (gap is not None and gap > self.UNWATCHED_GAP)):
            # Another server, or back after a long drop: the map may have changed
            # unseen, and this round may be well under way.  Decided as after a
            # WolfRAT start (GameTime + the saved record + the server's memory),
            # never as a fresh map: no first blood or sprees for kills made
            # before WolfRAT looked (10 #5).
            wire_log(f"[SPREE] {'another server' if switched else f'no mission list for {gap:.0f} s'}"
                     " - first blood decided as after a start, scores read from here on")
            self._player_stats = {}
            self._mem_streaks = {}
            self._new_map_since = None
            self._last_map = None
            # The last GameTime read was before the gap: wait for a fresh one.
            self._fb_gametime = (None, None)
            self._fb_need_gametime = True
            previous = None
        # The same map again (10 #3): the kill feed saw the round end, and the
        # round is running again under the same name.
        same_again = (previous is not None and current == previous and self._latch_round_over
                      and not self._feed.round_over)
        if current != previous or same_again:
            self._begin_round(current, previous)

    def _begin_round(self, current, previous):
        """A new round: ``previous`` None = WolfRAT just started (or looked
        again after a gap); ``previous == current`` = the same map again."""
        self._last_map = current
        self._round += 1
        self._fb_retried = False
        self._latch_round_over = False
        self._first_blood_ready = True
        self._first_blood_pending = False
        if previous is None:
            # WolfRAT just started (or first connected): is first blood
            # still due on this map?  Decided once its GameTime is known.
            self._fb_restart_pending = True
            self._fb_restart_since = time.monotonic()
        else:
            # A real map change re-arms first blood as always; a new record.
            self._fb_restart_pending = False
            self._fb_map_changed_at = time.monotonic()
            self._fb_store.new_map(current, time.time(), self._fb_memory.pid)
        for stat in self._player_stats.values():
            stat['streak'] = 0
        if not self._feed_live:
            # With the feed live, the memory saw the round end itself and has
            # been counting the new map since it started: clearing now would
            # forget kills made before this (5 s) mission list.
            self._mem_streaks = {}
        if previous is not None:              # a real change, not WolfRAT starting up
            self._new_map_since = time.monotonic()
            self._start_fast_poll()
        self._start_memory_watch(new_map=previous is not None)
        if previous is not None:
            self._start_end_watch(new_map=True)
        self._lead_watch.reset()
        self._tdm_totals, self._tdm_last, self._dm_roster = None, {}, None
        self._aas_pending, self._aas_announced = None, None
        self._aas_timer.stop()
        wire_log(f"[SPREE] {'Same map again' if previous == current else 'Map changed to'} "
                 f"{current} - first blood + streaks reset")
        if previous is None:
            self._try_restart_decision()

    # ---- first blood after a WolfRAT restart (first_blood_state.py) -------------

    FIRST_BLOOD_RESTART_WAIT = 20.0   # seconds to wait for GameTime before deciding without it
    FIRST_BLOOD_START_SETTLE = 15.0   # GameTime right after a map change may still be the old map's

    def on_settings_updated(self, settings):
        """Every GET GAMESETTINGS: GameTime keeps the record's start estimate
        current, and lets a pending restart decision go ahead."""
        try:
            self._fb_gametime = web_state.parse_gametime((settings or {}).get('gametime'))
        except Exception:
            self._fb_gametime = (None, None)
        if self._fb_restart_pending:
            self._try_restart_decision()
            return
        changed = self._fb_map_changed_at
        if changed is not None and time.monotonic() - changed < self.FIRST_BLOOD_START_SETTLE:
            return
        current = getattr(self, '_last_map', None)
        if current:
            left, limit = self._fb_gametime
            self._fb_store.note_start(
                current, first_blood_state.start_estimate(left, limit, time.time()))

    def _restart_wait_over(self):
        since = self._fb_restart_since
        if since is not None and time.monotonic() - since > self.FIRST_BLOOD_RESTART_WAIT:
            self._try_restart_decision(force=True)

    def _try_restart_decision(self, force=False):
        """After a WolfRAT start: is first blood still due on the running map?
        Needs the map (MISSION LIST) and GameTime (GET GAMESETTINGS); after
        FIRST_BLOOD_RESTART_WAIT seconds it goes ahead without GameTime."""
        if not self._fb_restart_pending:
            return
        current = getattr(self, '_last_map', None)
        if not current:
            return
        left, limit = self._fb_gametime
        now = time.time()
        start = first_blood_state.start_estimate(left, limit, now)
        kills = self._fb_memory.current_kills()
        pid = self._fb_memory.pid
        if start is None and not force and (
                getattr(self, '_fb_need_gametime', False)
                or first_blood_state.could_be_same(self._fb_store.record, current, pid)):
            return                     # a record of this map (or after a gap): wait for GameTime
        self._fb_need_gametime = False
        decision = first_blood_state.decide(self._fb_store.record, current, start, pid, kills)
        self._fb_restart_pending = False
        self._fb_store.adopt(current, start, pid, announced=not decision.due)
        wire_log(f"[SPREE] first blood after WolfRAT started, on {current}: "
                 + ("due" if decision.due else "not due") + f" - {decision.reason}")
        if not decision.due:
            self._first_blood_ready = False
            self._stop_memory_watch()
            return
        self._first_blood_ready = True
        if self._first_blood_enabled:
            # Nobody had a kill when memory was read: count from 0, so a kill in
            # the next half second is not taken as the starting score.
            all_zero = kills is not None and not any(kills.values())
            self._start_memory_watch(new_map=all_zero)

    def _toggle_zone_capture(self, state):
        self._zone_capture_enabled = bool(state)
        self._save_config()

    def _zone_lines_changed(self):
        self._zone_line_player = self.zone_line_player_edit.text().strip() or announce_lines.ZONE_LINE_PLAYER
        self._zone_line_team = self.zone_line_team_edit.text().strip() or announce_lines.ZONE_LINE_TEAM
        self._save_config()

    def _toggle_lead(self, state):
        self._lead_enabled = bool(state)
        self._save_config()

    def _lead_lines_changed(self):
        """An emptied box means the default lines (it used to keep the old
        lines and bring them back on restart, 10 #11); the tick box stops them."""
        lines = [row.strip() for row in self.lead_lines_edit.toPlainText().splitlines() if row.strip()]
        self._lead_lines = lines or list(announce_lines.LEAD_LINES)
        self._save_config()
        self._check_lines()

    def _build_score_lead_group(self):
        """CTF / Flagball / TDM / DM lead lines (2.8.1)."""
        group = QGroupBox("Capture the Flag, Flagball, Team Deathmatch and Deathmatch")
        box = QVBoxLayout(group)
        modes_row = QHBoxLayout()
        modes_row.addWidget(QLabel("Announce lead changes in:"))
        self._score_mode_boxes = {}
        for mode in score_lead.MODES:
            cb = QCheckBox(score_lead.LABELS[mode])
            cb.setChecked(self._score_lead_enabled[mode])
            cb.toggled.connect(lambda on, m=mode: self._score_mode_toggled(m, on))
            modes_row.addWidget(cb)
            self._score_mode_boxes[mode] = cb
        modes_row.addStretch()
        box.addLayout(modes_row)

        first_row = QHBoxLayout()
        self.score_first_checkbox = QCheckBox("First flag / goal of each map:")
        self.score_first_checkbox.setChecked(self._score_first_enabled)
        self.score_first_checkbox.toggled.connect(self._score_first_toggled)
        first_row.addWidget(self.score_first_checkbox)
        self._score_first_edits = {}
        for mode in score_lead.CAPS_MODES:
            edit = QLineEdit(self._score_first_lines[mode])
            edit.setMaxLength(announce_lines.HELPER_LIMIT)
            edit.editingFinished.connect(self._score_lines_changed)
            first_row.addWidget(edit, 1)
            self._score_first_edits[mode] = edit
        box.addLayout(first_row)

        lines_row = QHBoxLayout()
        lines_row.addWidget(QLabel("Lead lines for:"))
        self.score_lines_mode = QComboBox()
        for mode in score_lead.MODES:
            self.score_lines_mode.addItem(score_lead.LABELS[mode], mode)
        self.score_lines_mode.currentIndexChanged.connect(self._show_score_lines)
        lines_row.addWidget(self.score_lines_mode)
        lines_row.addStretch()
        box.addLayout(lines_row)
        self.score_lines_edit = QPlainTextEdit()
        self.score_lines_edit.setMinimumHeight(70)
        self.score_lines_edit.textChanged.connect(self._score_lines_changed)
        box.addWidget(self.score_lines_edit)
        self.score_lines_warn = _text_warning_label()
        box.addWidget(self.score_lines_warn)
        self._show_score_lines()
        hint = QLabel("One line per row, picked at random. {team} = Joint Ops / Rebels ({player} in "
                      "Deathmatch), {score} = the leader's score, {other} = the next best. A line too long "
                      "once filled in is skipped while a shorter one fits. A tie is nobody's lead. Team "
                      "Deathmatch and Deathmatch wait until a new leader has held it for "
                      f"{score_lead.HOLD_SECONDS[score_lead.DM]:.0f} seconds and say at most one lead "
                      f"line every {score_lead.MIN_GAP_SECONDS[score_lead.DM]:.0f} seconds. A player "
                      "leaving never counts as a lead change. An empty box uses the default lines: "
                      "untick the mode to stop them.")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size: 9pt; color: #a89830;")
        box.addWidget(hint)
        return group

    def _score_mode_toggled(self, mode, on):
        self._score_lead_enabled[mode] = bool(on)
        self._save_config()

    def _score_first_toggled(self, on):
        self._score_first_enabled = bool(on)
        self._save_config()

    def _show_score_lines(self, *_args):
        mode = self.score_lines_mode.currentData()
        self._showing_score_mode = None                 # don't save while refilling the box
        self.score_lines_edit.setPlainText("\n".join(self._score_lead_lines[mode]))
        self._showing_score_mode = mode

    def _score_lines_changed(self):
        mode = getattr(self, '_showing_score_mode', None)
        if mode is not None:
            lines = [row.strip() for row in self.score_lines_edit.toPlainText().splitlines() if row.strip()]
            self._score_lead_lines[mode] = lines or list(score_lead.DEFAULT_LINES[mode])
        for m, edit in getattr(self, '_score_first_edits', {}).items():
            self._score_first_lines[m] = edit.text().strip() or score_lead.DEFAULT_FIRST[m]
        self._save_config()
        self._check_lines()

    def score_tick(self, players):
        """Every player poll: CTF / Flagball / TDM / DM lead changes."""
        try:
            mode = self.score_mode_source()
        except Exception:
            mode = None
        if mode not in score_lead.MODES:
            return
        if mode in score_lead.CAPS_MODES:
            try:
                scores = self.team_caps_source()
            except Exception:
                scores = None
            if scores is None:
                return                                  # server not on this PC
        elif mode == score_lead.TDM:
            scores = self._tdm_scores(players)
        else:
            scores = score_lead.player_kills(players)
            roster = frozenset(scores)
            left = self._dm_roster is not None and bool(self._dm_roster - roster)
            self._dm_roster = roster
            if left:
                # Someone left: the numbers are remembered, never announced as
                # a new leader (10 #10).
                self._lead_watch.rebase(mode, scores)
                return
        events = self._lead_watch.update(mode, scores)
        for event in score_lead.announce(events, self._score_first_enabled,
                                         self._score_lead_enabled.get(mode, False)):
            if isinstance(event, score_lead.FirstScore):
                templates = [self._score_first_lines.get(mode, "")]
                colours = {"team": announce_lines.team_colour(event.team)}
            elif mode in score_lead.TEAM_MODES:
                templates = self._score_lead_lines.get(mode, [])
                colours = {"team": announce_lines.team_colour(event.leader)}
            else:                                       # Deathmatch: a player leads
                templates = self._score_lead_lines.get(mode, [])
                colours = {"player": announce_lines.NO_TEAM}
                event = dataclasses.replace(event, leader=chat_markup.safe_name(str(event.leader)))
            lines = [score_lead.fill(announce_lines.colour_names(announce_lines.auto_lead(t), colours),
                                     event, mode)
                     for t in templates if t.strip()]
            if not lines:
                continue
            if manual_mode.skip("Lead announcements"):
                continue
            self._say("LEAD", lines, "Announce lead change")

    def _tdm_scores(self, players):
        """Each team's kills as they are made (10 #10): a kill counts for the
        team its maker was on, and stays there when he leaves or switches.  The
        first look takes the list's sum (WolfRAT may start mid-round)."""
        current = {}
        for p in players or []:
            if str(p.get("id", "")) == "0":
                continue
            name = str(p.get("name", "")).strip()
            try:
                team, kills = int(p.get("team", 0)), int(p.get("kills", 0))
            except (TypeError, ValueError):
                continue
            if name:
                current[name] = (team, kills)
        # Players still on the same team whose kills went DOWN: a new round
        # (the first list after a map change can still carry the old map's
        # scores, score_lead's docstring), not a leaver.  When most of those
        # who had kills dropped, the base is taken again from the list
        # (round 2, verify V2: the totals only ever grew).
        had = [n for n, (team, kills) in current.items()
               if n in self._tdm_last and self._tdm_last[n][0] == team and self._tdm_last[n][1] > 0]
        fell = [n for n in had if current[n][1] < self._tdm_last[n][1]]
        rebase = (self._tdm_totals is None or self._new_map_since is not None
                  or (had and len(fell) * 2 >= len(had)))
        if rebase:
            self._tdm_totals = score_lead.team_kills(players)
        else:
            for name, (team, kills) in current.items():
                last = self._tdm_last.get(name)
                if last and last[0] == team and kills > last[1] and team in self._tdm_totals:
                    self._tdm_totals[team] += kills - last[1]
        self._tdm_last = current
        return dict(self._tdm_totals)

    def announce_zone_capture(self, event):
        """From the Bans tab's zone watch: the first capture of a map, and lead changes."""
        from wolfrat import zone_rules
        whole = 10 ** 6                                 # _say makes it fit
        colours = {"team": announce_lines.team_colour(event.team),
                   "player": announce_lines.team_colour(event.team)}
        if isinstance(event, zone_rules.LeadEvent):
            if not self._lead_enabled:
                return
            # Held and spaced like Team Deathmatch's (10 #16): said once the
            # new lead has stood for the hold time, at most one per gap.
            self._aas_pending = event
            self._aas_timer.start(int(score_lead.HOLD_SECONDS[score_lead.TDM] * 1000))
            return
        else:
            if not self._zone_capture_enabled or not getattr(event, "first", False):
                return
            event = dataclasses.replace(event, player=chat_markup.safe_name(event.player or ""))
            lines = [zone_rules.capture_line(
                event,
                announce_lines.colour_names(announce_lines.auto_lead(self._zone_line_player), colours),
                announce_lines.colour_names(announce_lines.auto_lead(self._zone_line_team), colours),
                whole)]
            first = event.player or None
        if manual_mode.skip("Zone announcements"):
            return
        self._say("ZONE", lines, "Announce first zone capture", first=first)

    def _aas_due(self):
        event, self._aas_pending = self._aas_pending, None
        if event is None or not self._lead_enabled or event.team == self._aas_announced:
            return
        now = time.monotonic()
        wait = score_lead.MIN_GAP_SECONDS[score_lead.TDM] - (now - self._aas_last_said)
        if wait > 0:
            self._aas_pending = event
            self._aas_timer.start(int(wait * 1000) + 1)
            return
        from wolfrat import zone_rules
        colours = {"team": announce_lines.team_colour(event.team),
                   "player": announce_lines.team_colour(event.team)}
        lines = [zone_rules.lead_line(
            event, announce_lines.colour_names(announce_lines.auto_lead(t), colours), 10 ** 6)
            for t in self._lead_lines]
        if manual_mode.skip("Zone announcements"):
            return
        self._aas_announced, self._aas_last_said = event.team, now
        self._say("ZONE", lines, "Announce lead change (Advance and Secure)")

    def _start_fast_poll(self):
        if not self._first_blood_enabled:
            return
        self._fast_poll_until = time.monotonic() + self.FIRST_BLOOD_FAST_FOR
        if not self._fast_poll_timer.isActive():
            self._fast_poll_timer.start()

    def _fast_poll(self):
        """Read the player list now while first blood is still to be said."""
        if (not self._first_blood_enabled or not self._first_blood_ready
                or time.monotonic() >= self._fast_poll_until):
            self._fast_poll_timer.stop()
            return
        if self._first_blood_pending:
            return
        try:
            if self.server.is_connected:
                self.server.refresh_players(quiet=True)
        except Exception:
            pass

    def _start_memory_watch(self, new_map):
        """Read the server's memory for first blood until it is said.  ``new_map``:
        a real map change, so the kills already there are this map's."""
        if not self._first_blood_enabled:
            return
        self._fb_memory.start(new_map=new_map)
        if not self._memory_timer.isActive():
            self._memory_timer.start()

    def _stop_memory_watch(self):
        self._memory_timer.stop()
        self._fb_memory.stop()                  # closes the read-only handle
        self._fb_memory_live = False

    def _memory_tick(self):
        """Twice a second while first blood is due: the kills since the last read,
        from the server's memory, in the order they happened."""
        if not self._first_blood_enabled or not self._first_blood_ready:
            self._stop_memory_watch()
            return
        if self._fb_restart_pending:
            self._restart_wait_over()
            return
        if self._first_blood_pending:
            return
        kills = self._fb_memory.poll()          # restored() rebases it (10 #20)
        if kills is not None:
            self._fb_store.note_pid(self._fb_memory.pid)
        live = kills is not None
        if live != self._fb_memory_live:
            wire_log("[SPREE] first blood: " + (
                "reading the server's memory" if live else
                f"server memory not readable ({self._fb_memory.status}) - the player list decides"))
        self._fb_memory_live = live
        if not kills:
            return
        first = kills[0]
        when = f"frame {first.clock}" if first.clock is not None else "time not known"
        others = ", ".join(k.name for k in kills[1:])
        wire_log(f"[SPREE] first blood from server memory: {first.name}"
                 + (f" killed {first.victim}" if first.victim else "")
                 + f" ({when})" + (f"; same read, later: {others}" if others else ""))
        self._announce_first_blood(first.name)

    @staticmethod
    def _scores_reset(players, stats) -> bool:
        """Does this player list show the new map's scores yet?  At least half
        of the players who had kills or deaths on the old map now have fewer.
        (A total alone is not enough: a player leaving lowers it too.)"""
        had, lower = 0, 0
        for p in players:
            prev = stats.get(p.get('id', ''))
            if not prev or prev['kills'] + prev['deaths'] <= 0:
                continue
            try:
                k_val, d_val = p.get('kills', '0'), p.get('deaths', '0')
                now = (int(k_val) if k_val != '-' else 0) + (int(d_val) if d_val != '-' else 0)
            except ValueError:
                continue
            had += 1
            if now < prev['kills'] + prev['deaths']:
                lower += 1
        return had == 0 or lower * 2 >= had

    def _round_restarted(self, players) -> bool:
        """Most players WolfRAT already knew on this map have less of both
        kills and deaths than a moment ago (as kill_feed_memory._counters_reset)."""
        had = lower = 0
        for p in players or []:
            prev = self._player_stats.get(p.get('id', ''))
            if (not prev or prev.get('name') != str(p.get('name', '')).strip()
                    or prev['kills'] + prev['deaths'] <= 0):
                continue
            if prev.get('team') not in (None, '') and prev['team'] != str(p.get('team', '')):
                # Changed side: the game zeroes his record (Server_ChangeEntityTeam
                # @0x518D70, keep_stats.py docstring) - a Mix, not a new round
                # (round 2, verify V3: a second first blood mid-round).
                continue
            try:
                k_val, d_val = p.get('kills', '0'), p.get('deaths', '0')
                now = (int(k_val) if k_val != '-' else 0) + (int(d_val) if d_val != '-' else 0)
            except ValueError:
                continue
            had += 1
            if now < prev['kills'] + prev['deaths']:
                lower += 1
        return had >= 2 and lower * 2 > had

    def note_stats_restored(self, name, kills, deaths):
        """Those kills are old ones coming back: no spree, no first blood, and
        one player list either side of the write is ignored (it may be stale)."""
        name = name.strip()
        self._stats_restored_until[name] = time.time() + STATS_RESTORE_SETTLE_SECONDS
        current = getattr(self, '_last_map', None)
        if current:
            self._fb_store.restored(current, name)
        memory = getattr(self, '_fb_memory', None)
        if memory is not None:                    # the memory read counts from the score put back
            memory.restored(name, kills)
        feed = getattr(self, '_feed', None)
        if feed is not None:
            feed.restored(name, kills, deaths)
        store = getattr(self.messages_tab, 'stats_store', None)
        if store and self.messages_tab._kd_enabled:
            store.note_restored(name, kills, deaths)

    def check_sprees(self, players):
        kd_enabled = self.messages_tab._kd_enabled
        self._note_players(players)
        if (not self._spree_enabled and not kd_enabled and not self._spree_end_enabled
                and not self._first_blood_enabled):
            # First blood alone still needs the list (round 2, verify V5: an
            # owner with only First blood ticked got none from the list).
            return

        # The same map again with WolfRAT not reading the server's memory: the
        # scores went back to 0 for most players at once (10 #3).
        if (self._new_map_since is None and not self._feed_live
                and getattr(self, '_last_map', None) and self._round_restarted(players)):
            wire_log("[SPREE] most scores went back to 0 on the same map: a new round")
            self._begin_round(self._last_map, self._last_map)

        # After a map change: once the list shows the new map's scores, count
        # from 0 - the first kill of the map is a gain from 0, not a drop from
        # the last map's total, and players new to the list count from 0 too.
        fresh_map = False
        if self._new_map_since is not None:
            if time.monotonic() - self._new_map_since > self.FIRST_BLOOD_FAST_FOR:
                self._new_map_since = None
            elif self._scores_reset(players, self._player_stats):
                self._new_map_since = None
                fresh_map = True
                for stat in self._player_stats.values():
                    stat['kills'] = stat['deaths'] = stat['streak'] = 0

        # Lifetime K/D: one update per NAME per list, its rows added up.  A hung
        # player who rejoins is on the list twice for up to 2 minutes (old copy
        # with the score, new one at 0); one update per row made every list a
        # 'map reset' and counted the old copy's kills again (xresonance
        # 2026-12-10: +204 kills in 75 s).
        kd_rows = {}

        def kd_add(name, kills, deaths, streak):
            row = kd_rows.setdefault(name.lower(), [name, 0, 0, 0])
            row[1] += kills
            row[2] += deaths
            row[3] = max(row[3], streak)

        present = set()
        for p in players:
            name = p.get('name', '').strip()
            pid = p.get('id', '')
            if not name or not pid:
                continue

            try:
                k_val = p.get('kills', '0')
                d_val = p.get('deaths', '0')
                kills = int(k_val) if k_val != '-' else 0
                deaths = int(d_val) if d_val != '-' else 0
            except ValueError:
                continue
            present.add(pid)
            team = str(p.get('team', ''))
            known = self._player_stats.get(pid)
            if known is not None and known.get('name') and known['name'] != name:
                # Another player in this slot (or a new name): his own count
                # from what he has now; the old streak is not his (10 #7).
                self._player_stats[pid] = {'kills': kills, 'deaths': deaths, 'streak': 0, 'name': name,
                                           'team': team}
                kd_add(name, kills, deaths, 0)
                continue

            if self._stats_restored_until.get(name, 0) > time.time():
                self._player_stats[pid] = {'kills': kills, 'deaths': deaths, 'streak': 0, 'name': name,
                                           'team': team}
                continue

            if pid not in self._player_stats and fresh_map:
                self._player_stats[pid] = {'kills': 0, 'deaths': 0, 'streak': 0, 'name': name,
                                           'team': team}

            if pid not in self._player_stats:
                self._player_stats[pid] = {'kills': kills, 'deaths': deaths, 'streak': 0, 'name': name,
                                           'team': team}
                kd_add(name, kills, deaths, 0)
                continue

            prev = self._player_stats[pid]
            prev['name'] = name
            prev['team'] = team

            # First blood: ANY kill counts, also one in the same list as the
            # killer's own death - a trade, or a satchel that kills its owner too
            # (2026-11-22: both were skipped and the map's 4th kill got it).  The
            # list can't say who killed first when two players gain in one list,
            # so the first of them in list order gets it.  With the server on this
            # PC its memory decides instead (_memory_tick), in true order.
            if (
                kills > prev['kills']
                and self._first_blood_enabled
                and self._first_blood_ready
                and not self._first_blood_pending
                and not getattr(self, '_fb_memory_live', False)
                and not self._fb_restart_pending
            ):
                self._announce_first_blood(name)

            feed_live = getattr(self, '_feed_live', False)
            if feed_live:
                pass                              # the server's memory counts the sprees (_feed_tick)
            elif deaths > prev['deaths']:
                ended = prev['streak']
                prev['streak'] = 0
                if self._spree_end_enabled and ended >= self._spree_end_min:
                    self._spree_ended(name, ended)
            elif kills > prev['kills']:
                gained = kills - prev['kills']
                old_streak = prev['streak']
                new_streak = old_streak + gained
                prev['streak'] = new_streak
                self._announce_spree(name, old_streak, new_streak)

            prev['kills'] = kills
            prev['deaths'] = deaths

            streak_now = (self._mem_streaks.get(name.lower(), 0) if feed_live
                          else prev.get('streak', 0))
            kd_add(name, kills, deaths, streak_now)

        # Players gone from the list: their streak ends with them (10 #7).
        for pid in [pid for pid in self._player_stats if pid not in present]:
            del self._player_stats[pid]

        store = getattr(self.messages_tab, 'stats_store', None)
        if kd_enabled and store:
            # Only players whose numbers changed (or once a minute, for 'last
            # seen'), in one write (10 #15: one disk write per player per list
            # stuttered the window on a full server).
            moment = time.monotonic()
            rows = []
            for name, kills, deaths, streak in kd_rows.values():
                key = name.lower()
                last = self._kd_written.get(key)
                if last and last[:3] == (kills, deaths, streak) and moment - last[3] < 60:
                    continue
                self._kd_written[key] = (kills, deaths, streak, moment)
                rows.append((name, kills, deaths, streak))
            many = getattr(store, 'update_players', None)
            if many is not None:
                if rows:
                    many(rows)
            else:
                for row in rows:
                    store.update_player(*row)

    def _announce_spree(self, name, old_streak, new_streak):
        """The streak went from ``old_streak`` to ``new_streak``: say the highest
        step it passed, if any."""
        if not self._spree_enabled:
            return
        for t in sorted(self._spree_thresholds.keys(), reverse=True):
            if old_streak < t <= new_streak:
                if manual_mode.skip("Killing sprees"):
                    return
                template = self._spree_thresholds[t]
                if not chat_markup.visible(str(template or "")).strip():
                    return                  # an empty step says nothing (10 #11)
                step = sorted(self._spree_thresholds).index(t)
                line = announce_lines.fill(
                    announce_lines.auto_spree(template, step),
                    {"player": name}, {"player": self._team_colour(name)})
                # The two lowest steps give way first when chat is busy (10 #16).
                self._say("SPREE", [line], "Announce killing spree", first=name,
                          priority=1 if step < 2 else 2)
                return

    # ---- sending: the helper in colour, else the old way (announce_lines) -------------
    def _note_players(self, players):
        names, teams = [], {}
        for p in players or []:
            name = str(p.get('name', '')).strip()
            if not name or str(p.get('id', '')) == '0':
                continue
            names.append(name)
            teams[name] = p.get('team')
        self._players_now, self._teams = names, teams

    def _team_colour(self, name):
        return announce_lines.team_colour(self._teams.get(name))

    def _helper_ready(self):
        try:
            return bool(self.broadcast_ready())
        except Exception:
            return False

    def _within_budget(self, priority):
        """Room for one more announcement (10 #16)?  ``priority`` 0 = spree
        ended, 1 = a low spree step, 2 = the rest: the lower ones stop first."""
        if self._chat_budget <= 0:
            return True
        now = time.monotonic()
        self._said_times = [t for t in self._said_times if now - t < self.CHAT_WINDOW]
        room = {0: max(1, self._chat_budget - 2),
                1: max(1, self._chat_budget - 1)}.get(priority, self._chat_budget)
        return len(self._said_times) < room

    def _note_said(self):
        self._said_times.append(time.monotonic())

    def _say(self, tag, lines, context, first=None, priority=2):
        """Say one of ``lines`` (filled, may hold colour codes) to everyone.
        Through the helper when it is loaded: colour, 118 characters, any server.
        Else admin CHAT SEND: colour + 118 on a long-chat server, the plain words
        within 59 on a stock one.  ``first``: the player the line is about, the
        first name tried for the helper's send."""
        # A line of colour codes only is empty too (10 #11).
        lines = [line for line in lines if line and chat_markup.visible(line).strip()]
        if not lines:
            return
        if manual_mode.held(context):           # the send-layer backstop (pattern 6)
            return
        if not self._within_budget(priority):
            self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] {tag} not said: {len(self._said_times)} "
                f"announcements in the last {self.CHAT_WINDOW:.0f} s "
                f"(limit {self._chat_budget}): {chat_markup.visible(lines[0])}")
            return
        if self._helper_ready():
            text = announce_lines.choose(lines, announce_lines.HELPER_LIMIT, True, self._lead_rng)
            anchors = ([first] if first else []) + [n for n in self._players_now if n != first]
            for anchor in anchors[:3]:
                try:
                    sent = self.broadcast_line(anchor, text)
                except Exception:
                    sent = False
                if sent:
                    self._note_said()
                    self.log_text.append(f"[{time.strftime('%H:%M:%S')}] {tag}: {chat_markup.visible(text)}")
                    wire_log(f"[SPREE] {tag} (helper, everyone): {text}")
                    return
        text = announce_lines.choose(lines, chat_limit(), extended_chat(), self._lead_rng)
        self._note_said()
        # Already coloured and cut to fit by choose(): sent as it is.
        say_public(
            self, text, tone=chat_out.KEEP, context=context, about=first,
            on_sent=lambda message: self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] {tag}: {chat_markup.visible(message)}"),
            on_failed=lambda reason: self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] {tag} not sent: {reason}"),
        )

    # ---- spree ended -------------------------------------------------------------------
    def _spree_ended(self, name, kills):
        """From the player list: ``name`` died with a ``kills`` streak (the
        list only counts sprees while the server's memory can't be read)."""
        self._announce_spree_end(name, kills)

    def _announce_spree_end(self, name, kills, killer=None):
        """``killer``: who ended it, from the server's memory (None / "" =
        nobody known: the player list, a suicide, a team kill)."""
        if not self._spree_end_enabled or manual_mode.skip("Killing sprees"):
            return
        values = {"player": name, "kills": kills}
        colours = {"player": self._team_colour(name)}
        if killer and killer.strip().lower() != name.strip().lower():
            values["killer"] = killer
            colours["killer"] = self._team_colour(killer)
            line = announce_lines.fill(announce_lines.auto_lead(self._spree_end_with_killer),
                                       values, colours)
        else:
            line = announce_lines.fill(announce_lines.auto_lead(self._spree_end_without),
                                       values, colours)
        if "{killer}" in line:                          # an edited second line asking for one
            self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] SPREE ENDED not said ({name}): the "
                "'Otherwise' line asks for {killer}, and nobody ended this spree")
            return
        self._say("SPREE ENDED", [line], "Announce spree ended", first=name, priority=0)

    def _feed_wanted(self):
        """The kill feed runs for sprees, "spree ended", and first blood (its
        round-end latch is how the same map again is seen, verify V5)."""
        return self._spree_end_enabled or self._spree_enabled or self._first_blood_enabled

    def _start_end_watch(self, new_map):
        """Read kills from the server's memory while sprees, "spree ended" or
        first blood are on.  ``new_map``: a map change seen in the mission list."""
        if not self._feed_wanted():
            return
        if self._end_timer.isActive():
            if new_map and self._feed_live:
                return                          # the feed saw the round end itself (no double count)
        self._feed.start(new_map=new_map)
        if not self._end_timer.isActive():
            self._end_timer.start()

    def _stop_end_watch(self):
        self._end_timer.stop()
        self._feed.stop()
        self._set_feed_live(False)
        self._show_source()

    def _set_feed_live(self, live):
        """Switch who counts the sprees, carrying the streaks across by name."""
        if live == self._feed_live:
            return
        if live:
            self._mem_streaks = {}
            for stat in self._player_stats.values():
                name = str(stat.get('name', '')).strip().lower()
                if name and stat.get('streak', 0):
                    self._mem_streaks[name] = stat['streak']
            wire_log("[SPREE] sprees: reading kills from the server's memory")
        else:
            counts = getattr(self._feed, 'last_counts', {}) or {}
            for stat in self._player_stats.values():
                name = str(stat.get('name', '')).strip().lower()
                stat['streak'] = self._mem_streaks.get(name, 0)
                if name in counts:
                    # The list carries on from what the memory last saw, not
                    # from its own older count: those kills are counted (10 #6).
                    stat['kills'], stat['deaths'] = counts[name]
            wire_log(f"[SPREE] sprees: server memory not readable ({self._feed.status}) "
                     "- the player list counts them")
        self._feed_live = live
        self._show_source()

    def _feed_tick(self):
        """Twice a second while sprees or "spree ended" are on: every kill and
        death since the last read, in the order they happened (kill_feed_memory)."""
        if not self._feed_wanted():
            self._stop_end_watch()
            return
        # No 'skip' here: Keep Stats' restored() rebases the memory readers
        # themselves, so a player's real kills in those 12 s count (10 #20).
        events = self._feed.poll()
        self._set_feed_live(events is not None)
        if events:
            self._feed_events(events)

    def _feed_event(self, event):
        self._feed_events([event])

    def _feed_events(self, events):
        """One read's events (10 #8): several kills by one player in the same
        read say only the highest step they crossed, and more than
        MAX_KILLS_PER_READ in half a second are not believed."""
        gains = {}
        for event in events:
            if event.kind == "kill" and event.name.strip():
                key = event.name.strip().lower()
                gains[key] = gains.get(key, 0) + 1
        doubted = {key for key, count in gains.items() if count > self.MAX_KILLS_PER_READ}
        for key in doubted:
            moment = time.monotonic()
            if moment - self._jump_noted.get(key, float("-inf")) >= 60:
                self._jump_noted[key] = moment
                text = (f"{key}: {gains[key]} kills in one half-second read - not believed, "
                        "not counted for sprees")
                wire_log(f"[SPREE] {text}")
                self.log_text.append(f"[{time.strftime('%H:%M:%S')}] {text}")
        runs = {}                                       # key -> (name, streak before this read's kills)

        def flush(key):
            if key in runs:
                name, before = runs.pop(key)
                self._announce_spree(name, before, self._mem_streaks.get(key, 0))

        for event in events:
            if event.kind == "reset":
                runs.clear()
                self._mem_streaks = {}
                if getattr(event, "other", "") == "round over":
                    self._latch_round_over = True       # a new round follows (10 #3)
                continue
            key = event.name.strip().lower()
            if not key:
                continue
            if event.kind == "kill":
                if key in doubted:
                    continue
                runs.setdefault(key, (event.name, self._mem_streaks.get(key, 0)))
                self._mem_streaks[key] = self._mem_streaks.get(key, 0) + 1
            elif event.kind == "left":
                runs.pop(key, None)
                self._mem_streaks.pop(key, None)        # silently: he left (10 #7)
            elif event.kind == "death":
                flush(key)
                self._feed_death(event, key)
        for key in list(runs):
            flush(key)

    def _feed_death(self, event, key):
        ended = self._mem_streaks.pop(key, 0)
        if self._spree_end_enabled and ended >= self._spree_end_min:
            killer = event.other or ""
            wire_log(f"[SPREE] from memory: {event.name} died on a {ended} streak"
                     + (f", killed by {killer}" if killer else "")
                     + (f" (frame {event.clock})" if event.clock is not None else ""))
            self._announce_spree_end(event.name, ended, killer)

    def _announce_first_blood(self, name):
        """First blood to ``name`` (from the server's memory or the player list)."""
        if manual_mode.skip("First blood"):
            # Said by the other WolfRAT: it is no longer to come here.
            self._first_blood_ready = False
            self._remember_first_blood("")
            return
        fb_msg = self._first_blood_line(name)
        self._first_blood_pending = True
        # Through the one send helper (review 2026-12-15): the chat helper when
        # it is loaded (colour on a stock server too, 10 #4), else admin chat.
        say_public(
            self, fb_msg, tone=chat_out.PUNISH, context="Announce first blood",
            about=name,
            on_sent=lambda message, who=name: self._first_blood_sent(message, who),
            on_failed=lambda reason, who=name: self._first_blood_failed(reason, who),
        )

    def _first_blood_line(self, name):
        """The coloured line (say_public sends the plain words on a stock server
        without the helper).  A ``<`` / ``>`` in the name can't start a colour
        code."""
        colour, _plain = random.choice(self._first_blood_templates)
        line = colour.replace('{player}', chat_markup.safe_name(name))
        sent_as = chat_out.for_admin(line, extended_chat())
        if len(sent_as) > chat_limit():
            line = f"<c{chat_out.TONES[chat_out.PUNISH]}>FIRST BLOOD: {chat_markup.safe_name(name)}"
        return line

    def _remember_first_blood(self, name):
        """Saved for this map, so a WolfRAT restart does not say it again."""
        current = getattr(self, '_last_map', None)
        if current:
            self._fb_store.announced(current, name)

    def _first_blood_sent(self, message, name=""):
        self._note_said()          # never held back, but counted (round 2, verify V4)
        self._first_blood_pending = False
        self._first_blood_ready = False
        self._remember_first_blood(name)
        self.log_text.append(
            f"[{time.strftime('%H:%M:%S')}] FIRST BLOOD: {message}"
        )

    def _first_blood_failed(self, reason="", name=""):
        """Not said.  It is never handed to the next killer (10 #1): a lost
        link tries once more for the same player; anything else ends first
        blood for this round."""
        self._first_blood_pending = False
        self._first_blood_ready = False
        outcome = send_outcome(reason)
        reason = str(reason)
        if outcome == MAYBE_SENT:
            # In flight: probably shown.  Said once, never twice (verify S2).
            self._remember_first_blood(name)
            self.log_text.append(
                f"[{time.strftime('%H:%M:%S')}] FIRST BLOOD ({name}): no answer from the "
                f"server - probably shown, not repeated ({reason})")
            return
        if outcome == UNSENT and not self._fb_retried:
            self._fb_retried = True
            round_now = self._round
            schedule_once(self, self.FIRST_BLOOD_RETRY_MS,
                          lambda: self._retry_first_blood(name, round_now))
            what = f"tried again for {name} in {self.FIRST_BLOOD_RETRY_MS // 1000} s"
        else:
            self._remember_first_blood(name)
            what = "not given to anyone else this round"
        self.log_text.append(
            f"[{time.strftime('%H:%M:%S')}] FIRST BLOOD not sent ({name}): {reason} - {what}")

    def _retry_first_blood(self, name, round_id):
        if round_id != self._round or not self._first_blood_enabled:
            return                                      # a new round since: it is due afresh
        self._announce_first_blood(name)



class MissionsStore:
    """Persistent store of available missions (maps) on the server.
    Fetches on connect, saves to JSON, used by Mods tab for !map lookup.
    """

    def __init__(self, runtime: DesktopRuntime | None = None):
        self.runtime = runtime or DesktopRuntime.production()
        self._data = {'rotation': [], 'available': [], 'updated': None}
        self._missions_tab = None  # set by MainWindow, called after on-connect fetch
        self._load()

    def _path(self):
        return str(self.runtime.path("wolfrat_missions.json"))

    _LABEL = "The map list cache (wolfrat_missions.json)"

    def _load(self):
        # safe_store (review-1215 17-core pattern 1): a damaged file is kept
        # aside; a list where a group belongs no longer stops WolfRAT opening.
        data = safe_store.load_data(self._path(), label=self._LABEL)
        for key in ('rotation', 'available'):
            value = data.get(key)
            if key in data and not isinstance(value, list):
                safe_store.pick(data, key, [], list, label=self._LABEL)      # one log line
            data[key] = ([m for m in value if isinstance(m, dict) and isinstance(m.get('file'), str)
                          and isinstance(m.get('name'), str)] if isinstance(value, list) else [])
        data.setdefault('updated', None)
        self._data = data
        self._saved_body = None

    def _save(self):
        # Written only when the maps changed, not on every poll (review-1215
        # 05-missions: ~17,000 writes a day).
        body = {k: v for k, v in self._data.items() if k != 'updated'}
        if body == getattr(self, '_saved_body', None):
            return
        self._data['updated'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        if safe_store.save(self._path(), self._data, label=self._LABEL):
            self._saved_body = json.loads(json.dumps(body))

    @staticmethod
    def _clean(raw):
        """Extract clean map name from a raw mission line.
        '0: TD-BattleoftheBulge.bms - (2x) () () <> <NEXT MISSION>' -> 'TD-BattleoftheBulge.bms'
        '0. DM-COD4Killhouse.npj (Description)' -> 'DM-COD4Killhouse.npj'
        '10: AS - Cool Map.bms - (2x)' -> 'AS - Cool Map.bms'
        """
        import re
        name = raw.strip()
        m = re.match(r'^\d+[.:]\s*', name)
        if m:
            name = name[m.end():]

        ext_match = re.search(r'(?i)\.(bms|npj|npz)\b', name)
        if ext_match:
            return name[:ext_match.end()].strip()

        # Fallback if no extension
        if ' - ' in name:
            name = name.split(' - ', 1)[0].strip()
        elif ' (' in name:
            name = name.split(' (', 1)[0].strip()
        return name

    @staticmethod
    def _strip_ext(filename):
        """Remove .bms/.npj/.npz extension."""
        for ext in ('.bms', '.npj', '.npz'):
            if filename.lower().endswith(ext):
                return filename[:-len(ext)]
        return filename

    def update_rotation(self, missions_list):
        """Update rotation from 'mission list' response (list of raw lines)."""
        self._data['rotation'] = []
        for raw in missions_list or ():
            full = self._clean(raw)
            if full:
                self._data['rotation'].append({'name': self._strip_ext(full), 'file': full})
        self._save()

    def update_available(self, data_str):
        """Update available maps from 'mission available' response (raw text)."""
        self._data['available'] = self.parse_available(data_str)
        self._save()
        # Refresh the MissionsTab table if linked
        if self._missions_tab:
            try:
                self._missions_tab.load_available_from_store()
            except Exception:
                pass

    @classmethod
    def parse_available(cls, data_str):
        """[{'name', 'file'}] from MISSION AVAILABLE text: the ONE parser
        (the Missions tab used to have a second, weaker one, 05 A16)."""
        out = []
        import re
        for line in (data_str or "").splitlines():
            line = line.strip()
            if not line:
                continue

            m = re.match(r'^\d+[.:]\s*', line)
            if m:
                line = line[m.end():]

            ext_match = re.search(r'(?i)\.(bms|npj|npz)\b', line)
            if not ext_match:
                continue

            filename = line[:ext_match.end()].strip()

            desc = line[ext_match.end():].strip()
            if desc.startswith('-'):
                desc = desc[1:].strip()
            if desc.startswith('('):
                desc = desc[1:].strip()
            if desc.endswith(')'):
                desc = desc[:-1].strip()

            if filename:
                # Use description as the display name if available
                name = desc if desc else cls._strip_ext(filename)
                out.append({'name': name, 'file': filename})
        return out

    @property
    def prefer_tac(self):
        return getattr(self, '_prefer_tac', True)

    @prefer_tac.setter
    def prefer_tac(self, val):
        self._prefer_tac = val

    def entries(self, extra_rotation=()) -> list:
        """Every map WolfRAT knows: the rotation first (it wins a duplicate), then
        what the server can load. ``extra_rotation`` = raw MISSION LIST lines."""
        # The rotation only knows file names; the server's list has the proper names.
        nice = {e['file'].casefold(): e['name'] for e in self._data.get('available', [])}
        out = [map_match.MapEntry(nice.get(e['file'].casefold(), e['name']), e['file'], 'rotation')
               for e in self._data.get('rotation', [])]
        for raw in extra_rotation or ():
            clean = self._clean(raw)
            if clean:
                out.append(map_match.MapEntry(nice.get(clean.casefold(), self._strip_ext(clean)),
                                              clean, 'rotation'))
        out += [map_match.MapEntry(e['name'], e['file'], 'available')
                for e in self._data.get('available', [])]
        return out

    def match(self, query, extra_rotation=()) -> "map_match.MapMatch":
        """The map a mod meant, or the choices when several fit equally well
        (see map_match.py)."""
        return map_match.find(query, self.entries(extra_rotation), prefer_tac=self.prefer_tac)

    def find(self, query):
        """Search for a map by name. Returns (name, file, source) or (None, None, None).
        source is 'rotation' or 'available'. Several equally good maps = None."""
        result = self.match(query)
        if result.entry is None:
            return None, None, None
        return result.entry.name, result.entry.file, result.entry.source

    @property
    def rotation_count(self):
        return len(self._data.get('rotation', []))

    @property
    def available_count(self):
        return len(self._data.get('available', []))


# One rule for the game, the Settings tab and the phone (vote_rules; round 2 NF2).
votes_needed = vote_rules.votes_needed


def read_vote_settings(cfg, label):
    """(vote on, vote %, skip on, skip %) from wolfrat_mods.json as the owner
    may have written it (review 06-settings 4): "false" / "no" / 0 = off, "60"
    = 60, held to 51-90.  Anything else keeps the default (on, 51) with one
    log line.  The Settings tab and the Mods tab both read it here."""
    cfg = cfg if isinstance(cfg, dict) else {}

    def switch(key):
        if key not in cfg:
            return True
        value = vote_rules.vote_switch(cfg[key])
        return safe_store.pick({key: cfg[key] if value is None else value}, key, True, bool,
                               label=label)

    def percent(key):
        if key not in cfg:
            return vote_rules.DEFAULT_VOTE_PERCENT
        value = vote_rules.vote_percent(cfg[key])
        return safe_store.pick({key: cfg[key] if value is None else value}, key,
                               vote_rules.DEFAULT_VOTE_PERCENT, int,
                               lo=vote_rules.VOTE_PERCENT_MIN, hi=vote_rules.VOTE_PERCENT_MAX,
                               label=label)

    return (switch('vote_enabled'), percent('vote_threshold'),
            switch('skip_enabled'), percent('skip_threshold'))


class ModsTab(QWidget):
    """Moderator management - assign mods, track their commands."""

    def __init__(
        self,
        server: ServerManager,
        missions_store: MissionsStore,
        runtime: DesktopRuntime | None = None,
    ):
        super().__init__()
        self.server = server
        self.runtime = runtime or DesktopRuntime.production()
        self._admin_futures = QtAdminDispatcher(
            parent=self, error_sink=self._admin_operation_error
        )
        self.missions_store = missions_store
        self.messages_tab = None  # set by MainWindow cross-tab wiring
        self.lag_comp_panel = None  # set by MainWindow cross-tab wiring (!mycomp)
        self._mycomp_last = {}  # lowercase player name -> time of their last !mycomp
        self._mycmd_last = {}  # lowercase player name -> time of their last !mycmd
        self._mmr_last = {}    # lowercase player name -> time of their last !mmr
        self._stats_last = {}  # lowercase player name -> time of their last !stats / !rank / !kd (04 #11)
        self.match_records_panel = None   # set by the main window: the ratings behind !mmr
        # !mycmd: (name, line) -> True when the line went to that player only
        # (MainWindow points it at the rank-sound helper), and the player
        # commands this server answers.  None = nothing private can be sent.
        self.private_line = None
        self.player_commands = None
        # Without the helper (2026-12-16): (name, lines) -> True when the same
        # lines went out from the server script's fixed table (whisper.py);
        # (name) -> True when the short 'can't send that privately' did;
        # () -> the helper's state in plain words for the log.
        self.private_fallback = None
        self.private_note = None
        self.private_status = None
        # (kind, name, who) after the server took a kick, ban or warning: the
        # phone page's alerts (MainWindow points it at the web server).
        self.on_admin_event = None
        self.roster = ModRoster()  # who is a mod, at which rank
        self._chat_initialized = False
        # No player !vote / !skip near the end of a map (vote_end_guard, Dale
        # 2026-12-03).  Wired by the main window: whole minutes left (None =
        # unknown / co-op) and whether the round is over (None = can't read).
        self.minutes_left = lambda: None
        self.round_over_now = lambda: None
        # Map vote state
        self._vote_enabled = True  # controlled from Settings tab
        self._vote_threshold = 51  # controlled from Settings tab
        self._vote_active = False
        self._vote_map_name = None
        self._vote_map_file = None
        self._vote_map_entry = None
        self._vote_source = None
        self._vote_voters = set()  # lowercase player names
        self._vote_total = 0
        self._vote_transition_pending = False
        self._vote_timer = QTimer(self)
        self._vote_timer.setSingleShot(True)
        self._vote_timer.timeout.connect(self._vote_expired)
        # Skip vote state
        self._skip_enabled = True  # controlled from Settings tab
        self._skip_threshold = 51  # controlled from Settings tab
        self._skip_active = False
        # The 15-minute pause after a failed !vote / a passed or failed !skip,
        # per server, kept on disk (vote_pause.py; Dale 2026-12-15).
        self._vote_pause = vote_pause.VotePause(self.runtime.path("wolfrat_vote_pause.json"))
        # A !vote / !skip typed on the phone is the admin's own doing (Dale
        # 2026-12-16: it must work in Manual mode when votes are on): its !yes
        # count, 20 s / 40 s lines, result and map change are never held.
        self._vote_by_hand = False
        self._skip_by_hand = False
        self._last_map_key = None   # the map being played (cancels votes at a change)
        self._list_last = {}        # lowercase name -> time of their last !list
        self.switch_word = lambda: '!switch'   # the Chat Bot's live word (None = off), wired by MainWindow
        self._list_said_at = 0.0    # last public !list answer (any player)
        self._ping_last = {}        # lowercase name -> time of their last !ping
        self._skip_voters = set()
        self._skip_total = 0
        self._skip_transition_pending = False
        self._skip_timer = QTimer(self)
        self._skip_timer.setSingleShot(True)
        self._skip_timer.timeout.connect(self._skip_expired)
        self._load_config()
        self._build_ui()

    @property
    def mods(self):
        """{lowercase_name: display_name} of everyone holding any rank."""
        return self.roster.names()

    # ---- players' !vote / !skip: pause, one at a time (review-1215) ----

    @staticmethod
    def _pause_server():
        """The connected server's key (host:port), as Manual mode keeps it."""
        try:
            return manual_mode.state.key or ""
        except Exception:
            return ""

    @property
    def _skip_cooldown_until(self):
        return self._vote_pause.until(self._pause_server(), "skip")

    @_skip_cooldown_until.setter
    def _skip_cooldown_until(self, until):
        self._vote_pause.set_until(self._pause_server(), "skip", until)

    def player_vote_running(self):
        """True while a players' !vote or !skip runs (Map Voting waits)."""
        return bool(self._vote_active or self._skip_active)

    def _hand_vote_running(self):
        """True while a !vote / !skip started on the phone is running."""
        return bool((self._vote_active and self._vote_by_hand)
                    or (self._skip_active and self._skip_by_hand))

    def _as_started(self, by_hand):
        """The block runs as the admin's own doing when the vote was started
        on the phone (never held in Manual mode), else as it is."""
        return manual_mode.by_hand() if by_hand else contextlib.nullcontext()

    def _on_server(self, names):
        """The lower-case ``names`` of players still on the server: a voter
        who left (or rejoined under another name) no longer counts (08 3.12)."""
        here = {str(p.get('name', '')).strip().lower()
                for p in (getattr(self.server, 'players', None) or ())}
        return {n for n in names if n in here}

    @staticmethod
    def _fit_line(head, name, tail):
        """head + name + tail in one chat line: the map name is trimmed, the
        fixed words kept (08 3.16: '- !yes. 60 seconds.' used to spill)."""
        room = CHAT_MAX_LEN - len(head) - len(tail)
        name = str(name or "")
        if len(name) > room:
            name = name[:max(1, room - 3)].rstrip() + "..."
        return f"{head}{name}{tail}"

    def on_missions_updated(self, _missions=None):
        """Each mission list read: when the map being played changes, a
        players' vote still running is dropped with one line (08 3.10: it used
        to carry on and switch the fresh map away)."""
        entries = getattr(self.server, 'mission_entries', None) or ()
        current = next((m.filename.casefold() for m in entries
                        if getattr(m, 'is_current', False)), None)
        if current is None:
            return
        previous, self._last_map_key = self._last_map_key, current
        if previous is None or previous == current:
            return
        stopped = []
        if self._vote_active and not self._vote_transition_pending:
            self._vote_timer.stop()
            self._vote_active = False
            stopped.append("map vote")
        if self._skip_active and not self._skip_transition_pending:
            self._skip_timer.stop()
            self._skip_active = False
            stopped.append("skip vote")
        if stopped:
            hand = (("map vote" in stopped and self._vote_by_hand)
                    or ("skip vote" in stopped and self._skip_by_hand))
            with self._as_started(hand):
                self._send_mod_chat("Vote cancelled: the map changed.",
                                    "Cancel player vote at map change")
            self.mod_log.addItem(
                f"[{time.strftime('%H:%M:%S')}] The map changed: "
                f"{' and '.join(stopped)} cancelled")
            wire_log(f"[VOTE] {', '.join(stopped)} cancelled: map changed")

    def reset_chat(self):
        """Nothing to reset: the server manager hands each chat line over once
        (review 2026-12-15 pattern 7) and decides which window is old chat."""

    def on_connect(self):
        """Called on (re)connect.  The old 'skip the first batch' is gone: after
        a map change the first lines of the new map are commands too (08-chat-bot
        3.17); old chat after starting is held back by the server manager."""

    def _admin_operation_error(self, message):
        self.server._log(message)
        if hasattr(self, "mod_log"):
            self.mod_log.addItem(
                f"[{time.strftime('%H:%M:%S')}] ERROR: {message}"
            )

    def _private_fallback_answer(self, command, sender, lines):
        """!mycmd / !mmr when the helper did not take the answer: the script's
        fixed lines (``lines``), else the short note, else nothing; the log and
        the Mods page say which, and why in plain words."""
        how = "nothing said"
        if lines and self.private_fallback is not None and self.private_fallback(sender, lines):
            how = "sent from the server script's fixed lines"
        elif self.private_note is not None and self.private_note(sender):
            how = "told 'can't send that privately right now'"
        why = ""
        if self.private_status is not None:
            try:
                why = str(self.private_status() or "")
            except Exception:
                why = ""
        if how == "nothing said":
            wire_log(f"[MODS] {command}: no private chat for {sender} - nothing said")
        else:
            wire_log(f"[MODS] {command}: {sender} {how} (the private-line helper is not in the server)")
        if hasattr(self, "mod_log"):
            self.mod_log.addItem(
                f"[{time.strftime('%H:%M:%S')}] {command} from {sender}: {how}."
                + (f" {why}" if why else ""))

    def _reply_privately(self, sender, kind, public_text, context):
        """Whisper when the server can (whisper.py); public chat otherwise."""
        whisperer = getattr(self, 'whisperer', None)
        if sender and sender != 'web_admin' and whisperer is not None and whisperer.whisper_to(sender, kind):
            wire_log(f"[MODS] whispered '{kind}' reply to {sender}")
            return None
        return self._send_mod_chat(public_text, context)

    def _send_mod_chat(self, message, context="Send moderator chat"):
        """Every reply, refusal and moderator line from this tab: coloured,
        and held in Manual mode unless it is the admin's own doing (the
        phone, "Try it now": manual_mode.by_hand())."""
        return say_public(self, message, tone=chat_out.REPLY, context=context)

    # !reload: MainWindow points this at MissionsTab.rescan_from_chat (the
    # Rescan Maps button).  None (tests, no Missions tab) = not available.
    reload_maps = None

    # Chat commands any player may use (answered before the mod check).
    PLAYER_COMMANDS = frozenset({
        '!stats', '!rank', '!kd', '!ping', '!mycomp', '!mycmd', '!list',
        '!vote', '!skip', '!yes', '!switch', '!mmr',
    })
    # Typed on the phone these mean nothing: they are about the player typing.
    PLAYER_ONLY_COMMANDS = frozenset({
        '!switch', '!mycomp', '!mycmd', '!yes', '!ping', '!mmr',
        '!1', '!2', '!3', '!4', '!5',
    })

    @staticmethod
    def _mod_commands():
        """Commands for mods (each rank allows some), plus the map vote numbers."""
        return {
            '!warn', '!kick', '!ban', '!unban', '!swap', '!kill', '!next', '!map',
            '!setnext', '!add', '!remove', '!1', '!2', '!3', '!4', '!5',
            '!startvote', '!startgame', '!mixteams', '!balanceteams', '!time',
            '!gametime', '!mod', '!unmod', '!autobalance', '!mmrbalance',
            '!reload',
            *weather.CHAT_COMMANDS,
        }

    @staticmethod
    def _time_of_day(text):
        """What was typed after !time, as (hour, minute); None when it is not
        a time.  "9" and "09" are 09:00, "930" and "9:30" are 09:30, "1830"
        and "18:30" are 18:30."""
        text = str(text or "").strip()
        if ':' in text:
            hours, _, minutes = text.partition(':')
            if len(minutes) != 2:
                return None
        elif len(text) <= 2:
            hours, minutes = text, '00'
        else:
            hours, minutes = text[:-2], text[-2:]
        if not (text.isascii() and hours.isdigit() and minutes.isdigit()) or len(hours) > 2:
            return None
        hour, minute = int(hours), int(minutes)
        if hour > 23 or minute > 59:
            return None
        return hour, minute

    def run_web_command(self, message):
        """A !command typed on the phone page: run it here as Web Admin.

        The web server hands it straight here; it is not posted to chat and
        read back.  Manual mode does not stop it: the admin typed it, same as
        a button (Dale, 2026-11-23).  Returns what the phone shows: when the
        command did not run, the reason (it is not posted in game chat).
        """
        text = " ".join(str(message or "").split())
        if not text.startswith('!'):
            return {'ok': False, 'error': 'A command starts with !'}
        parts = text.split(None, 1)
        cmd = parts[0].lower()
        if cmd in self.PLAYER_ONLY_COMMANDS:
            return {'ok': False, 'command': cmd,
                    'error': f'{cmd} is for players in the game'}
        if cmd not in self.PLAYER_COMMANDS and cmd not in self._mod_commands():
            return {'ok': False, 'command': cmd, 'error': f'Unknown command: {cmd}'}
        if cmd in ('!kd', '!stats', '!rank') and len(parts) < 2:
            return {'ok': False, 'command': cmd,
                    'error': f'Add a player name: {cmd} <name>'}
        wire_log(f"[MODS] Web Admin typed: {text[:200]}")
        refusals = []
        with manual_mode.by_hand():
            self._check_mod_command(text, typed_on_phone=True, refusals=refusals)
        if refusals:
            wire_log(f"[MODS] Web Admin {cmd} not run: {refusals}")
            return {'ok': False, 'command': cmd, 'error': ' '.join(refusals)}
        return {'ok': True, 'command': cmd}

    def _clear_mod_log(self):
        """Clear Log asks first; the dated file keeps every line either way (11-mods 3.9)."""
        if table_selection.confirm(
                self, "Clear Mod activity",
                "Clear the Mod activity list on screen? Every line stays in the dated "
                "file in WolfRAT's logs folder."):
            QListWidget.clear(self.mod_log)

    def _submit_mod_action(
        self,
        operation,
        *,
        context,
        announcement=None,
        log_message=None,
        on_success=None,
        on_failure=None,
        policy=CompletionPolicy.VERIFIED,
        event=None,
        failure_message=None,
    ):
        """``event`` = (kind, name, who) for a kick / ban / warn: told to
        ``on_admin_event`` once the server took it.  ``failure_message``: the Mod
        activity line when the server refused it (with the moderator's name, 11-mods 3.9).

        Automatic (a player's chat command): held in Manual mode.  Typed on
        the phone (inside manual_mode.by_hand()): never held, and its
        announcement afterwards is the admin's doing too."""
        hand = manual_mode.acting_by_hand()

        def accepted(result):
            if log_message:
                self.mod_log.addItem(log_message)
            if on_success is not None:
                on_success(result)
            if announcement:
                if hand:
                    with manual_mode.by_hand():
                        self._send_mod_chat(announcement, f"{context} announcement")
                else:
                    self._send_mod_chat(announcement, f"{context} announcement")
            hook = self.on_admin_event
            if event is not None and hook is not None:
                try:
                    hook(*event)
                except Exception as error:      # never break the action for the alerts
                    wire_log(f"[MODS] alert for {context} failed: {error}")

        failed = on_failure
        if failure_message:
            def failed(message, _then=on_failure):
                self.mod_log.addItem(f"{failure_message}: {message}")
                if _then is not None:
                    _then(message)

        return submit_admin(
            self,
            operation,
            accepted,
            context,
            failed,
            policy=policy,
            automatic=True,
        )

    def _start_skip_transition(self, announcement, log_message):
        if self._skip_transition_pending:
            return
        if not self._skip_by_hand and manual_mode.skip("Skip vote"):
            self._skip_timer.stop()
            self._skip_active = False
            return
        self._skip_transition_pending = True
        self._skip_timer.stop()
        with self._as_started(self._skip_by_hand):
            self._submit_mod_action(
                lambda: self.server.cycle_mission(),
                context="Cycle mission after skip vote",
                announcement=announcement,
                log_message=log_message,
                on_success=lambda _result: self._skip_transition_succeeded(),
                on_failure=lambda message: self._skip_transition_failed(message),
            )

    def _skip_transition_succeeded(self):
        self._skip_transition_pending = False
        self._skip_active = False
        self._vote_pause.start(self._pause_server(), "skip")

    def _skip_transition_failed(self, message=""):
        self._skip_transition_pending = False
        self._skip_active = False
        # 08 3.11: players were told nothing when the skip could not happen.
        with self._as_started(self._skip_by_hand):
            if "crash the server" in str(message or ""):
                # Round 2 N1: the next row's file name is over 31 characters.
                self._send_mod_chat("Skip passed, but the next map would crash the server.",
                                    "Announce refused skip")
                return
            self._send_mod_chat("Skip vote passed, but the server would not skip.",
                                "Announce failed skip")

    def _rotation_examples(self):
        """'Rotation maps only, e.g. A, B' in one chat line."""
        line = "Rotation maps only"
        names = []
        for entry in self.missions_store._data.get('rotation', []):
            name = str(entry.get('name') or entry.get('file') or '')
            file = str(entry.get('file') or '')
            if (name and name not in names and not map_names.too_long(file)
                    and not map_names.looks_coop_or_training(file, name)):
                names.append(name)
        shown = []
        for name in names:
            candidate = line + ", e.g. " + ", ".join(shown + [name])
            if len(candidate) > CHAT_MAX_LEN:
                break
            shown.append(name)
        if not shown:
            return "Only maps in the rotation can be voted."
        return line + ", e.g. " + ", ".join(shown)

    def _next_map_too_long(self):
        """True when a plain cycle would load a 32+ character row (N1)."""
        finder = getattr(self.server, "_next_mission_filename", None)
        try:
            name = finder() if finder is not None else None
        except Exception:
            name = None
        return bool(name) and map_names.too_long(name)

    def _start_vote_transition(self, announcement, log_message):
        if self._vote_transition_pending:
            return
        if not self._vote_by_hand and manual_mode.skip("Player map vote"):
            self._vote_timer.stop()
            self._vote_active = False
            return
        self._vote_transition_pending = True
        self._vote_timer.stop()
        target = (
            self._vote_map_entry
            if self._vote_source == "rotation"
            else self._vote_map_file
        )
        # Only maps already in the rotation can be voted (Dale 2026-12-15), so
        # a passed vote never adds a map to the rotation for good (08 3.3).
        with self._as_started(self._vote_by_hand):
            self._submit_mod_action(
                lambda: self.server.switch_mission(target, add_if_missing=False),
                context=f"Switch to voted mission {self._vote_map_name}",
                announcement=announcement,
                log_message=log_message,
                on_success=lambda _result: self._vote_transition_succeeded(),
                on_failure=lambda _message: self._vote_transition_failed(),
            )

    def _vote_transition_succeeded(self):
        self._vote_transition_pending = False
        self._vote_active = False

    def _vote_transition_failed(self):
        self._vote_transition_pending = False
        self._vote_active = False
        # 08 3.11: a passed vote that could not switch used to say nothing.
        with self._as_started(self._vote_by_hand):
            self._send_mod_chat("Vote passed, but the map could not be loaded.",
                                "Announce failed map vote switch")

    def _start_forced_map_vote(self, map_tab, now, sender):
        map_tab._start_vote()
        self.mod_log.addItem(
            f"[{now}] {sender} triggered an early map vote"
        )

    def _mod_team_workflow_succeeded(self, results, log_message):
        for line in results:
            self.server._log(line)
        self.mod_log.addItem(log_message)
        # The automatic balance is told who moved, as after the Players tab buttons
        # (04-players B11 / #35), so it does not move them again straight after.
        moved = [line[len("Swapping "):] for line in results if str(line).startswith("Swapping ")]
        panel = getattr(self, 'auto_balance_panel', None)
        if moved and panel is not None:
            try:
                panel.manual_moved(moved)
            except Exception as error:          # never break the command for this
                wire_log(f"[MODS] could not tell the auto-balance who moved: {error}")

    def _config_path(self):
        return str(self.runtime.path("wolfrat_mods.json"))

    _MODS_LABEL = "Your moderators and ranks (wolfrat_mods.json)"

    def _load_config(self):
        # safe_store (review-1215 11-mods 3.6, 17-core pattern 1): a damaged
        # file is kept aside and the owner told; one wrong vote value falls
        # back to its own default.  The Settings tab's vote / skip boxes read
        # and write through this tab, so the file has one writer.
        cfg = safe_store.load_data(self._config_path(), label=self._MODS_LABEL,
                                   check=lambda d: (ModRoster.from_config(d), None)[1])
        if not cfg:
            return
        self.roster = ModRoster.from_config(cfg)
        label = self._MODS_LABEL
        # Saved by WolfRAT 2.10.44 or older with a mark for a letter outside
        # plain English: this WolfRAT reads the letter itself, so the name no
        # longer matches.  Not matched loosely (a look-alike would become a
        # moderator, review-1215 verify N-B3): the owner is told (N-S3).
        saved = [*(n for key in ('mods', 'mod_ranks')
                   for n in (cfg.get(key) if isinstance(cfg.get(key), (list, dict)) else ()))]
        marked = sorted({n for n in saved if isinstance(n, str) and '�' in n})
        if marked:
            safe_store.report_value(
                label, self._config_path(),
                f"{len(marked)} moderator name(s) were saved by an older WolfRAT with a mark "
                f"where a letter was ({', '.join(marked[:5])}). WolfRAT now reads those "
                f"letters as they are, so their commands are not recognised: remove them on "
                f"the Mods tab and add them again by their name on the server.")
        # The same reader as the Settings tab (review 06-settings 4).
        (self._vote_enabled, self._vote_threshold,
         self._skip_enabled, self._skip_threshold) = read_vote_settings(cfg, label)

    def _save_config(self):
        cfg = {**self.roster.to_config(), 'vote_enabled': self._vote_enabled, 'vote_threshold': self._vote_threshold, 'skip_enabled': self._skip_enabled, 'skip_threshold': self._skip_threshold}
        return safe_store.save(self._config_path(), cfg, label=self._MODS_LABEL)

    def _build_ui(self):
        layout = QHBoxLayout(self)

        # LEFT: Mod list. The column scrolls on a short (1024x768) desktop
        # instead of crushing the moderator list.
        left_scroll, left_col = scroll_column()

        # People (who holds which rank) and Ranks (what each rank may type)
        self.ranks_panel = ModRanksPanel(
            self.roster,
            changed=self._roster_changed,
            log=lambda text: self.mod_log.addItem(
                f"[{time.strftime('%H:%M:%S')}] {text}"
            ),
        )
        left_col.addWidget(self.ranks_panel, 1)

        # (The "Map Database" box with "Refresh Maps from Server" was here until
        # Rescan Maps came.  Taken out, Dale 2026-12-06: both lists are read at every
        # connect, the rotation every poll, and again after Rescan Maps; the
        # Missions tab has the Refresh buttons.)

        # A little fanfare (and thunder) when a moderator joins
        self.entrance_panel = ModEntrancePanel(
            os.path.dirname(self._config_path()),
            announce=lambda text: self._send_mod_chat(text, "Moderator entrance"),
            flash=self._entrance_flash,
            log=self._entrance_log,
        )
        left_col.addWidget(self.entrance_panel)
        # What is said when !mod gives somebody a rank (who may type it is a
        # tick-box on the Ranks page)
        self.grant_panel = ModGrantPanel(
            os.path.dirname(self._config_path()),
            announce=lambda text: self._send_mod_chat(text, "New moderator"),
            flash=self._grant_flash,
            log=self._entrance_log,
            allowed_ranks=lambda: self.roster.ranks_allowing('!mod'),
        )
        left_col.addWidget(self.grant_panel)
        # the ranks panel takes whatever height is left over
        self.ranks_panel.setMinimumHeight(400)
        # wide enough that the scroll bar never covers the buttons
        left_scroll.setMinimumWidth(left_scroll.widget().minimumSizeHint().width() + 22)

        layout.addWidget(left_scroll, 1)

        # RIGHT: command reference + mod activity, one tab each so neither
        # is squeezed off-screen when the window is small.
        right_tabs = QTabWidget()

        ref_page = QWidget()
        ref_layout = QVBoxLayout(ref_page)

        ref_top = QHBoxLayout()
        self.cmd_filter = QLineEdit()
        self.cmd_filter.setPlaceholderText("Filter... e.g. vote, map, team")
        self.cmd_filter.setClearButtonEnabled(True)
        self.cmd_filter.textChanged.connect(self._filter_commands)
        ref_top.addWidget(self.cmd_filter)
        copy_btn = SatisfyingButton("Copy cheat sheet")
        copy_btn.clicked.connect(self._copy_cheat_sheet)
        ref_top.addWidget(copy_btn)
        ref_layout.addLayout(ref_top)

        self.cmd_table = QTableWidget(0, 2)
        self.cmd_table.setHorizontalHeaderLabels(["Command", "What it does"])
        self.cmd_table.verticalHeader().setVisible(False)
        self.cmd_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cmd_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.cmd_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cmd_table.setWordWrap(True)
        self.cmd_table.setShowGrid(False)
        header = self.cmd_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        # Row heights depend on the wrapped description, so on the final
        # column width. Measuring during a resize (or while the tab is still
        # hidden at startup) used a stale width and left rows far too tall.
        self._cmd_rows_timer = QTimer(self)
        self._cmd_rows_timer.setSingleShot(True)
        self._cmd_rows_timer.setInterval(0)
        self._cmd_rows_timer.timeout.connect(self.cmd_table.resizeRowsToContents)
        header.sectionResized.connect(lambda *_: self._cmd_rows_timer.start())
        self.cmd_table.installEventFilter(self)
        self.cmd_table.setStyleSheet("""
            QTableWidget {
                background-color: #0a0a00;
                color: #c8b040;
                border: 1px solid #3a3a00;
                font-size: 10pt;
            }
        """)
        self._fill_command_table()
        ref_layout.addWidget(self.cmd_table)

        ref_hint = QLabel("Map names can be partial: !map treasure")
        ref_hint.setStyleSheet("font-size: 9pt; color: #a89830;")
        ref_layout.addWidget(ref_hint)
        right_tabs.addTab(ref_page, "Command reference")

        log_page = QWidget()
        log_layout = QVBoxLayout(log_page)
        from wolfrat.mod_activity import ModActivityLog
        self.mod_log = ModActivityLog()      # also kept in logs\wolfrat_mod_activity_<date>.log (11-mods 3.9)
        self.mod_log.setStyleSheet("""
            QListWidget {
                background-color: #0a0a00;
                color: #a89830;
                border: 1px solid #3a3a00;
                font-size: 10pt;
            }
        """)
        log_layout.addWidget(self.mod_log)

        clear_btn = QPushButton("Clear Log")
        clear_btn.clicked.connect(self._clear_mod_log)
        log_layout.addWidget(clear_btn)
        right_tabs.addTab(log_page, "Mod activity")

        layout.addWidget(right_tabs, 2)

    def eventFilter(self, watched, event):
        if watched is self.cmd_table and event.type() in (
            QEvent.Type.Resize, QEvent.Type.Show
        ):
            self._cmd_rows_timer.start()
        return super().eventFilter(watched, event)

    # (section, [(command, description, highlighted)])
    COMMAND_REFERENCE = (
        ("Match control (mods)", (
            ("!startvote", "Start the map vote NOW. Use it when a team is about "
             "to hit the kill or score limit before the timer would start the vote.", True),
            ("!startgame", "End the start-of-map wait: the game starts in 5 seconds "
             "(the server must run on this PC)", False),
            ("!next", "Skip to the next map", False),
            ("!map <name>", "Switch to a map", False),
            ("!setnext <name>", "Make a map the next one, without skipping this one "
             "(added to the rotation if it isn't in it)", False),
            ("!gametime <1-240>", "Set the game time in minutes", False),
            ("!time <hhmm>", "Set time of day: !time 9 is 09:00, !time 1830 or "
             "!time 18:30 is 18:30", False),
        )),
        ("Weather (mods - switch on in the Weather tab)", (
            ("!storm [minutes]", "Rain, dark cloud and fog. !storm 10 lasts ten minutes", False),
            ("!rain  !drizzle  !snow  !blizzard  !fog  !overcast", "Other skies, same optional minutes. No minutes = the Weather tab's 'Keep it for' time", False),
            ("!clear", "Back to the map's own weather", False),
            ("!quake [seconds]", "Earthquake, 1-40 seconds", False),
            ("!lightning", "A flash of lightning and thunder (needs the lightning add-on)", False),
            ("!weather on [rare|normal|frequent|always|custom]", "Let the weather change on its own - and how often. !weather on custom 5 20 = a front every 5-20 min", False),
            ("!weather off", "Stop the changing weather; the sky goes back to the map's own. !weather status says which it is", False),
            ("!sky <name> [minutes]", "A sky colour or scene (Weather tab > Sky): !sky toxic 10 for ten minutes, "
             "!sky off = the map's own sky, !sky demo = every sky 8 s each, !sky list = the names", False),
        )),
        ("Teams (mods)", (
            ("!swap <player>", "Move a player to the other team (swaps, then kills)", False),
            ("!mixteams", "Randomly shuffle everyone", False),
            ("!balanceteams", "Move players off the bigger team", False),
            ("!autobalance on | off", "The automatic team balance; stays as set until switched back", False),
            ("!mmrbalance on | off", "Balancing by player rating (MMR); stays as set until switched back", False),
        )),
        ("Players (mods)", (
            ("!warn <player> [reason]", "Warn a player in chat", False),
            ("!kill <player>", "Kill a player", False),
            ("!kick <player> [reason]", "Kick a player", False),
            ("!ban <player> [reason]", "Ban a player (name + IP, WolfRAT's list)", False),
            ("!unban <name or IP>", "Take a name or address off the ban list", False),
        )),
        ("Rotation (mods)", (
            ("!add <name>", "Add a map to the rotation", False),
            ("!remove <name>", "Remove a map from the rotation", False),
            ("!reload", "Read the map files again: maps copied into the server folder "
             "can be added without restarting the server (the Rescan Maps button). "
             "WolfRAT must run on the server's PC. Off for every rank until ticked", False),
        )),
        ("Making moderators (mods - tick '!mod / !unmod' for a rank on the Ranks page)", (
            ("!mod <player> [rank]", "Give a player on the server a rank: !mod Badger Moderator. "
             "Part of the name is enough; no rank typed = Moderator (your lowest rank if "
             "there is none called that). Nobody can give a rank that has commands they "
             "don't have themselves", False),
            ("!unmod <player>", "Take a moderator's rank away", False),
        )),
        ("Everyone", (
            ("!1  !2  !3  !4  !5", "Vote in the end-of-map vote (as many numbers as the vote offers maps)", False),
            ("!vote <name>", "Start a vote for a map", False),
            ("!skip", "Vote to skip the current map", False),
            ("!yes", "Vote yes on the current vote", False),
            ("!switch", "Switch your own team", False),
            ("!stats [player]", "K/D ratio and kills/deaths, headshots, knife kills, best streak, medic revives "
             "and heals, zone takeovers and time played (!kd gives the same)", False),
            ("!rank [player]", "Place on the server, rank and XP", False),
            ("!list", "Show the map rotation", False),
            ("!ping", "Show your own ping", False),
            ("!mycomp", "Your lag compensation: P ping, R rewind (ms), hits since you "
             "joined, and what it added (or took) once that is more than luck: under 50 hits "
             "it says too few shots yet, a small difference about even. Once per 30 s each", False),
            ("!mycmd", "The commands you may use (your rank's, or the player ones), sent to you "
             "only - nobody else sees it. Needs the server on this PC", False),
            ("!mmr", "Your own rating (MMR) and what it is made of, or how many duels you still "
             "need for one, sent to you only - nobody else sees it. Needs the match records "
             "(the server on this PC)", False),
        )),
    )

    def _fill_command_table(self):
        table = self.cmd_table
        table.setRowCount(0)
        self._cmd_section_rows = []
        for section, commands in self.COMMAND_REFERENCE:
            row = table.rowCount()
            table.insertRow(row)
            heading = QTableWidgetItem(section)
            heading.setBackground(QColor("#1a1a05"))
            heading.setForeground(QColor("#e8c840"))
            font = heading.font()
            font.setBold(True)
            heading.setFont(font)
            table.setItem(row, 0, heading)
            table.setSpan(row, 0, 1, 2)
            self._cmd_section_rows.append(row)
            for command, description, highlighted in commands:
                row = table.rowCount()
                table.insertRow(row)
                command_item = QTableWidgetItem(command)
                mono = command_item.font()
                mono.setFamily("Consolas")
                command_item.setFont(mono)
                command_item.setForeground(QColor("#ffe060"))
                # every command on one reference row shares one permission
                ranks = self.roster.ranks_allowing(command.split()[0])
                if ranks:
                    description += "\nRanks: " + ", ".join(ranks)
                description_item = QTableWidgetItem(description)
                if highlighted:
                    for item in (command_item, description_item):
                        item.setBackground(QColor("#2a2405"))
                table.setItem(row, 0, command_item)
                table.setItem(row, 1, description_item)
        table.resizeRowsToContents()

    def _filter_commands(self, text):
        needle = text.strip().casefold()
        table = self.cmd_table
        for row in range(table.rowCount()):
            if row in self._cmd_section_rows:
                # Section headings only make sense for the full list.
                table.setRowHidden(row, bool(needle))
                continue
            haystack = " ".join(
                table.item(row, column).text() for column in range(2)
            ).casefold()
            table.setRowHidden(row, needle not in haystack)

    def _copy_cheat_sheet(self):
        """Plain text for pasting into Discord."""
        lines = ["WolfRAT chat commands", ""]
        for section, commands in self.COMMAND_REFERENCE:
            lines.append(section)
            width = max(len(command) for command, _, _ in commands)
            for command, description, _ in commands:
                lines.append(f"  {command.ljust(width)}  {description}")
            lines.append("")
        QApplication.clipboard().setText("```\n" + "\n".join(lines).rstrip() + "\n```")
        self.mod_log.addItem(
            f"[{time.strftime('%H:%M:%S')}] Command cheat sheet copied to clipboard"
        )

    def _roster_changed(self):
        self._save_config()
        self._fill_command_table()
        self._filter_commands(self.cmd_filter.text())
        grant_panel = getattr(self, 'grant_panel', None)
        if grant_panel is not None:
            grant_panel.refresh_status()      # which ranks may type !mod

    def _entrance_log(self, text):
        wire_log(f"[MODS] {text}")
        if hasattr(self, "mod_log"):
            self.mod_log.addItem(f"[{time.strftime('%H:%M:%S')}] {text}")

    def _entrance_flash(self) -> bool:
        weather_tab = getattr(self.server, '_weather_tab', None)
        if weather_tab is None:
            return False
        return weather_tab._flash("A moderator's entrance")

    def _grant_flash(self) -> bool:
        weather_tab = getattr(self.server, '_weather_tab', None)
        if weather_tab is None:
            return False
        return weather_tab._flash("A new moderator")

    def _grant_command(self, cmd, words, sender, refuse):
        """!mod <player> [rank] and !unmod <player> (the rules: mod_grant.py).

        ``sender``: the lowercase name of the moderator typing, or WEB_ADMIN
        for the phone page (the owner: no rank limits).  ``refuse(line,
        context, phone=None)`` says why nothing was done.
        """
        now = time.strftime('%H:%M:%S')
        who = 'Web Admin' if sender == WEB_ADMIN else self.mods.get(sender, sender)
        giver = None if sender == WEB_ADMIN else sender

        def note(text):
            wire_log(f"[MODS] {text}")
            self.mod_log.addItem(f"[{now}] {text}")

        if cmd == '!unmod':
            typed = ' '.join(words)
            if not typed:
                refuse("Usage: !unmod <player>", "Send !unmod usage")
                return
            match = mod_grant.match_name(typed, self.mods.values())
            if match.name is None:
                if match.choices:
                    refuse(mod_grant.choices_line(match.choices), "Send !unmod choices")
                else:
                    refuse(one_chat_line(f"{typed} is not a moderator.",
                                         "That player is not a moderator."),
                           "Send !unmod not found")
                return
            problem = mod_grant.take_problem(self.roster, giver, match.name)
            if problem:
                note(f"{who} tried to unmod {match.name} - {problem}")
                refuse(one_chat_line(problem, "That moderator is above your rank."),
                       "Refuse !unmod")
                return
            held = self.roster.rank_of(match.name).name
            self.roster.remove_member(match.name)
            self._grant_saved()
            note(f"{who} took {held} away from {match.name} (!unmod)")
            self._send_mod_chat(mod_grant.gone_line(match.name, held), "Announce !unmod")
            return

        request = mod_grant.read_request(words, self.roster.rank_names())
        if request is None:
            refuse("Usage: !mod <player> [rank]", "Send !mod usage")
            return
        online = [p.get('name', '') for p in self.server.players]
        match = mod_grant.match_name(request.player, online)
        if match.name is None and not match.choices and request.rank is not None:
            # The last word was part of the name after all ("!mod Big Mod").
            whole = mod_grant.match_name(' '.join(words), online)
            if whole.name is not None:
                match, request = whole, mod_grant.Request(' '.join(words), None)
        if match.name is None:
            if match.choices:
                refuse(mod_grant.choices_line(match.choices), "Send !mod choices")
            else:
                note(f"{who} tried !mod but nobody on the server fits '{request.player}'")
                refuse(one_chat_line(f"Player not found: {request.player}", "Player not found."),
                       "Send !mod not found",
                       phone=f"Player not found: {request.player} (they must be on the server)")
            return
        rank_name = request.rank or self.roster.default_rank().name
        problem = mod_grant.give_problem(self.roster, giver, match.name, rank_name)
        if problem:
            note(f"{who} tried to give {match.name} {rank_name} - {problem}")
            refuse(one_chat_line(problem, "You can't give that rank."), "Refuse !mod")
            return
        name = chat_markup.safe_name(match.name)
        held = self.roster.rank_of(match.name)
        if held is not None and held.name == rank_name:
            refuse(one_chat_line(f"{name} is already {rank_name}.", "Already that rank."),
                   "Send !mod already")
            return
        if held is None:
            self.roster.add_member(match.name, rank_name)
        else:
            self.roster.set_member_rank(match.name, rank_name)
        self._grant_saved()
        note(f"{who} gave {match.name} the rank {rank_name} (!mod)"
             + (f", was {held.name}" if held is not None else ""))
        if not self.grant_panel.perform(match.name, rank_name):
            self._send_mod_chat(mod_grant.now_line(match.name, rank_name), "Announce !mod")

    def _grant_saved(self):
        """The roster changed from the chat: save it and show it on the People page."""
        self._roster_changed()
        try:
            self.ranks_panel.refresh()
        except Exception as exc:                      # the list on screen is never worth a crash
            wire_log(f"[MODS] ranks page not refreshed: {exc}")

    def update_players(self, players):
        """Update the quick-add player dropdown."""
        self.entrance_panel.on_players(players, self.mods.values())
        self.ranks_panel.set_online_players(
            p.get('name', '').strip() for p in players
        )


    def update_chat(self, messages):
        """Mod and player commands in the NEW chat lines.

        The server manager hands each line over once, with its checked
        speaker (``speaker``: a player on the server, matched by name; None for
        anything else) - review 2026-12-15 patterns 7 and 11."""
        processed = 0
        for msg in messages or ():
            if not isinstance(msg, dict):
                continue
            text = msg.get('text', '')
            if msg.get('own'):
                # One of WolfRAT's own lines, handed back by the server with no
                # name in front.  Never a command, whatever it says.
                if '!' in text:
                    wire_log(f"[MODS] Own line, not read as a command: {text[:120]}")
                continue
            if manual_mode.quiet():
                if self._hand_yes(msg):
                    processed += 1
                    continue
                # Marked as seen, so a later switch to Full does not run
                # commands typed while this WolfRAT was in Manual mode.
                if '!' in text:
                    manual_mode.skip("Chat commands")
                continue
            if text.strip():
                wire_log(f"[MODS] New chat: {text[:200]}")
            if msg.get('continued'):
                # The wrapped tail of a long line: never a command, whatever
                # it looks like ("  Dale: !next" is Griefer's words, 11-mods 3.2).
                continue
            speaker, said = chat_speaker.speaker_and_said(
                msg, getattr(self.server, 'players', None) or ()
            )
            self._check_mod_command(text, speaker=speaker, said=said)
            processed += 1

        if processed:
            wire_log(f"[MODS] Processed {processed} messages")

    def _hand_yes(self, msg):
        """Manual mode: a player's !yes for a vote started on the phone is
        still counted (Dale 2026-12-16: phone !vote / !skip must work when
        votes are on).  Every other chat command stays skipped.  True = this
        line was a !yes and was counted here."""
        if not self._hand_vote_running() or msg.get('continued'):
            return False
        speaker, said = chat_speaker.speaker_and_said(
            msg, getattr(self.server, 'players', None) or ()
        )
        if not speaker or str(said or '').strip().lower().split()[:1] != ['!yes']:
            return False
        wire_log(f"[MODS] Manual mode: !yes counted for the phone's vote: {str(msg.get('text', ''))[:120]}")
        with manual_mode.by_hand():
            self._check_mod_command(msg.get('text', ''), speaker=speaker, said=said)
        return True

    def _check_mod_command(self, text, *, typed_on_phone=False, refusals=None,
                           speaker=_FIND_SPEAKER, said=None):
        """Run a chat command, if ``text`` is one its sender may use.

        A chat line counts only as "Name: !command" where Name is a player on
        the server (``speaker``, from the server manager; matched against the
        player list, longest name first - never 'whatever is before the
        colon').  A line whose front is nobody on the server came from the
        console (WolfRAT's own lines, another admin tool's) or is a trick
        ("a: !1", a colon in a name) and is never a command.  The phone's
        typed commands come in through run_web_command (``typed_on_phone``),
        not from chat.  Called with a bare line (no ``speaker``), the speaker
        is found against ``self.server.players`` by the same rule.

        ``refusals``: the phone's list.  With it, the reason a command did
        not run is put there instead of being said in game chat.
        """
        if '!' not in text:
            return

        if typed_on_phone:
            sender = WEB_ADMIN
            shown_sender = WEB_ADMIN
            message = text.strip()
        else:
            # Ignore server error messages (e.g. "Unknown command: !killme")
            # These contain '!' and ':' and would cause infinite command loops
            if text.strip().startswith('Unknown command:'):
                return
            if speaker is _FIND_SPEAKER:
                speaker, said = chat_speaker.resolve(
                    text, getattr(self.server, 'players', None) or ()
                )
            if not speaker:
                if ':' in text and '!' in text.split(':', 1)[1]:
                    wire_log(f"[MODS] Not a player on the server, not a command: {text[:120]}")
                return  # a console line, or a name nobody here has: never a command
            sender = str(speaker).strip().lower()
            shown_sender = str(speaker).strip()   # as the player wrote it (08 3.18)
            message = (said if said is not None else text).strip()
            if sender == WEB_ADMIN:
                # That name is reserved for the phone page.
                wire_log("[MODS] chat from a player named web_admin - ignored")
                return

        if not message.startswith('!'):
            return

        # Parse command.  ``args``: the first word after the command, then the
        # rest as one piece (a reason, a map name).  ``words``: every word on
        # its own, for commands that take several ("!weather on custom 5 20").
        parts = message.split(None, 2)
        cmd = parts[0].lower()
        args = parts[1:] if len(parts) > 1 else []
        words = message.split()[1:]

        wire_log(f"[MODS] Command: cmd={cmd} sender={sender} args={args} mods={list(self.mods.keys())}")

        def refuse(line, context, phone=None):
            """Why the command did not run.  Typed in the game: a chat line.
            Typed on the phone: back to the phone (``phone`` when it can say
            more than the chat line), nothing in game chat."""
            if refusals is None:
                self._send_mod_chat(line, context)
            else:
                refusals.append(phone or line)

        def tell_phone(line):
            """A reason for the phone where the game says nothing."""
            if refusals is not None:
                refusals.append(line)

        def vote_too_late():
            """True (after telling the player) when a map / skip vote can't
            start because the map ends too soon or the round is over."""
            try:
                minutes = self.minutes_left()
            except Exception:
                minutes = None
            try:
                over = self.round_over_now()
            except Exception:
                over = None
            if not vote_end_guard.too_late(minutes, over):
                return False
            wire_log(f"[VOTE] {cmd} from {sender} refused: map ending "
                     f"({minutes} min left, round over {over})")
            refuse(vote_end_guard.CHAT_LINE, "Refuse vote at map end",
                   phone=vote_end_guard.PHONE_LINE)
            return True

        def no_player():
            """For the phone: nobody on the server has the name typed."""
            tell_phone(f"Player not found: {args[0]}" if args
                       else f"Add a player name: {cmd} <player>")

        # The team-switch word is handled by the Chat Bot tab for ALL players.
        # 08 3.9: the word the owner set NOW (it was always '!switch' here, so
        # a changed word was swapped AND answered 'Unknown command').
        try:
            switch_word = self.switch_word()
        except Exception:
            switch_word = '!switch'
        if switch_word and cmd == switch_word:
            return
        if cmd == '!switch' and switch_word is None:
            return   # team switching is off: nothing to say

        # !stats / !rank - lifetime stats, XP and rank (career.py).  !kd gives the
        # !stats answer too; with nothing to read (WolfRAT not on the server's PC)
        # !stats and !kd fall back to the old kills/deaths line below.
        if cmd in ('!stats', '!rank', '!kd'):
            # One answer per player every 10 s, as !mmr (04-players #11: ten !stats in a
            # row filled public chat with 20 lines).  The phone is the owner: no wait.
            if sender != WEB_ADMIN:
                now_s = time.time()
                if now_s - self._stats_last.get(sender, 0) < mmr_reply.COOLDOWN:
                    wire_log(f"[MODS] {cmd}: {sender} on cooldown")
                    return
                self._stats_last[sender] = now_s
            career_panel = getattr(self, 'career_panel', None)
            target_name = ' '.join(args) if args else sender
            lines = None
            switched_off = getattr(career_panel, 'switched_off', None)
            if cmd == '!stats' and switched_off is not None and switched_off('!stats'):
                # 04-players #10: the owner unticked '!stats command'; never answer it
                # from the old kills / deaths store instead.
                wire_log("[MODS] !stats: switched off on the Players tab")
                tell_phone("!stats is switched off (Players tab > Stats).")
                return
            if career_panel is not None:
                lines = career_panel.reply('!rank' if cmd == '!rank' else '!stats', target_name, chat_limit())
            if lines is not None:
                if len(lines) == 1 and lines[0].startswith("No stats yet for "):
                    refuse(lines[0], f"Send {cmd} response")    # nobody by that name
                else:
                    for line in lines:
                        self._send_mod_chat(line, f"Send {cmd} response")
                wire_log(f"[MODS] {cmd}: sent {lines}")
                return
            if cmd == '!rank':
                wire_log("[MODS] !rank: switched off or nothing to read")
                tell_phone("No rank to show: !rank is off or there are no stats yet.")
                return
            cmd = '!kd'

        # !kd - any player can check their own stats (or another player's)
        if cmd == '!kd':
            wire_log(f"[MODS] !kd triggered: sender={sender} args={args}")
            if not hasattr(self, 'messages_tab') or not self.messages_tab:
                wire_log("[MODS] !kd: no messages_tab")
                tell_phone("WolfRAT has no stats to show.")
                return
            if not self.messages_tab._kd_enabled:
                wire_log("[MODS] !kd: kd_enabled=False")
                tell_phone("Stats are switched off in WolfRAT.")
                return
            stats_store = self.messages_tab.stats_store
            if not stats_store:
                wire_log("[MODS] !kd: no stats_store")
                tell_phone("WolfRAT has no stats to show.")
                return
            # If args provided, look up that player; otherwise look up sender
            if args:
                target_name = ' '.join(args)
            else:
                target_name = sender
            wire_log(f"[MODS] !kd: looking up '{target_name}'")
            stats = stats_store.get_player(target_name)
            if stats:
                kd_str = f"{stats['name']}: Kills: {stats['kills']} | Deaths: {stats['deaths']} | KD: {stats['kd']}"
                self._send_mod_chat(kd_str, "Send KD response")
                wire_log(f"[MODS] !kd: sent '{kd_str}'")
            else:
                refuse(
                    one_chat_line(
                        f"No stats found for {target_name}",
                        "No stats found for that name.",
                    ),
                    "Send missing stats response",
                )
                wire_log(f"[MODS] !kd: no stats for '{target_name}'")
            return

        # Find player by name (for commands that target a player)
        def find_player(name):
            if not name:
                return None
            name_lower = name.lower()
            for p in self.server.players:
                if p.get('name', '').lower() == name_lower:
                    return p
            # Fuzzy: partial match
            for p in self.server.players:
                if name_lower in p.get('name', '').lower():
                    return p
            return None

        map_choices = []

        def find_map(name):
            """Find a map by what the mod typed (map_match.py): the store, plus
            the live rotation in case the store is behind."""
            result = self.missions_store.match(name, extra_rotation=self.server.missions or ())
            map_choices[:] = result.choices
            if result.entry is None:
                if result.choices:
                    wire_log(f"[MODS] map '{name}' fits {len(result.choices)} maps: "
                             + ", ".join(e.file for e in result.choices[:8]))
                return None, None, None
            return result.entry.name, result.entry.file, result.entry.source

        def map_not_found(map_name):
            """'Map not found', or the maps it could be (nothing is loaded on a guess)."""
            if map_choices:
                for line in map_match.choices_lines(map_name, map_choices):
                    refuse(line, "Send map choices")
            else:
                # One line, or a fixed one: the name is the player's own text.
                refuse(
                    one_chat_line(f"Map not found: {map_name}", "Map not found."),
                    "Send missing map response",
                )

        now = time.strftime('%H:%M:%S')

        # !ping - any player can check their ping
        if cmd == '!ping':
            wire_log(f"[MODS] !ping triggered: sender={sender}")
            now_s = time.time()
            if refusals is None and now_s - self._ping_last.get(sender, 0) < PLAYER_REPLY_COOLDOWN:
                wire_log(f"[MODS] !ping: {sender} on cooldown")   # 08 3.4
                return
            self._ping_last[sender] = now_s
            player = find_player(sender)
            if player and player.get('ping') and player['ping'] != '-':
                ping_str = f"{player['name']}: {player['ping']}ms"
                self._send_mod_chat(ping_str, "Send ping response")
                wire_log(f"[MODS] !ping: sent '{ping_str}'")
            else:
                self._send_mod_chat(
                    one_chat_line(f"{shown_sender}: ping unavailable", "Ping unavailable."),
                    "Send ping response"
                )
                wire_log(f"[MODS] !ping: ping unavailable for '{sender}'")
            return

        # !mycomp - any player: their ping, rewind and what lag compensation
        # has done to their hits (Dale, 2026-11-10).  Public chat (JO has no
        # private reply), so the line starts with their name.  Once per
        # MYCOMP_COOLDOWN seconds per player so nobody can flood chat with it.
        if cmd == '!mycomp':
            if sender == 'web_admin':
                return
            now_s = time.time()
            last = self._mycomp_last.get(sender, 0)
            if now_s - last < MYCOMP_COOLDOWN:
                wire_log(f"[MODS] !mycomp: {sender} on cooldown")
                return
            self._mycomp_last[sender] = now_s
            panel = self.lag_comp_panel
            if panel is None:
                line = lag_comp.MYCOMP_OFF
            else:
                line = panel.mycomp_line(sender, chat_limit())
            self._send_mod_chat(line, "Send mycomp response")
            wire_log(f"[MODS] !mycomp: sent '{line}'")
            return

        # !mycmd - anyone: the chat commands they may use, to them only (Dale,
        # 2026-11-19).  Through the rank-sound helper (mycmd.py, rank_tone.py),
        # never public chat, so nobody sees who holds which rank.  Without the
        # helper in the server: the same list from the server script's fixed
        # lines (63 characters a line, from the next map), else a short
        # 'can't send that privately' (2026-12-16); never public.
        if cmd == '!mycmd':
            if sender == 'web_admin':
                return
            now_s = time.time()
            if now_s - self._mycmd_last.get(sender, 0) < mycmd.COOLDOWN:
                wire_log(f"[MODS] !mycmd: {sender} on cooldown")
                return
            self._mycmd_last[sender] = now_s
            rank = self.roster.rank_of(sender)
            source = self.player_commands
            players = source() if source is not None else list(mycmd.PLAYER_COMMANDS)
            to_player = self.private_line
            sent = 0
            # Helper lines skip the admin path's 59 cut and colour strip, so the
            # limit is the player's chat line (mycmd.LINE_LIMIT), not chat_limit().
            for line in mycmd.reply_lines(rank, players):
                if to_player is None or not to_player(sender, line):
                    break
                sent += 1
            if sent:
                wire_log(f"[MODS] !mycmd: {sent} private line(s) to {sender}"
                         f" ({rank.name if rank else 'no rank'})")
            else:
                self._private_fallback_answer(
                    "!mycmd", sender,
                    mycmd.reply_lines(rank, players, whisper.LINE_LIMIT))
            return

        # !mmr - a player's own rating, to that player only (mmr_reply.py).  Never
        # public, never about somebody else (Dale 2026-12-12: "send it privately").
        if cmd == '!mmr':
            if sender == 'web_admin':
                return
            now_s = time.time()
            if now_s - self._mmr_last.get(sender, 0) < mmr_reply.COOLDOWN:
                wire_log(f"[MODS] !mmr: {sender} on cooldown")
                return
            self._mmr_last[sender] = now_s
            records = self.match_records_panel
            lines = records.mmr_reply(sender) if records is not None else None
            to_player = self.private_line
            if lines is None:
                wire_log(f"[MODS] !mmr: no ratings on this PC - nothing said to {sender}")
                return
            sent = 0
            for line in lines:
                if to_player is None or not to_player(sender, line):
                    break
                sent += 1
            if sent:
                wire_log(f"[MODS] !mmr: {sent} private line(s) to {sender}")
            else:
                # The rating is a number the server script cannot hold (its
                # lines are fixed when the map loads): the short note only.
                self._private_fallback_answer("!mmr", sender, None)
            return

        # !list - available to ALL players, shows current map rotation
        if cmd == '!list':
            # 08 3.4: one !list used to post the whole rotation in public (16
            # lines on our server), with no cooldown.  Now: to the player only
            # through the chat helper where it is loaded (a few lines), else
            # ONE short public line; once a minute per player, and one public
            # answer per 20 seconds on the server.
            now_s = time.time()
            if refusals is None and now_s - self._list_last.get(sender, 0) < LIST_COOLDOWN:
                wire_log(f"[MODS] !list: {sender} on cooldown")
                return
            rotation = self.missions_store._data.get('rotation', [])
            if not rotation:
                self._list_last[sender] = now_s
                refuse("No maps in rotation", "Send empty rotation response")
                return
            names = [r['name'] for r in rotation]
            to_player = self.private_line
            if refusals is None and to_player is not None and sender != WEB_ADMIN:
                sent = 0
                for line in mycmd.list_lines(names):
                    if not to_player(shown_sender, line):
                        break
                    sent += 1
                if sent:
                    self._list_last[sender] = now_s
                    wire_log(f"[MODS] !list: {sent} private line(s) to {sender}")
                    return
            if refusals is None and now_s - self._list_said_at < LIST_PUBLIC_GAP:
                wire_log("[MODS] !list: a public answer went out moments ago")
                return
            self._list_last[sender] = now_s
            self._list_said_at = now_s
            entries = sorted(getattr(self.server, 'mission_entries', None) or (),
                             key=lambda m: m.queue_index)
            upcoming = next((m for m in entries if m.is_next), None)
            if upcoming is None:
                for index, m in enumerate(entries):
                    if m.is_current and entries:
                        upcoming = entries[(index + 1) % len(entries)]
                        break
            count = f"{len(names)} map{'s' if len(names) != 1 else ''} in the rotation"
            if upcoming is not None:
                titles = {str(e.get('file', '')).casefold(): e.get('name')
                          for e in self.missions_store._data.get('available', [])}
                next_name = (titles.get(upcoming.filename.casefold())
                             or MissionsStore._strip_ext(upcoming.filename))
                line = self._fit_line(f"{count}. Next: ", next_name, "")
            else:
                line = f"{count}."
            self._send_mod_chat(line, "Send rotation list")
            return

        # !vote <map> - any player can start a map vote
        def another_vote_running():
            """True (after telling the player) while any vote runs: one vote
            at a time, players' or end-of-match (08 3.10, 13 #16)."""
            if self._vote_active or self._skip_active:
                refuse("A vote is running - type !yes", "Send vote status")
                return True
            map_tab = getattr(self.server, '_map_voting_tab', None)
            if map_tab is not None and getattr(map_tab, '_vote_active', False):
                count = max(2, len(getattr(map_tab, '_map_choices', ()) or ()))
                refuse(f"A map vote is running - type !1 to !{count}",
                       "Send vote status")
                return True
            return False

        def paused(kind, what):
            """True (after telling the player) during the 15-minute pause."""
            left = self._vote_pause.left(self._pause_server(), kind)
            if left <= 0:
                return False
            refuse(f"{what} paused - {vote_pause.wait_text(left)} left",
                   f"Send {kind} pause")
            return True

        if cmd == '!vote':
            if not self._vote_enabled:
                tell_phone("Map voting is switched off in WolfRAT.")
                return
            if another_vote_running() or paused("vote", "Map votes"):
                return
            map_name = ' '.join(args) if args else ''
            if not map_name:
                refuse(
                    "Usage: !vote <map name>", "Send vote usage"
                )
                return
            if vote_too_late():
                return
            # Need 2+ players
            player_count = len(self.server.players)
            if player_count < 2:
                refuse(
                    "Need at least 2 players to vote",
                    "Send vote player requirement",
                )
                return
            # Only maps in the rotation (Dale 2026-12-15; 08 3.3: it reached
            # every map the server can load and added the winner for good).
            entries = self.missions_store.entries(
                extra_rotation=self.server.missions or ())
            found = map_match.find(
                map_name, [e for e in entries if e.source == 'rotation'],
                prefer_tac=self.missions_store.prefer_tac)
            map_choices[:] = found.choices
            if found.entry is None:
                if not found.choices and find_map(map_name)[1]:
                    # Round 2 N4: '!list' no longer lists maps in public, so
                    # the refusal names a few rotation maps itself.
                    refuse(self._rotation_examples(),
                           "Refuse map vote outside the rotation")
                else:
                    map_not_found(map_name)
                return
            name, filename = found.entry.name, found.entry.file
            if map_names.too_long(filename):
                refuse(map_names.CHAT_REFUSAL, "Refuse map vote: name too long")
                return
            if map_names.looks_coop_or_training(filename, name):
                refuse("No votes for co-op or training maps.",
                       "Refuse map vote: co-op or training map")
                return
            try:
                mission_entry = MissionsTab._resolve_unique_mission_entry(
                    self.server.mission_entries, filename
                )
            except ValueError:
                refuse(
                    self._fit_line("Map is queued more than once: ", name, ""),
                    "Reject ambiguous map vote",
                )
                return
            if mission_entry is None:
                refuse(
                    self._fit_line("Map queue changed: ", name, ""),
                    "Reject stale map vote",
                )
                return
            # Start the vote
            self._vote_active = True
            self._vote_by_hand = manual_mode.acting_by_hand()   # typed on the phone
            self._vote_map_name = name
            self._vote_map_file = filename
            self._vote_map_entry = mission_entry
            self._vote_source = "rotation"
            self._vote_voters = set()
            self._vote_total = player_count
            self._vote_voters.add(sender)  # starter auto-votes
            self._send_mod_chat(
                self._fit_line("Map vote: ", name, ". Type !yes. 60 seconds."),
                "Announce map vote",
            )
            self._vote_timer.start(60000)
            self._vote_id = getattr(self, '_vote_id', 0) + 1
            self._schedule_vote_milestones(self._vote_id)
            self.mod_log.addItem(f"[{now}] {sender} started vote for {name} ({player_count} players)")
            return

        # !skip - any player can start a skip vote for the current map
        if cmd == '!skip':
            if not self._skip_enabled:
                tell_phone("Skip voting is switched off in WolfRAT.")
                return
            if another_vote_running():
                return
            if vote_too_late():
                return
            # The 15-minute pause after a skip (passed or failed), per server,
            # kept across a restart (vote_pause.py).
            if paused("skip", "Skip votes"):
                return
            if self._next_map_too_long():
                # Round 2 N1: a skip would load a row that crashes the server.
                refuse(map_names.NEXT_REFUSAL, "Refuse !skip: next map name too long")
                return
            player_count = len(self.server.players)
            if player_count < 1:
                refuse(
                    "Need at least 1 player to vote",
                    "Send skip player requirement",
                )
                return
            self._skip_active = True
            self._skip_by_hand = manual_mode.acting_by_hand()   # typed on the phone
            self._skip_voters = set()
            self._skip_total = player_count
            self._skip_voters.add(sender)  # starter auto-votes
            # Check if auto-vote already meets threshold (solo player)
            threshold = votes_needed(self._skip_total, self._skip_threshold)
            if len(self._skip_voters) >= threshold:
                wire_log(f"[SKIP] Passed immediately ({len(self._skip_voters)}/{self._skip_total})")
                self._start_skip_transition(
                    "Skip vote passed! Skipping map...",
                    f"[{now}] Skip vote passed "
                    f"({len(self._skip_voters)}/{self._skip_total})",
                )
                return
            self._send_mod_chat(
                "Skip current map? Type !yes. 60 seconds.",
                "Announce skip vote",
            )
            self._skip_timer.start(60000)
            self._skip_id = getattr(self, '_skip_id', 0) + 1
            self._schedule_skip_milestones(self._skip_id)
            self.mod_log.addItem(f"[{now}] {sender} started skip vote ({player_count} players)")
            return

        # !yes handles BOTH map vote and skip vote - check skip first
        if cmd == '!yes':
            # Skip vote takes priority if active
            if self._skip_active and self._skip_enabled:
                if sender in self._skip_voters:
                    # Already voted on skip, check map vote
                    pass
                else:
                    sender_is_player = any(
                        p.get('name', '').lower() == sender for p in self.server.players
                    )
                    if sender_is_player:
                        self._skip_voters.add(sender)
                        votes = len(self._on_server(self._skip_voters))
                        threshold = votes_needed(self._skip_total, self._skip_threshold)
                        wire_log(f"[SKIP] {sender} voted yes. {votes}/{self._skip_total} (need {threshold}, {self._skip_threshold}%)")
                        if votes >= threshold:
                            self._start_skip_transition(
                                "Skip vote passed! Skipping map...",
                                f"[{now}] Skip vote passed "
                                f"({votes}/{self._skip_total})",
                            )
                            return

            # Map vote
            if not self._vote_enabled:
                return
            if not self._vote_active:
                return
            if sender in self._vote_voters:
                return  # already voted
            # Check sender is a connected player
            sender_is_player = any(
                p.get('name', '').lower() == sender for p in self.server.players
            )
            if not sender_is_player:
                return
            self._vote_voters.add(sender)
            votes = len(self._on_server(self._vote_voters))
            threshold = votes_needed(self._vote_total, self._vote_threshold)
            wire_log(f"[VOTE] {sender} voted yes. {votes}/{self._vote_total} (need {threshold}, {self._vote_threshold}%)")
            # Check if we hit threshold
            if votes >= threshold:
                self._start_vote_transition(
                    self._fit_line("Vote passed! Switching to ", self._vote_map_name, "..."),
                    f"[{now}] Vote passed: {self._vote_map_name} "
                    f"({votes}/{self._vote_total})",
                )
            return

        # If it's a ! command but not recognized, tell them
        valid_commands = self._mod_commands()
        if cmd not in valid_commands:
            # A fixed line: never repeat what the player typed (11-mods 3.11: the server
            # itself said "Unknown command: !visit-cheats.example.com" to everybody).
            self._reply_privately(
                sender, whisper.UNKNOWN, "Unknown command. Type !mycmd to see yours.",
                "Send unknown command response"
            )
            return

        # Map votes (!1 .. !5) are counted by the Map Voting tab's own chat
        # listener (MapVotingTab.on_chat).  They are only listed in valid_commands so a voter is not
        # whispered "Unknown command".  Do NOT forward them from here: this
        # path lower-cases the sender, and forwarding a second copy under a
        # different key is exactly what double-counted every vote up to v2.8.4.
        if cmd in ('!1', '!2', '!3', '!4', '!5'):
            return

        # All other commands require mod status...
        if sender != 'web_admin' and sender not in self.mods:
            wire_log(f"[MODS] sender '{sender}' not in mods {list(self.mods.keys())} - ignoring")
            return
        # A moderator is known by name only (11-mods 3.1).  While two players
        # on the server carry that name, nobody can tell which one typed, so
        # no mod command runs under it and the owner is told (review
        # 2026-12-15 pattern 11).
        if sender != 'web_admin':
            same_name = [
                p for p in (getattr(self.server, 'players', None) or ())
                if str(p.get('name', '')).strip().lower() == sender
            ]
            if len(same_name) > 1:
                display = self.mods.get(sender, sender)
                wire_log(f"[MODS] {len(same_name)} players called '{display}' - {cmd} refused")
                if hasattr(self, 'mod_log'):
                    self.mod_log.addItem(
                        f"[{now}] {len(same_name)} players called {display} are on the server: "
                        f"{cmd} refused (a moderator is known by name only)"
                    )
                refuse("Two players share that name: mod commands paused.",
                       "Send same-name refusal")
                return
        # ...and a rank that includes this command
        if sender != 'web_admin' and not self.roster.allows(sender, cmd):
            rank = self.roster.rank_of(sender).name
            wire_log(f"[MODS] {sender} ({rank}) may not use {cmd}")
            self.mod_log.addItem(
                f"[{now}] {sender} ({rank}) tried {cmd} - not allowed for that rank"
            )
            self._reply_privately(
                sender, whisper.DENIED, f"{cmd} is not allowed for {rank}.", "Send rank refusal"
            )
            return

        # Resolve to the mod's original-case name for display
        display_name = self.mods.get(sender, sender) if sender != 'web_admin' else 'Web Admin'

        def pick_target(verb):
            """(player, reason) for !warn / !kick / !ban / !swap / !kill, or None after
            saying why not (11-mods 3.4, 3.5):
            - the name is the longest run of first words that is a player's whole name
              ('!kick Big Mod spam' = Big Mod, reason spam), else what the first word
              means by mod_grant.match_name, the matcher !mod uses;
            - two players fit: 'Which one: ...', nothing done;
            - a part of a name needs 3 letters or more (one letter banned the mod himself);
            - nobody acts on a moderator whose rank holds commands they don't have
              (the rule !unmod already had); the phone is the owner: no limit."""
            if not words:
                self.mod_log.addItem(f"[{now}] {display_name} tried to {verb} but player not found")
                no_player()
                return None
            online = [p.get('name', '') for p in (self.server.players or ())]
            # Exact names first; a loose fit (spaces / punctuation / accents ignored) only
            # when nothing fits exactly, and 'Which one' whenever they disagree (verify
            # round 2: '!kick Bob spam' kicked BobSpam).  mod_grant.match_leading_words.
            match, used = mod_grant.match_leading_words(words, online)
            if match.choices:
                self.mod_log.addItem(f"[{now}] {display_name} tried to {verb} "
                                     f"'{' '.join(words[:max(used, 1)])}' - "
                                     f"fits {', '.join(match.choices[:6])}")
                refuse(mod_grant.choices_line(match.choices), f"Send {verb} choices")
                return None
            name = match.name
            if name is not None and mod_grant._folded(name) != mod_grant._folded(' '.join(words[:used])) \
                    and mod_grant._plain(name) != mod_grant._plain(' '.join(words[:used])) \
                    and len(mod_grant._plain(words[0])) < 3:
                refuse("Type at least 3 letters of the player's name.", f"Send {verb} usage")
                return None
            if name is None:
                self.mod_log.addItem(f"[{now}] {display_name} tried to {verb} but player not found")
                no_player()
                return None
            target = next((p for p in self.server.players if p.get('name', '') == name), None)
            if target is None:
                no_player()
                return None
            problem = mod_grant.take_problem(self.roster, None if sender == WEB_ADMIN else sender, name)
            if problem:
                self.mod_log.addItem(f"[{now}] {display_name} tried to {verb} {name} - {problem}")
                refuse(one_chat_line(problem, "That player is above your rank."), f"Refuse {verb}")
                return None
            # The reason as typed (its own spacing kept): what follows the name's words.
            rest = message.split(None, 1)[1] if len(message.split(None, 1)) > 1 else ''
            pieces = rest.split(None, used)
            return target, (pieces[used].strip() if len(pieces) > used else '')

        if cmd in ('!mod', '!unmod'):
            self._grant_command(cmd, words, sender, refuse)
            return

        if cmd == '!startvote':
            map_tab = getattr(self.server, '_map_voting_tab', None)
            if map_tab:
                why_not = (map_tab.why_no_vote() if hasattr(map_tab, 'why_no_vote')
                           else None)
                if map_tab._vote_active:
                    refuse(
                        "Vote is already running.", "Send vote status"
                    )
                elif why_not:
                    # 13 #20: announced only when the vote can really start.
                    refuse(why_not, "Refuse !startvote")
                    self.mod_log.addItem(f"[{now}] {sender} tried !startvote: {why_not}")
                else:
                    hand = manual_mode.acting_by_hand()     # typed on the phone

                    def start_forced(_line, map_tab=map_tab, now=now, sender=sender):
                        if hand:
                            with manual_mode.by_hand():
                                self._start_forced_map_vote(map_tab, now, sender)
                        else:
                            self._start_forced_map_vote(map_tab, now, sender)

                    say_public(
                        self,
                        f"Mod {display_name} forced an early end-of-match map vote.",
                        tone=chat_out.VOTE,
                        context="Announce forced map vote",
                        on_sent=start_forced,
                    )
            else:
                refuse(
                    "Map voting tab not found.", "Send vote error"
                )
            return

        if cmd == '!warn':
            picked = pick_target("warn")
            if picked is None:
                return
            target, reason = picked
            wire_log(f"[MODS] !warn: target={target.get('name')} words={words}")
            if target:
                target_entry = player_entry_from_legacy(target)
                reason = reason or "You have been warned"
                self._submit_mod_action(
                    lambda: self.server.warn_player(
                        target_entry, reason
                    ),
                    context=f"Warn {target['name']}",
                    log_message=(
                        f"[{now}] {display_name} warned {target['name']}: {reason}"
                    ),
                    failure_message=f"[{now}] {display_name}'s warning to {target['name']} failed",
                    event=("warn", target['name'], display_name),
                )
            else:
                self.mod_log.addItem(f"[{now}] {sender} tried to warn but player not found")
                no_player()

        elif cmd == '!kick':
            picked = pick_target("kick")
            if picked is None:
                return
            target, reason = picked
            if target:
                target_entry = player_entry_from_legacy(target)
                reason = reason or "Kicked by mod"
                self._submit_mod_action(
                    lambda: self.server.punt_player(
                        target_entry, reason
                    ),
                    context=f"Kick {target['name']}",
                    announcement=f"{target['name']} was kicked by a mod",
                    log_message=(
                        f"[{now}] {display_name} kicked {target['name']}: {reason}"
                    ),
                    failure_message=f"[{now}] {display_name}'s kick of {target['name']} failed",
                    event=("kick", target['name'], display_name),
                )
            else:
                self.mod_log.addItem(f"[{now}] {sender} tried to kick but player not found")
                no_player()

        elif cmd == '!ban':
            picked = pick_target("ban")
            if picked is None:
                return
            target, reason = picked
            if target:
                target_entry = player_entry_from_legacy(target)
                reason = reason or "Banned by mod"
                bans_tab = getattr(self.server, '_bans_tab', None)
                if bans_tab is not None:
                    # Name + IP onto WolfRAT's list; the punt below removes them now.
                    bans_tab.ban_now(target['name'], reason=reason, added_by=display_name, kind="both")
                    # 11-mods 3.9: the ban stands from here, whatever the kick does: log it now.
                    self.mod_log.addItem(
                        f"[{now}] {display_name} banned {target['name']} (on the ban list): {reason}")
                self._submit_mod_action(
                    lambda: game_ban.kick_after_ban(
                        self.server, target_entry, reason
                    ),
                    context=f"Ban {target['name']}",
                    announcement=f"{target['name']} was banned by a mod",
                    log_message=(
                        None if bans_tab is not None else
                        f"[{now}] {display_name} banned {target['name']}: {reason}"
                    ),
                    failure_message=f"[{now}] {display_name}'s kick of banned {target['name']} failed",
                    event=("ban", target['name'], display_name),
                )
            else:
                self.mod_log.addItem(f"[{now}] {sender} tried to ban but player not found")
                no_player()

        elif cmd == '!unban':
            bans_tab = getattr(self.server, '_bans_tab', None)
            value = " ".join(args).strip()
            if not value:
                refuse("Usage: !unban <name or IP>", "Send unban usage")
            elif bans_tab is None or not bans_tab.unban(value):
                # One line, or a fixed one: the name is the mod's own text.
                refuse(
                    one_chat_line(f"{value} is not on the ban list.", "That is not on the ban list."),
                    "Send unban reply",
                )
                self.mod_log.addItem(f"[{now}] {sender} tried to unban {value} - not on the list")
            else:
                self._send_mod_chat(
                    one_chat_line(f"{value} unbanned.", "Unbanned."), "Send unban reply"
                )
                self.mod_log.addItem(f"[{now}] {sender} unbanned {value}")

        elif cmd == '!swap':
            picked = pick_target("swap")
            if picked is None:
                return
            target = picked[0]
            if target and coop_swaps_blocked(self.server):
                refuse(coop_guard.REFUSAL, "Send co-op swap refusal")
                self.mod_log.addItem(f"[{now}] {sender} tried to swap {target['name']} - refused, co-op map")
            elif target:
                target_entry = player_entry_from_legacy(target)
                self._submit_mod_action(
                    lambda: self.server.swap_and_kill(
                        target_entry, target['name']
                    ),
                    context=f"Swap {target['name']}",
                    announcement=f"{target['name']} was swapped by a mod",
                    log_message=(
                        f"[{now}] {display_name} swapped {target['name']}"
                    ),
                    failure_message=f"[{now}] {display_name}'s swap of {target['name']} failed",
                )
            else:
                self.mod_log.addItem(f"[{now}] {sender} tried to swap but player not found")
                no_player()

        elif cmd == '!kill':
            picked = pick_target("kill")
            if picked is None:
                return
            target = picked[0]
            if target:
                target_entry = player_entry_from_legacy(target)
                self._submit_mod_action(
                    lambda: self.server.kill_player(target_entry),
                    context=f"Kill {target['name']}",
                    announcement=f"{target['name']} was killed by a mod",
                    log_message=(
                        f"[{now}] {display_name} killed {target['name']}"
                    ),
                    failure_message=f"[{now}] {display_name}'s kill of {target['name']} failed",
                )
            else:
                self.mod_log.addItem(f"[{now}] {sender} tried to kill but player not found")
                no_player()

        elif cmd == '!startgame':
            try:
                outcome = start_game.start_local_server()
            except (start_game.StartGameError, weather.WeatherError) as exc:
                wire_log(f"[MODS] !startgame failed: {exc}")
                self.mod_log.addItem(f"[{now}] {sender} tried !startgame - {exc}")
                refuse("Could not start the game early.", "Send start game error",
                       phone=f"Could not start the game early. {exc}")
                return
            if outcome.kind == start_game.STARTED:
                self.mod_log.addItem(
                    f"[{now}] {sender} started the game "
                    f"({outcome.seconds_before}s wait cut to {start_game.SECONDS_LEFT}s)"
                )
                self._send_mod_chat(start_game.reply_for(outcome), "Send start game reply")
            else:
                # nothing to cut short: about to start, or already started
                refuse(start_game.reply_for(outcome), "Send start game reply")

        elif cmd == '!next':
            if self._next_map_too_long():
                # Round 2 N1: the next row would crash the server as it loads.
                refuse(map_names.NEXT_REFUSAL, "Refuse !next: next map name too long")
                self.mod_log.addItem(f"[{now}] {sender} tried !next: the next map's file name is too long")
                return
            self._submit_mod_action(
                lambda: self.server.cycle_mission(),
                context="Cycle to next mission",
                announcement="Skipping to next map...",
                log_message=f"[{now}] {sender} skipped to next map",
            )

        elif cmd == '!mixteams':
            if coop_swaps_blocked(self.server):
                refuse(coop_guard.REFUSAL, "Send co-op swap refusal")
                self.mod_log.addItem(f"[{now}] {sender} tried to mix teams - refused, co-op map")
                return
            submit_team_workflow(
                self,
                self.server.shuffle_teams,
                lambda results: self._mod_team_workflow_succeeded(
                    results, f"[{now}] {sender} mixed teams"
                ),
                "Moderator team mix",
                automatic=True,
            )

        elif cmd == '!balanceteams':
            if coop_swaps_blocked(self.server):
                refuse(coop_guard.REFUSAL, "Send co-op swap refusal")
                self.mod_log.addItem(f"[{now}] {sender} tried to balance teams - refused, co-op map")
                return
            submit_team_workflow(
                self,
                self.server.mix_teams,
                lambda results: self._mod_team_workflow_succeeded(
                    results, f"[{now}] {sender} balanced teams"
                ),
                "Moderator team balance",
                automatic=True,
            )

        elif cmd in ('!autobalance', '!mmrbalance'):
            # The same two switches as in the Players tab (auto_balance_panel.py).
            panel = getattr(self, 'auto_balance_panel', None)
            if panel is None:
                refuse("Team balance is not available here.", "Send balance refusal")
                return
            changed, line = panel.chat_switch(cmd, args[0] if args else '', display_name)
            if changed:
                self.mod_log.addItem(f"[{now}] {sender}: {line}")
                wire_log(f"[BALANCE] {cmd} by {sender}: {line}")
                self._send_mod_chat(line, "Send balance switch")
            else:
                refuse(line, "Send balance state")

        elif cmd == '!time':
            wanted = self._time_of_day(args[0] if args else '')
            if wanted is None:
                refuse(
                    "Usage: !time <hhmm> e.g. !time 9 or !time 1830",
                    "Send time usage",
                )
                return
            # The time as typed: no rounding to the hour, never another hour.
            hour, minute = wanted
            time_str = f"{hour:02d}{minute:02d}"
            self._submit_mod_action(
                lambda: self.server.set_time_of_day(time_str),
                context="Set time of day",
                announcement=(
                    f"Time set to {hour:02d}:{minute:02d}"
                ),
                log_message=(
                    f"[{now}] {sender} requested time of day "
                    f"{hour:02d}:{minute:02d} (unverified)"
                ),
                policy=CompletionPolicy.ACCEPTED,
            )

        elif cmd in weather.CHAT_COMMANDS:
            weather_tab = getattr(self.server, '_weather_tab', None)
            # (reply, refused): refused = nothing changed, the reply says why
            reply, refused = (
                weather_tab.mod_command(display_name, cmd, words)
                if weather_tab else ("Weather is not available.", True)
            )
            self.mod_log.addItem(f"[{now}] {sender} used {cmd} {' '.join(words)}".rstrip())
            if reply and refused:
                refuse(reply, "Send weather reply")
            elif reply:
                self._send_mod_chat(reply, "Send weather reply")

        elif cmd == '!gametime':
            # (the one mod check at the top has already run for every command here)
            raw = args[0] if args else ''
            if not raw or not raw.isascii() or not raw.isdigit():   # '²' is a digit to isdigit (11-mods 3.13)
                refuse(
                    "Usage: !gametime <1-240> minutes",
                    "Send game time usage",
                )
                return
            val = int(raw)
            if val < 1 or val > 240:
                refuse(
                    "Game time must be 1-240 minutes",
                    "Send game time range",
                )
                return
            self._submit_mod_action(
                lambda: self.server.set_setting("gameTime", str(val)),
                context="Set game time",
                announcement=f"Game time set to {val} minutes",
                log_message=(
                    f"[{now}] {sender} set game time to {val} minutes"
                ),
            )

        elif cmd == '!map':
            map_name = ' '.join(args) if args else ''
            wire_log(f"[MODS] !map: map_name='{map_name}'")
            name, filename, source = find_map(map_name)
            wire_log(f"[MODS] !map result: name={name} file={filename} source={source}")
            if name and filename and map_names.too_long(filename):
                refuse(map_names.CHAT_REFUSAL, "Refuse !map: name too long")   # 05 A1
                self.mod_log.addItem(f"[{now}] {sender} tried !map {filename}: file name too long")
                return
            if name and filename:
                mission_target = filename
                if source == "rotation":
                    # Check for duplicates but pass filename (not stale entry)
                    # to switch_mission so it resolves from the current snapshot.
                    try:
                        entry = MissionsTab._resolve_unique_mission_entry(
                            self.server.mission_entries, filename
                        )
                    except ValueError:
                        refuse(
                            self._fit_line("Map is queued more than once: ", name, ""),
                            "Reject ambiguous mission switch",
                        )
                        return
                    if entry is None:
                        refuse(
                            self._fit_line("Map queue changed: ", name, ""),
                            "Reject stale mission switch",
                        )
                        return
                    mission_target = filename
                self._submit_mod_action(
                    lambda: self.server.switch_mission(
                        mission_target,
                        add_if_missing=source == "available",
                    ),
                    context=f"Switch to mission {name}",
                    announcement=self._fit_line("Switching to ", name, "..."),
                    log_message=f"[{now}] {sender} switched to {name}",
                )
            else:
                map_not_found(map_name)
                self.mod_log.addItem(f"[{now}] {sender} tried !map but '{map_name}' not found")

        elif cmd == '!setnext':
            # Queue a map as the next one without skipping the current one
            # (Dale, 2026-11-18).  Same MISSION SETNEXT as the Missions tab's
            # Queue Next; a map not in the rotation is added first.
            map_name = ' '.join(args) if args else ''
            if not map_name:
                refuse("Usage: !setnext <map>", "Send setnext usage")
                return
            name, filename, source = find_map(map_name)
            if not (name and filename):
                map_not_found(map_name)
                self.mod_log.addItem(f"[{now}] {sender} tried !setnext but '{map_name}' not found")
                return
            if map_names.too_long(filename):
                refuse(map_names.CHAT_REFUSAL, "Refuse !setnext: name too long")   # 05 A1
                self.mod_log.addItem(f"[{now}] {sender} tried !setnext {filename}: file name too long")
                return
            queued = [
                m for m in self.server.mission_entries
                if m.filename.casefold() == filename.casefold()
            ]
            if len(queued) > 1:
                refuse(
                    self._fit_line("Map is queued more than once: ", name, ""),
                    "Reject ambiguous next mission",
                )
                self.mod_log.addItem(f"[{now}] {sender} tried !setnext {name} - queued more than once")
                return
            if not queued and source == "rotation":
                refuse(
                    self._fit_line("Map queue changed: ", name, ""),
                    "Reject stale next mission",
                )
                return
            add_first = not queued

            def queued_by_hand(_result, filename=filename):
                # 13 #8: the end-of-match vote leaves a mod's pick alone.
                map_tab = getattr(self.server, '_map_voting_tab', None)
                if map_tab is not None and hasattr(map_tab, 'note_hand_queued'):
                    map_tab.note_hand_queued(filename, f"Mod {shown_sender}")

            self._submit_mod_action(
                lambda: self.server.set_next_mission(
                    filename, add_if_missing=add_first
                ),
                on_success=queued_by_hand,
                context=f"Queue mission {name} as next",
                announcement=(
                    self._fit_line("Next map: ", name, " (added to rotation)") if add_first
                    else self._fit_line("Next map: ", name, "")
                ),
                log_message=(
                    f"[{now}] {sender} set next map to {name}"
                    + (" (added to rotation)" if add_first else "")
                ),
            )

        elif cmd == '!add':
            map_name = ' '.join(args) if args else ''
            name, filename, source = find_map(map_name)
            if name and filename and map_names.too_long(filename):
                refuse(map_names.CHAT_REFUSAL, "Refuse !add: name too long")   # 05 A1
                self.mod_log.addItem(f"[{now}] {sender} tried !add {filename}: file name too long")
                return
            if name and filename:
                self._submit_mod_action(
                    lambda: MissionsTab._send_mission_add_to_server(
                        self.server, filename, 1
                    ),
                    context=f"Add mission {name}",
                    announcement=f"Added {name} to rotation",
                    log_message=(
                        f"[{now}] {sender} added {name} to rotation"
                    ),
                )
            else:
                map_not_found(map_name)
                self.mod_log.addItem(f"[{now}] {sender} tried !add but '{map_name}' not found")

        elif cmd == '!remove':
            map_name = ' '.join(args) if args else ''
            name, filename, source = find_map(map_name)
            if name and filename:
                # Find first matching entry by filename and remove by queue_index
                # (avoids ambiguity error when map is queued multiple times)
                match = next(
                    (m for m in self.server.mission_entries
                     if m.filename.casefold() == filename.casefold()),
                    None,
                )
                if match is None:
                    refuse(
                        f"{name} is not in the rotation",
                        "Send mission rotation response",
                    )
                    return
                self._submit_mod_action(
                    lambda: self.server.remove_mission(match.queue_index),
                    context=f"Remove mission {name}",
                    announcement=f"Removed {name} from rotation",
                    log_message=(
                        f"[{now}] {sender} removed {name} from rotation"
                    ),
                )
            else:
                map_not_found(map_name)
                self.mod_log.addItem(f"[{now}] {sender} tried !remove but '{map_name}' not found")

        elif cmd == '!reload':
            # The Rescan Maps button, typed (Dale, 2026-12-18).  The answer
            # comes when the rescan is done, a few seconds later.
            starter = self.reload_maps
            if starter is None:
                refuse("!reload is not available on this WolfRAT.", "Refuse !reload")
                return
            hand = manual_mode.acting_by_hand()

            def answer(line):
                if hand:
                    with manual_mode.by_hand():
                        self._send_mod_chat(line, "Send !reload result")
                else:
                    self._send_mod_chat(line, "Send !reload result")

            reason = starter(answer)
            if reason:
                refuse(reason, "Refuse !reload")
                self.mod_log.addItem(f"[{now}] {sender} tried !reload: {reason}")
                return
            self.mod_log.addItem(f"[{now}] {sender} reloaded the map list (!reload)")

    def _schedule_vote_milestones(self, vote_id):
        schedule_once(
            self, 20000, lambda: self._vote_milestone(vote_id, 20)
        )
        schedule_once(
            self, 40000, lambda: self._vote_milestone(vote_id, 40)
        )

    def _vote_milestone(self, vote_id, seconds):
        if not self._vote_active or getattr(self, '_vote_id', 0) != vote_id:
            return
        with self._as_started(self._vote_by_hand):
            self._vote_milestone_line(seconds)

    def _vote_milestone_line(self, seconds):
        votes = len(self._on_server(self._vote_voters))
        threshold = votes_needed(self._vote_total, self._vote_threshold)
        needed = max(0, threshold - votes)
        if seconds == 20:
            self._send_mod_chat(
                f"Map Vote (20s): {votes} votes cast so far. Type !yes",
                "Send map vote milestone",
            )
        elif seconds == 40:
            self._send_mod_chat(
                f"Map Vote (40s): Need {needed} more votes to pass! Type !yes",
                "Send map vote milestone",
            )

    def _schedule_skip_milestones(self, skip_id):
        schedule_once(
            self, 20000, lambda: self._skip_milestone(skip_id, 20)
        )
        schedule_once(
            self, 40000, lambda: self._skip_milestone(skip_id, 40)
        )

    def _skip_milestone(self, skip_id, seconds):
        if not self._skip_active or getattr(self, '_skip_id', 0) != skip_id:
            return
        with self._as_started(self._skip_by_hand):
            self._skip_milestone_line(seconds)

    def _skip_milestone_line(self, seconds):
        votes = len(self._on_server(self._skip_voters))
        threshold = votes_needed(self._skip_total, self._skip_threshold)
        needed = max(0, threshold - votes)
        if seconds == 20:
            self._send_mod_chat(
                f"Skip Vote (20s): {votes} votes cast so far. Type !yes",
                "Send skip vote milestone",
            )
        elif seconds == 40:
            self._send_mod_chat(
                f"Skip Vote (40s): Need {needed} more votes to skip! Type !yes",
                "Send skip vote milestone",
            )

    def _vote_expired(self):
        """Called when the 60-second vote timer expires."""
        if not self._vote_active:
            return
        with self._as_started(self._vote_by_hand):
            self._vote_result()

    def _vote_result(self):
        votes = len(self._on_server(self._vote_voters))
        name = self._vote_map_name
        threshold = votes_needed(self._vote_total, self._vote_threshold)
        if votes >= threshold:
            wire_log(f"[VOTE] Passed on expiry: {name} ({votes}/{self._vote_total})")
            self._start_vote_transition(
                self._fit_line("Vote passed! Switching to ", name, "..."),
                f"Vote passed on expiry: {name} "
                f"({votes}/{self._vote_total})",
            )
        else:
            # Dale 2026-12-15 / 12-16: a failed vote pauses !vote AND !skip for
            # 15 minutes (one shared pause), server-wide, kept across a restart.
            self._vote_pause.failed(self._pause_server())
            self._send_mod_chat(
                f"Vote ended: not enough votes ({votes}/{self._vote_total}). Paused 15 min.",
                "Announce expired map vote",
            )
            self.mod_log.addItem(f"Vote expired: {name} ({votes}/{self._vote_total})")
            wire_log(f"[VOTE] Expired: {name} ({votes}/{self._vote_total})")
            self._vote_active = False

    def _skip_expired(self):
        """Called when the 60-second skip vote timer expires."""
        if not self._skip_active:
            return
        with self._as_started(self._skip_by_hand):
            self._skip_result()

    def _skip_result(self):
        votes = len(self._on_server(self._skip_voters))
        threshold = votes_needed(self._skip_total, self._skip_threshold)
        if votes >= threshold:
            wire_log(f"[SKIP] Passed on expiry ({votes}/{self._skip_total})")
            self._start_skip_transition(
                "Skip vote passed! Skipping map...",
                f"Skip vote passed ({votes}/{self._skip_total})",
            )
        else:
            # A failed skip pauses !skip AND !vote for 15 minutes, one shared
            # pause (Dale 2026-12-16).  A passed skip pauses !skip only.
            self._vote_pause.failed(self._pause_server())
            self._send_mod_chat(
                f"Skip vote ended: not enough votes ({votes}/{self._skip_total}). Paused 15 min.",
                "Announce expired skip vote",
            )
            self.mod_log.addItem(f"Skip vote expired ({votes}/{self._skip_total})")
            wire_log(f"[SKIP] Expired ({votes}/{self._skip_total})")
            self._skip_active = False

    def stop_votes_for_manual_mode(self):
        """Manual mode has just started (06 M1): a player vote or skip vote
        still running ends here, quietly.  This copy no longer reads !yes, so
        its 20 s / 40 s lines and its 'not enough votes' would double up with,
        or contradict, the other WolfRAT.  The milestone timers find the vote
        gone and say nothing.

        A vote started on the phone runs on: it is the admin's own doing, and
        this copy keeps reading !yes for it (Dale 2026-12-16), as a map vote
        the admin started by hand on the Map Voting tab runs on."""
        stopped = []
        if (self._vote_active and not self._vote_transition_pending
                and not self._vote_by_hand):
            self._vote_timer.stop()
            self._vote_active = False
            stopped.append("player map vote")
        if (self._skip_active and not self._skip_transition_pending
                and not self._skip_by_hand):
            self._skip_timer.stop()
            self._skip_active = False
            stopped.append("skip vote")
        for what in stopped:
            self.mod_log.addItem(
                f"[{time.strftime('%H:%M:%S')}] Manual mode: the running {what} was stopped")
            wire_log(f"[VOTE] {what} stopped: Manual mode")
        return bool(stopped)


class MapVotingTab(QWidget):
    """End-of-match map voting management."""

    _RP_LABEL = "Map Voting settings (wolfrat_recently_played.json)"

    def __init__(
        self,
        server: ServerManager,
        missions_tab: MissionsTab,
        runtime: DesktopRuntime | None = None,
    ):
        super().__init__()
        self.server = server
        self.runtime = runtime or DesktopRuntime.production()
        self._admin_futures = QtAdminDispatcher(
            parent=self, error_sink=self.log
        )
        self.missions_tab = missions_tab
        self.server._map_voting_tab = self  # allow mods system to forward votes
        # Votes are read from the main window's chat signal (on_chat), which
        # carries each new chat line once with its checked speaker.  The old
        # raw-chat listener re-read the server's whole 40-line chat window on
        # every pass, so votes typed before the vote counted (13-map-voting
        # fault 2) and 'a: !1' was a voter called 'a' (fault 1).

        self._vote_active = False
        self._vote_by_hand = False      # Start Vote Now / the phone: runs on in Manual mode
        self._vote_stage = 'idle'
        self._votes = {}  # pid -> map_index (1,2,3)
        self._map_choices = [] # [(MissionEntry, filename), ...]
        self._last_progress_update = 0
        self._server_game_time_total = 0  # total minutes from server
        self._server_game_time_remaining = 0  # remaining minutes from server
        self._server_time_updated = 0  # timestamp of last server update
        # Optional early-vote rules, all off unless the saved file says otherwise.
        self._mode_rules = vote_rules.rules_from_json(None)
        self._kill_watch = vote_rules.KillWatch()
        self._caps_watch = vote_rules.KillWatch()
        self.game_type_now = lambda: None       # g_GameType, wired by the main window
        self.caps_to_go = lambda: None          # CTF/FB flags or goals still needed, wired likewise
        self._hold_logged = False
        self._join_grace = vote_rules.JoinGrace()
        self._zone_rule = False
        self._coop_rule = True                  # co-op has no timer: without this it never votes
        self._coop_objectives_left = 1
        self._coop_minutes_enabled = False      # co-op minutes = WolfRAT's own mission clock
        self._coop_minutes = vote_rules.DEFAULT_MINUTES_IN
        self._coop_ai_enabled = False
        self._coop_ai_pct = 25
        self.coop_ai_left = lambda: None        # (alive, at start), wired by the main window
        self._ai_watch = vote_rules.KillWatch()
        self.zones_left = lambda: None          # the Bans tab's reader, wired by the main window
        self._zone_fired_map = None
        self.coop_objectives = lambda: None     # (done, total) on co-op, wired by the main window
        self._coop_fired_map = None
        # review-1215: the map being played from the server's memory (13 #3),
        # whether a players' !vote / !skip runs (13 #16), a next map queued by
        # hand on this map (13 #8), and how long this vote runs (13 #7).
        self.loaded_map = lambda: None
        self.player_vote_running = lambda: False
        self._hand_queued = None      # (map being played, casefolded; file; who)
        self._hand_logged = False
        self._vote_seconds = None
        self._vote_done_map = None    # 13 #11: the map whose vote has run

        self._recently_played_file = str(
            self.runtime.path("wolfrat_recently_played.json")
        )
        # safe_store + one check per value (review-1215 13-map-voting 4,
        # 17-core pattern 1): a damaged file is kept aside and the owner told;
        # a wrong value falls back to its own default instead of stopping
        # WolfRAT opening; the rest of the settings still load.
        self._recently_played = []
        self._current_map = None
        self._match_start_time = 0
        self._reset_pool_pct = 50
        self._vote_choices = 3
        self._voting_enabled = True
        self._match_duration = 30
        self._trigger_mins = 3
        self._vote_duration = 2
        self._min_players = vote_rules.DEFAULT_MIN_PLAYERS
        data = safe_store.load_data(self._recently_played_file, label=self._RP_LABEL,
                                    expect=(dict, list))
        if isinstance(data, list):                    # oldest format: just the list
            data = {'recently_played': data}
        label = self._RP_LABEL
        pick = safe_store.pick
        if data:
            self._recently_played = safe_store.str_list(data.get('recently_played'))
            current = data.get('current_map')
            self._current_map = current if isinstance(current, str) else None
            self._match_start_time = pick(data, 'match_start_time', 0, float, lo=0, label=label)
            self._reset_pool_pct = pick(data, 'reset_pool_pct', 50, int, lo=20, hi=100, label=label)
            self._vote_choices = pick(data, 'vote_choices', 3, int, lo=2, hi=5, label=label)
            self._voting_enabled = pick(data, 'voting_enabled', True, bool, label=label)
            self._match_duration = pick(data, 'match_duration', 30, int, lo=1, hi=120, label=label)
            self._trigger_mins = pick(data, 'trigger_mins', 3, int, lo=1, hi=20, label=label)
            self._vote_duration = pick(data, 'vote_duration', 2, int, lo=1, hi=10, label=label)
            try:
                self._min_players = vote_rules.clamp_min_players(
                    pick(data, 'min_players', vote_rules.DEFAULT_MIN_PLAYERS, int, label=label))
            except Exception:
                self._min_players = vote_rules.DEFAULT_MIN_PLAYERS
            try:
                self._mode_rules = vote_rules.rules_from_json(data.get('mode_rules'))
            except Exception:
                pick(data, 'mode_rules', None, dict, label=label)          # one log line
            self._zone_rule = pick(data, 'zone_rule', False, bool, label=label)
            self._coop_rule = pick(data, 'coop_rule', True, bool, label=label)
            self._coop_objectives_left = pick(data, 'coop_objectives_left', 1, int, lo=1, hi=7, label=label)
            self._coop_minutes_enabled = pick(data, 'coop_minutes_enabled', False, bool, label=label)
            self._coop_ai_enabled = pick(data, 'coop_ai_enabled', False, bool, label=label)
            self._coop_minutes = pick(data, 'coop_minutes', vote_rules.DEFAULT_MINUTES_IN, int,
                                      lo=1, hi=240, label=label)
            self._coop_ai_pct = pick(data, 'coop_ai_pct', 25, int, lo=1, hi=99, label=label)
            done = data.get('vote_done_map')
            self._vote_done_map = done if isinstance(done, str) and done else None
        if (self._vote_done_map and self._current_map
                and self._vote_done_map.casefold() == self._current_map.casefold()):
            # 13 #11: WolfRAT restarted on a map whose vote has already run.
            self._vote_stage = 'done'

        self._build_ui()

        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start(5000)

    def _send_vote_chat(self, message, context="Send map vote chat"):
        """Every vote line, in the vote colour.  A vote the admin started by
        hand (Start Vote Now, the phone) runs to the end in Manual mode too
        (vault Manual Mode.md); an automatic one is held."""
        return say_public(self, message, tone=chat_out.VOTE, context=context,
                          by_hand=getattr(self, "_vote_by_hand", False))

    def _start_vote_by_hand(self):
        with manual_mode.by_hand():
            self._start_vote()

    def stop_for_manual_mode(self):
        """Manual mode has just started: an AUTOMATIC vote still running ends
        here, quietly (13 #12).  One the admin started by hand runs on."""
        if not self._vote_active or getattr(self, "_vote_by_hand", False):
            return False
        self._vote_active = False
        self._vote_stage = 'idle'
        self._votes = {}
        self._map_choices = []
        self.status_lbl.setText("Status: Manual mode - the running vote was stopped.")
        self.log("Manual mode: the automatic map vote that was running was stopped.")
        wire_log("[VOTE] automatic vote stopped: Manual mode")
        return True

    def _build_ui(self):
        # Settings + log on the left, the optional early-vote rules on the
        # right, all inside a scroll area: at small window sizes the tab
        # scrolls instead of crushing rows on top of each other.
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        columns = QHBoxLayout(content)
        layout = QVBoxLayout()
        columns.addLayout(layout, 2)
        scroll.setWidget(content)
        root.addWidget(scroll)

        def small(spin):
            spin.setMaximumWidth(70)
            return spin

        config_group = QGroupBox("Map Voting Configuration")
        config_layout = QGridLayout()
        config_layout.setHorizontalSpacing(12)

        self.enable_cb = QCheckBox("Enable End-of-Match Auto Voting")
        self.enable_cb.setChecked(self._voting_enabled)
        config_layout.addWidget(self.enable_cb, 0, 0, 1, 6)

        # 13 #21: this box looked like a setting but was overwritten by the
        # server's game time on every read: now it only shows it.
        match_label = QLabel("Match length (from the server):")
        match_label.setToolTip("The map's game time as the server reports it. Set it on the Settings tab or with !gametime.")
        config_layout.addWidget(match_label, 1, 0)
        self.match_duration_spin = small(QSpinBox())
        self.match_duration_spin.setRange(1, 120)
        self.match_duration_spin.setValue(self._match_duration)
        self.match_duration_spin.setReadOnly(True)
        self.match_duration_spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.match_duration_spin.setToolTip(match_label.toolTip())
        config_layout.addWidget(self.match_duration_spin, 1, 1)

        config_layout.addWidget(QLabel("Trigger Vote X mins before end:"), 2, 0)
        self.trigger_spin = small(QSpinBox())
        self.trigger_spin.setRange(1, 20)
        self.trigger_spin.setValue(self._trigger_mins)
        config_layout.addWidget(self.trigger_spin, 2, 1)

        config_layout.addWidget(QLabel("Vote Duration (mins):"), 3, 0)
        self.duration_spin = small(QSpinBox())
        self.duration_spin.setRange(1, 10)
        self.duration_spin.setValue(self._vote_duration)
        config_layout.addWidget(self.duration_spin, 3, 1)

        config_layout.addWidget(QLabel("Vote Choices (2-5):"), 1, 2)
        self.choices_spin = small(QSpinBox())
        self.choices_spin.setRange(2, 5)
        self.choices_spin.setValue(self._vote_choices)
        config_layout.addWidget(self.choices_spin, 1, 3)

        config_layout.addWidget(QLabel("Reset Pool At:"), 2, 2)
        slider_layout = QHBoxLayout()
        self.reset_pool_slider = QSlider(Qt.Orientation.Horizontal)
        self.reset_pool_slider.setRange(20, 100)
        self.reset_pool_slider.setSingleStep(5)
        self.reset_pool_slider.setValue(self._reset_pool_pct)
        self.reset_pool_slider.setMaximumWidth(220)
        self.reset_pool_slider.setStyleSheet("""
            QSlider::groove:horizontal { background: #1a1a00; height: 8px; border-radius: 4px; }
            QSlider::handle:horizontal { background: #e8c840; width: 16px; height: 16px; margin: -4px 0; border-radius: 8px; }
            QSlider::handle:horizontal:hover { background: #ffd700; }
            QSlider::sub-page:horizontal { background: #807020; height: 8px; border-radius: 4px; }
        """)
        self.reset_pool_val_lbl = QLabel(f"{self._reset_pool_pct}%")
        slider_layout.addWidget(self.reset_pool_slider)
        slider_layout.addWidget(self.reset_pool_val_lbl)
        slider_layout.addStretch()
        config_layout.addLayout(slider_layout, 2, 3)

        blacklist_title = QLabel("Blacklist:")
        blacklist_title.setToolTip("Maps are only blacklisted if players are on the server and actively voting.")
        config_layout.addWidget(blacklist_title, 3, 2)

        self.blacklist_lbl = QLabel("...")
        self.blacklist_lbl.setStyleSheet("font-weight: bold; color: #a89830;")
        self.blacklist_lbl.setToolTip("Maps are only blacklisted if players are on the server and actively voting.")
        config_layout.addWidget(self.blacklist_lbl, 3, 3)

        min_title = QLabel("Only auto-vote with at least this many players:")
        min_tip = (
            "Nobody on the server, or fewer than this? The automatic vote waits "
            "and the status line says so. Counts the players the Server tab "
            f"shows. When a join lets a waiting vote start, it starts "
            f"{vote_rules.JOIN_GRACE_SECS} seconds later so they have loaded in "
            "and can see the maps. "
            "'Start Vote Now' and a mod's !startvote are not affected."
        )
        min_title.setToolTip(min_tip)
        config_layout.addWidget(min_title, 4, 0)
        self.min_players_spin = small(QSpinBox())
        self.min_players_spin.setRange(*vote_rules.MIN_PLAYERS_RANGE)
        self.min_players_spin.setValue(self._min_players)
        self.min_players_spin.setToolTip(min_tip)
        config_layout.addWidget(self.min_players_spin, 4, 1)

        # 13 #7: say so when a vote would not fit in the minutes left.
        self.timing_warn_lbl = QLabel("")
        self.timing_warn_lbl.setWordWrap(True)
        self.timing_warn_lbl.setStyleSheet("color: #ff8060;")
        config_layout.addWidget(self.timing_warn_lbl, 6, 0, 1, 6)
        self.trigger_spin.valueChanged.connect(self._update_timing_warning)
        self.duration_spin.valueChanged.connect(self._update_timing_warning)
        self._update_timing_warning()

        self.start_btn = SatisfyingButton("Start Vote Now")
        self.start_btn.clicked.connect(self._start_vote_by_hand)
        config_layout.addWidget(self.start_btn, 5, 0, 1, 4)
        config_layout.setColumnStretch(4, 1)

        self.reset_pool_slider.valueChanged.connect(self._on_reset_pool_changed)
        self.choices_spin.valueChanged.connect(self._save_recently_played)
        self.enable_cb.stateChanged.connect(self._save_recently_played)
        self.match_duration_spin.valueChanged.connect(self._save_recently_played)
        self.trigger_spin.valueChanged.connect(self._save_recently_played)
        self.duration_spin.valueChanged.connect(self._save_recently_played)
        self.min_players_spin.valueChanged.connect(self._save_recently_played)

        config_group.setLayout(config_layout)
        layout.addWidget(config_group)

        columns.addWidget(self._build_early_rules_group(), 3)

        self.status_lbl = QLabel("Status: Waiting for map change...")
        self.status_lbl.setStyleSheet("font-size: 11pt; padding: 10px; color: #a89830;")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 9pt; "
            "background-color: #0a0a00; color: #a89830; border: 1px solid #3a3a00;"
        )
        self.log_text.setMinimumHeight(90)
        layout.addWidget(self.log_text, 1)

    _EARLY_RULES_HELP = (
        "<b>Why this is here:</b> the normal vote starts a few minutes before "
        "the <b>timer</b> runs out. Some modes end on a <b>score</b> instead - a "
        "team deathmatch hitting its kill limit, a King of the Hill or Capture "
        "the Flag reaching its score - so the map changes before the vote ever "
        "starts and nobody gets to vote.<br><br>"
        "Tick a rule and the vote starts earlier on those maps only. "
        "<b>Everything here is off by default except Co-op - leave it off and "
        "voting works exactly as it always has.</b> (Co-op has no timer, so without "
        "its rule a co-op mission never gets a vote.) The mode comes from the server "
        "when it runs on this PC, otherwise from the map's file name. The first rule reached starts the vote, it runs once per map, "
        "and the winner only becomes the NEXT map - the match carries on. "
        "Mods can still type <b>!startvote</b>."
    )

    _MODE_PREFIX_HINTS = {
        vote_rules.MODE_TDM: "TD",
        vote_rules.MODE_DM: "DM",
        vote_rules.MODE_TKOTH: "TK",
        vote_rules.MODE_CTF: "CTF",
        vote_rules.MODE_FB: "FB",
        vote_rules.MODE_OTHER: "not AS / AAS",
    }

    def _build_early_rules_group(self):
        group = QGroupBox("Maps that can end early (optional)")
        outer = QVBoxLayout()

        help_lbl = QLabel(self._EARLY_RULES_HELP)
        help_lbl.setWordWrap(True)
        help_lbl.setTextFormat(Qt.TextFormat.RichText)
        help_lbl.setStyleSheet("font-size: 9pt; color: #c8b040;")
        # A wrapped label reports its unwrapped width unless told it may shrink,
        # which pushed the whole group off the right-hand edge.
        help_lbl.setMinimumWidth(240)
        help_lbl.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        outer.addWidget(help_lbl)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self._rule_widgets = {}
        self._caps_widgets = {}
        row = -1
        for mode in vote_rules.SCORE_MODES:
            row += 1
            rule = self._mode_rules.get(mode, vote_rules.ModeRule())
            name = QLabel(
                f"{vote_rules.MODE_LABELS[mode]}  "
                f"<span style='color:#807020'>({self._MODE_PREFIX_HINTS[mode]})</span>"
            )
            name.setTextFormat(Qt.TextFormat.RichText)
            grid.addWidget(name, row, 0)

            minutes_cb = QCheckBox("vote")
            minutes_cb.setChecked(rule.minutes_in_enabled)
            minutes_spin = QSpinBox()
            minutes_spin.setRange(1, 240)
            minutes_spin.setValue(rule.minutes_in)
            minutes_spin.setMaximumWidth(70)
            minutes_spin.setEnabled(rule.minutes_in_enabled)
            minutes_cb.toggled.connect(minutes_spin.setEnabled)
            grid.addWidget(minutes_cb, row, 1)
            grid.addWidget(minutes_spin, row, 2)
            grid.addWidget(QLabel("mins in"), row, 3)

            kills_cb = kills_spin = None
            if mode in vote_rules.KILL_MODES:
                kills_cb = QCheckBox("or within")
                kills_cb.setChecked(rule.kill_watch_enabled)
                kills_spin = QSpinBox()
                kills_spin.setRange(1, 500)
                kills_spin.setValue(rule.kills_before_limit)
                kills_spin.setMaximumWidth(70)
                kills_spin.setEnabled(rule.kill_watch_enabled)
                kills_cb.toggled.connect(kills_spin.setEnabled)
                kills_cb.setToolTip(
                    "Kills are read from the player list every 5 seconds. A player "
                    "who leaves takes their kills with them, so the total can read "
                    "a little low - keep this margin generous."
                )
                kills_row = QHBoxLayout()
                kills_row.addWidget(kills_cb)
                kills_row.addWidget(kills_spin)
                kills_row.addWidget(QLabel("kills of the limit"))
                kills_row.addStretch()
                # Its own line under the mode: side by side it ran off the
                # right-hand edge at ordinary window widths.
                row += 1
                grid.addLayout(kills_row, row, 1, 1, 4)

            if mode in vote_rules.CAPS_MODES:
                what = vote_rules.CAPS_WORD[mode]
                caps_cb = QCheckBox("or within")
                caps_cb.setChecked(rule.caps_watch_enabled)
                caps_spin = QSpinBox()
                caps_spin.setRange(1, 50)
                caps_spin.setValue(rule.caps_before_win)
                caps_spin.setMaximumWidth(70)
                caps_spin.setEnabled(rule.caps_watch_enabled)
                caps_cb.toggled.connect(caps_spin.setEnabled)
                caps_cb.setToolTip(
                    f"Starts the vote when a team is this many {what} from winning. "
                    "If nobody gets that close, the vote still starts at the normal "
                    "minutes before the end. Read from the server, so it needs the "
                    "server on this PC."
                )
                caps_row = QHBoxLayout()
                caps_row.addWidget(caps_cb)
                caps_row.addWidget(caps_spin)
                caps_row.addWidget(QLabel(f"{what} of the win (server on this PC)"))
                caps_row.addStretch()
                row += 1
                grid.addLayout(caps_row, row, 1, 1, 4)
                caps_cb.toggled.connect(self._save_recently_played)
                caps_spin.valueChanged.connect(self._save_recently_played)
                self._caps_widgets[mode] = (caps_cb, caps_spin)

            for widget in (minutes_cb, kills_cb):
                if widget is not None:
                    widget.toggled.connect(self._save_recently_played)
            for widget in (minutes_spin, kills_spin):
                if widget is not None:
                    widget.valueChanged.connect(self._save_recently_played)
            self._rule_widgets[mode] = (minutes_cb, minutes_spin, kills_cb, kills_spin)
            if mode == vote_rules.MODE_FB:
                row = self._build_coop_rows(grid, row)
        grid.setColumnStretch(4, 1)
        outer.addLayout(grid)

        # Advance and Secure: the only honest signal is the zone chain itself,
        # read from the server on this PC (2026-09-22, proven on Doslin Oblast).
        self.zone_rule_cb = QCheckBox(
            "Advance and Secure: start the vote when one zone is left "
            "(the server must run on this PC)"
        )
        self.zone_rule_cb.setChecked(self._zone_rule)
        self.zone_rule_cb.setToolTip(
            "WolfRAT reads every zone's owner from the running server. When the leading "
            "team has one zone to go, the vote starts - however much time is on the clock. "
            "Does nothing on maps without zones or when the server is on another machine."
        )
        self.zone_rule_cb.toggled.connect(self._save_recently_played)
        outer.addWidget(self.zone_rule_cb)


        self.current_mode_lbl = QLabel("Current map: -")
        self.current_mode_lbl.setStyleSheet("font-size: 9pt; color: #a89830;")
        outer.addWidget(self.current_mode_lbl)
        outer.addStretch()

        group.setLayout(outer)
        return group

    def _build_coop_rows(self, grid, row):
        """Co-op, under Flagball (Dale 2026-09-23).  Co-op missions have no
        round timer, so these read the mission from the server on this PC."""
        def spin(low, high, value, enabled):
            box = QSpinBox()
            box.setRange(low, high)
            box.setValue(value)
            box.setMaximumWidth(70)
            box.setEnabled(enabled)
            return box

        row += 1
        name = QLabel("Co-op  <span style='color:#807020'>(server on this PC)</span>")
        name.setTextFormat(Qt.TextFormat.RichText)
        grid.addWidget(name, row, 0)
        self.coop_minutes_cb = QCheckBox("vote")
        self.coop_minutes_cb.setChecked(self._coop_minutes_enabled)
        self.coop_minutes_cb.setToolTip(
            "Co-op has no round timer, so this counts from when WolfRAT saw the "
            "mission start.")
        self.coop_minutes_spin = spin(1, 240, self._coop_minutes, self._coop_minutes_enabled)
        self.coop_minutes_cb.toggled.connect(self.coop_minutes_spin.setEnabled)
        grid.addWidget(self.coop_minutes_cb, row, 1)
        grid.addWidget(self.coop_minutes_spin, row, 2)
        grid.addWidget(QLabel("mins in"), row, 3)

        row += 1
        objectives_row = QHBoxLayout()
        self.coop_rule_cb = QCheckBox("or when")
        self.coop_rule_cb.setChecked(self._coop_rule)
        self.coop_rule_cb.setToolTip(
            "Reads the mission's objectives from the server - the same list players "
            "see in game. Missions with only one objective never start it early.")
        self.coop_left_spin = spin(1, 7, self._coop_objectives_left, self._coop_rule)
        self.coop_rule_cb.toggled.connect(self.coop_left_spin.setEnabled)
        objectives_row.addWidget(self.coop_rule_cb)
        objectives_row.addWidget(self.coop_left_spin)
        objectives_row.addWidget(QLabel("objective(s) left"))
        objectives_row.addStretch()
        grid.addLayout(objectives_row, row, 1, 1, 4)

        row += 1
        ai_row = QHBoxLayout()
        self.coop_ai_cb = QCheckBox("or when AI left falls below")
        self.coop_ai_cb.setChecked(self._coop_ai_enabled)
        self.coop_ai_cb.setToolTip(
            "Counts the mission's AI units that are still alive against how many "
            "the mission started with.")
        self.coop_ai_spin = spin(1, 99, self._coop_ai_pct, self._coop_ai_enabled)
        self.coop_ai_spin.setSuffix(" %")
        self.coop_ai_spin.setMaximumWidth(80)
        self.coop_ai_cb.toggled.connect(self.coop_ai_spin.setEnabled)
        ai_row.addWidget(self.coop_ai_cb)
        ai_row.addWidget(self.coop_ai_spin)
        ai_row.addStretch()
        grid.addLayout(ai_row, row, 1, 1, 4)

        for box in (self.coop_minutes_cb, self.coop_rule_cb, self.coop_ai_cb):
            box.toggled.connect(self._save_recently_played)
        for box in (self.coop_minutes_spin, self.coop_left_spin, self.coop_ai_spin):
            box.valueChanged.connect(self._save_recently_played)
        return row

    def _current_rules(self):
        """The early-vote rules as the tick boxes stand right now."""
        widgets = getattr(self, '_rule_widgets', None)
        if not widgets:
            return self._mode_rules
        rules = {}
        caps = getattr(self, '_caps_widgets', {})
        for mode, (minutes_cb, minutes_spin, kills_cb, kills_spin) in widgets.items():
            caps_cb, caps_spin = caps.get(mode, (None, None))
            rules[mode] = vote_rules.ModeRule(
                caps_watch_enabled=bool(caps_cb and caps_cb.isChecked()),
                caps_before_win=(caps_spin.value() if caps_spin
                                 else vote_rules.DEFAULT_CAPS_BEFORE_WIN),
                minutes_in_enabled=minutes_cb.isChecked(),
                minutes_in=minutes_spin.value(),
                kill_watch_enabled=bool(kills_cb and kills_cb.isChecked()),
                kills_before_limit=(
                    kills_spin.value() if kills_spin
                    else vote_rules.DEFAULT_KILLS_BEFORE_LIMIT
                ),
            )
        return rules

    def _show_current_mode(self, mode):
        if not self._current_map:
            self.current_mode_lbl.setText("Current map: -")
            return
        self.current_mode_lbl.setText(
            f"Current map: {self._current_map}  ->  "
            f"{vote_rules.MODE_LABELS.get(mode, mode)}"
        )

    def _update_timing_warning(self, *_args):
        if self.duration_spin.value() >= self.trigger_spin.value():
            self.timing_warn_lbl.setText(
                "Vote Duration is not shorter than the trigger: the map would end "
                "before the vote does. WolfRAT shortens the vote to fit the time "
                "left, so make the trigger longer than the vote.")
        else:
            self.timing_warn_lbl.setText("")

    def note_hand_queued(self, filename, who):
        """The owner (Queue Next) or a mod (!setnext) picked the next map
        by hand on this map: the automatic vote leaves it alone (13 #8)."""
        current = (self._current_map or '').casefold()
        self._hand_queued = (current, str(filename), str(who))
        self._hand_logged = False
        if self._vote_stage == 'idle':
            self.log(f"{who} queued {filename} as the next map: no automatic "
                     "vote on this map.")

    def _on_reset_pool_changed(self, val):
        self.reset_pool_val_lbl.setText(f"{val}%")
        self._update_blacklist_label()
        self._save_recently_played()

    def _update_blacklist_label(self):
        mtab = getattr(self, 'missions_tab', None)
        if not mtab and hasattr(self.parent(), 'missions_tab'):
            mtab = self.parent().missions_tab

        total = len(mtab._rotation_maps) if (mtab and hasattr(mtab, '_rotation_maps') and mtab._rotation_maps) else 0
        if total > 0:
            pct = self.reset_pool_slider.value() / 100.0
            limit = max(1, int(total * pct))
            current = len(self._recently_played)
            rem = max(0, limit - current)
            self.blacklist_lbl.setText(f"{current} blacklisted ({rem} remaining before reset)")
        else:
            self.blacklist_lbl.setText(f"{len(self._recently_played)} blacklisted (No rotation set)")

    def log(self, msg):
        import time
        now = time.strftime('%H:%M:%S')
        self.log_text.appendPlainText(f"[{now}] {msg}")

    def _save_recently_played(self):
        import json
        try:
            data = {
                'recently_played': self._recently_played,
                'current_map': self._current_map,
                'match_start_time': self._match_start_time,
                'reset_pool_pct': self.reset_pool_slider.value(),
                'vote_choices': self.choices_spin.value(),
                'voting_enabled': self.enable_cb.isChecked(),
                'match_duration': self.match_duration_spin.value(),
                'trigger_mins': self.trigger_spin.value(),
                'vote_duration': self.duration_spin.value(),
                'min_players': self.min_players_spin.value(),
                'mode_rules': vote_rules.rules_to_json(self._current_rules()),
                'zone_rule': bool(getattr(self, 'zone_rule_cb', None) and self.zone_rule_cb.isChecked()),
                'coop_rule': bool(self.coop_rule_cb.isChecked()) if hasattr(self, 'coop_rule_cb') else self._coop_rule,
                'coop_objectives_left': (self.coop_left_spin.value() if hasattr(self, 'coop_left_spin')
                                         else self._coop_objectives_left),
                'coop_minutes_enabled': (self.coop_minutes_cb.isChecked() if hasattr(self, 'coop_minutes_cb')
                                         else self._coop_minutes_enabled),
                'coop_minutes': (self.coop_minutes_spin.value() if hasattr(self, 'coop_minutes_spin')
                                 else self._coop_minutes),
                'coop_ai_enabled': (self.coop_ai_cb.isChecked() if hasattr(self, 'coop_ai_cb')
                                    else self._coop_ai_enabled),
                'coop_ai_pct': self.coop_ai_spin.value() if hasattr(self, 'coop_ai_spin') else self._coop_ai_pct,
                # 13 #11: a restart on this map runs no second vote.
                'vote_done_map': self._vote_done_map,
            }
        except Exception:
            return
        safe_store.save(self._recently_played_file, data, label=self._RP_LABEL, indent=None)

    def _map_being_played(self, missions):
        """The file name of the map being played, or None when nothing says.

        The server's memory when WolfRAT is on its PC (as Map Weapons uses);
        else the <CURRENT MISSION> row, its file name taken by the extension
        so 'AS - Black Rock TAC.npj' stays whole (13 #5: it was cut to 'AS').
        NEVER the <NEXT MISSION> row (13 #3: with no current row the vote's
        own winner looked like a new map and a fresh vote started straight
        after each one)."""
        import re
        try:
            loaded = self.loaded_map()
        except Exception:
            loaded = None
        if isinstance(loaded, str) and loaded.strip():
            return loaded.strip()
        for raw in missions or ():
            raw = str(raw)
            if '<CURRENT MISSION>' in raw:
                name = MissionsStore._clean(re.sub(r'<[^>]*>', '', raw))
                return name or None
        for entry in getattr(self.server, 'mission_entries', None) or ():
            if getattr(entry, 'is_current', False):
                return entry.filename
        return None

    def _cancel_running_vote(self, why):
        """A vote still running when its map ends is dropped WITH a line
        (13 #7: it used to vanish without a word)."""
        if self._vote_active and self._vote_stage == 'voting':
            self._send_vote_chat("Map vote cancelled - the map ended.",
                                 "Cancel map vote at map end")
            self.log(f"Vote cancelled: {why}.")
            wire_log(f"[VOTE] cancelled: {why}")

    def on_missions_updated(self, missions):
        import time
        current = self._map_being_played(missions)

        if current and current.casefold() != (self._current_map or '').casefold():
            display = self.missions_tab._find_display_name(current)
            self.log(f"New map detected: {display}. Resetting stopwatch.")
            self._cancel_running_vote("the map changed")
            self._current_map = current
            self._match_start_time = time.time()
            self._vote_active = False
            self._vote_stage = 'idle'
            self._vote_done_map = None
            self._hand_queued = None
            self._hand_logged = False
            self._kill_watch.reset()
            self._caps_watch.reset()
            self._ai_watch.reset()
            self._hold_logged = False
            self._join_grace.reset()
            self._zone_fired_map = None
            self._coop_fired_map = None

            # --- FIX: Clear list if it hits 50% of the total rotation ---
            mtab = getattr(self, 'missions_tab', None)
            if not mtab and hasattr(self.parent(), 'missions_tab'):
                mtab = self.parent().missions_tab

            if mtab and mtab._rotation_maps:
                total_maps = len(mtab._rotation_maps)
                pct = self.reset_pool_slider.value() / 100.0
                limit = max(1, int(total_maps * pct))
                if len(self._recently_played) >= limit:
                    self.log(f"Recent maps reached {limit} ({self.reset_pool_slider.value()}% of {total_maps}). Clearing list.")
                    self._recently_played.clear()
            # ------------------------------------------------------------

            # --- FIX: Only add to blacklist if there are players ---
            has_players = len(self.server.players) > 0
            if has_players and current not in self._recently_played:
                self._recently_played.append(current)
            elif not has_players:
                self.log(f"Server is empty. {display} not added to blacklist.")
            # -------------------------------------------------------

            self._save_recently_played()
            schedule_once(self, 500, self._update_blacklist_label)

    def update_game_time(self, total_mins, remaining_mins):
        """Called by SettingsTab when GameTime is received from server."""
        import time
        if total_mins <= 0:
            # 0/0 = no match running (the server is on its menus, e.g. just
            # restarted). Not "0 minutes left": ignore it, and drop any vote
            # held from before - it belonged to a match that is gone.
            # (Dale 2026-10-15: a vote held from 0/0 started 1 min into Kutu.)
            self._join_grace.reset()
            return
        prev_total = self._server_game_time_total
        prev_left = self._server_game_time_remaining
        prev_at = self._server_time_updated
        self._server_game_time_total = total_mins
        self._server_game_time_remaining = remaining_mins
        self._server_time_updated = time.time()
        # Auto-sync match duration spinbox with server value
        if total_mins > 0:
            self.match_duration_spin.setValue(total_mins)
        if (prev_at and total_mins == prev_total and remaining_mins >= prev_left + 2
                and remaining_mins >= total_mins - 1 and self._vote_stage != 'idle'):
            # 13 #6: the clock went back to full on the same map (the same
            # map played again, or the second half of an x2 map): a new round,
            # so a new vote may run, as on a new map.
            self._cancel_running_vote("the round started again")
            self.log("The round started again on the same map: a new vote can run.")
            self._vote_active = False
            self._vote_stage = 'idle'
            self._vote_done_map = None
            self._hand_queued = None
            self._match_start_time = time.time()
            self._kill_watch.reset()
            self._caps_watch.reset()
            self._join_grace.reset()
            self._save_recently_played()

    def _tick(self):
        import time

        # Voting stage — uses local timer for vote duration (short, self-contained)
        if self._vote_stage == 'voting':
            vote_elapsed = time.time() - self._vote_start_time
            vote_dur_secs = self._vote_seconds or self.duration_spin.value() * 60
            rem = vote_dur_secs - vote_elapsed
            if rem > 0:
                self.status_lbl.setText(f"Status: VOTE ACTIVE! ({int(rem//60):02d}:{int(rem%60):02d} remaining)")
                third = vote_dur_secs / 3
                if vote_elapsed >= third and self._last_progress_update < 1:
                    self._send_progress_update()
                    self._last_progress_update = 1
                elif vote_elapsed >= third * 2 and self._last_progress_update < 2:
                    self._send_progress_update()
                    self._last_progress_update = 2
            else:
                self._end_vote()
            return

        # Done stage — nothing to do
        if self._vote_stage == 'done':
            return

        # Idle stage — use server GameTime to decide when to fire
        if self._vote_stage == 'idle':
            trigger_mins = self.trigger_spin.value()

            # Co-op has no round timer, so it is decided by objectives before
            # any of the time checks below (Dale 2026-09-23: the normal vote,
            # once the second-last objective is done).
            coop = self._coop_decision()
            if coop is not None:
                if self._act_on_auto_decision(coop) and coop.fire:
                    self._coop_fired_map = self._current_map
                return

            # No server time yet — show waiting
            if not self._server_time_updated:
                self.status_lbl.setText("Status: Waiting for server data...")
                return

            # Server time stale (>60s old) — show warning
            if (time.time() - self._server_time_updated) > 60:
                self.status_lbl.setText(f"Status: Server data stale ({self._server_game_time_remaining}m). Waiting for update...")
                return

            # The server's own game type when it runs on this PC; the map
            # filename otherwise (as before).
            try:
                mode = vote_rules.family_from_game_type(self.game_type_now())
            except Exception:
                mode = None
            mode = mode or vote_rules.game_mode(self._current_map)
            self._show_current_mode(mode)
            try:
                caps_to_go = self.caps_to_go()
            except Exception:
                caps_to_go = None
            decision = vote_rules.decide(
                vote_rules.MatchView(
                    self._current_map,
                    self._server_game_time_remaining,
                    self._server_game_time_total,
                    vote_rules.leading_kills(mode, self.server.player_entries),
                    vote_rules.kill_limit(self.server.game_settings),
                    mode,
                    caps_to_go,
                ),
                trigger_mins,
                self._current_rules(),
                self._kill_watch,
                self._caps_watch,
            )
            if (not decision.fire and mode == vote_rules.MODE_AS
                    and self.zone_rule_cb.isChecked() and self._zone_fired_map != self._current_map):
                try:
                    left = self.zones_left()
                except Exception:
                    left = None
                if left is not None:
                    team, to_go = left
                    if to_go == 1:
                        self._zone_fired_map = self._current_map
                        decision = vote_rules.Decision(
                            True, "AAS: one zone left (rule: start the vote when one zone is left)",
                            decision.status)
                    else:
                        decision = vote_rules.Decision(
                            False, "", decision.status + f"   |   AAS: {to_go} zones to go")
            self._act_on_auto_decision(decision)

    def _coop_decision(self):
        """The co-op rules, or None when this is not a co-op map (or every
        Co-op box is unticked - then the normal rules apply as before)."""
        try:
            objectives = self.coop_objectives()
        except Exception:
            objectives = None
        rules_on = (self.coop_minutes_cb.isChecked(), self.coop_rule_cb.isChecked(),
                    self.coop_ai_cb.isChecked())
        if objectives is None or not any(rules_on):
            return None
        minutes_on, objectives_on, ai_on = rules_on
        done, total = objectives
        try:
            ai = self.coop_ai_left()
        except Exception:
            ai = None
        pct = round(100 * ai[0] / ai[1]) if ai else None
        elapsed = (int((time.time() - self._match_start_time) // 60)
                   if self._match_start_time else None)

        facts = [f"{done} of {total} objectives done"]
        if pct is not None:
            facts.append(f"{pct}% AI left")
        if self._current_map:
            self.current_mode_lbl.setText(
                f"Current map: {self._current_map}  ->  Co-op ({', '.join(facts)})")
        if elapsed is not None:
            facts.append(f"{elapsed}m in")
        status = "Status: Co-op - " + ", ".join(facts) + "."
        if self._coop_fired_map == self._current_map:
            return vote_rules.Decision(False, status="Status: Co-op - map vote already run for this mission.")

        notes = []
        if objectives_on:
            want = self.coop_left_spin.value()
            if total >= 2 and done >= 1 and total - done <= want:
                return vote_rules.Decision(
                    True, f"Co-op: {done} of {total} objectives done - {total - done} left", status)
            if total >= 2:
                notes.append(f"when {want} {'is' if want == 1 else 'are'} left")
        if minutes_on and elapsed is not None:
            if elapsed >= self.coop_minutes_spin.value():
                return vote_rules.Decision(
                    True, f"Co-op: {elapsed}m into the mission "
                          f"(rule: {self.coop_minutes_spin.value()}m in)", status)
            notes.append(f"at {self.coop_minutes_spin.value()}m in")
        if ai_on and pct is not None:
            below = self.coop_ai_spin.value()
            if pct >= below:
                self._ai_watch.armed = True
                notes.append(f"when AI left falls below {below}%")
            elif self._ai_watch.armed:
                return vote_rules.Decision(
                    True, f"Co-op: {pct}% AI left (rule: below {below}%)", status)
            else:
                notes.append("AI watch waiting for this mission's counts")
        if notes:
            status += " Vote starts " + " or ".join(notes) + "."
        return vote_rules.Decision(False, status=status)

    def _act_on_auto_decision(self, decision) -> bool:
        """Player gate, join grace, status line and start - the same for
        every rule. True when the vote was started."""
        import time
        enabled = self.enable_cb.isChecked()
        if enabled and manual_mode.quiet():
            enabled = False
            if decision.fire:
                manual_mode.skip("Automatic map vote")
            decision = vote_rules.Decision(
                decision.fire, decision.reason,
                "Status: Manual mode - no automatic vote. Press Start Vote to run one.")
        players = len(self.server.players or ())
        held = vote_rules.hold_for_players(players, self.min_players_spin.value())
        if held is not None:
            # Say WHY nothing is happening - a held vote used to sit on
            # 'Auto-vote pending...' with no clue in the log either.
            self.status_lbl.setText(held)
            if enabled:
                self._join_grace.hold(decision)
            if decision.fire and not self._hold_logged:
                self._hold_logged = True
                self.log(f"Auto-vote held: {held[len('Status: '):]}")
                wire_log(f"[VOTE] auto-start held: {players} players, need {self.min_players_spin.value()}")
            return False

        self._hold_logged = False
        was_waiting = self._join_grace.waiting
        start, wait = self._join_grace.step(decision, time.time())
        if wait is not None:
            # The join that opened the gate is still loading in: give them
            # time to see the map list (Dale 2026-09-26).
            self.status_lbl.setText(
                f"Status: A player just joined - vote starts in {wait}s so they can load in.")
            if not was_waiting:
                self.log(f"Auto-vote: {players} on now - starting in "
                         f"{vote_rules.JOIN_GRACE_SECS}s so they can load in.")
                wire_log(f"[VOTE] join grace: {players} players, vote in {vote_rules.JOIN_GRACE_SECS}s")
            return False

        self.status_lbl.setText(decision.status)
        if enabled and start is not None:
            hand = self._hand_queued
            if hand is not None and hand[0] == (self._current_map or '').casefold():
                # 13 #8: the owner or a mod already picked the next map.
                self.status_lbl.setText(
                    f"Status: {hand[2]} queued {hand[1]} as the next map - "
                    "no automatic vote on this map.")
                if not self._hand_logged:
                    self._hand_logged = True
                    self.log(f"No automatic vote: {hand[2]} queued {hand[1]} as next.")
                return False
            if self.player_vote_running():
                # 13 #16: one vote at a time; this one waits for the players'.
                self.status_lbl.setText(
                    "Status: a players' !vote / !skip is running - the map vote waits.")
                return False
            self.log(f"Auto-vote: {start.reason}")
            wire_log(f"[VOTE] auto-start: {start.reason}")
            return self._start_vote() is not False   # False = could not start
        return False

    def _vote_pool(self):
        """[(MissionEntry, filename)] the vote may offer: one option per file
        name (13 #9: a map listed twice was offered twice and could not win),
        never the map being played (13 #6), never a training map or a file
        name over 31 characters (13 #17: it would crash the server)."""
        rotation = self.missions_tab._rotation_maps
        current = (self._current_map or '').casefold()
        seen, pool = set(), []
        for idx, filename in enumerate(rotation):
            mission = self.missions_tab._mission_entry_at(idx)
            if mission is None:
                continue
            key = filename.casefold()
            if key in seen or (current and key == current):
                continue
            low = filename.lower()
            if low.startswith("00tr") or "training" in low or map_names.too_long(filename):
                continue
            seen.add(key)
            pool.append((mission, filename))
        return pool

    def _vote_time(self):
        """(seconds this vote may run, None) or (None, why it can't run).
        13 #7: a vote longer than the minutes left was dropped at the map
        change; it is now cut to fit. Unknown time (co-op) = the full time."""
        wanted = self.duration_spin.value() * 60
        try:
            minutes = self.missions_tab.minutes_left()
        except Exception:
            minutes = None
        if minutes is None:
            return wanted, None
        seconds = int(minutes) * 60
        if seconds < 60:
            return None, "Too little time left on this map for a vote."
        return max(30, min(wanted, seconds - 15)), None

    @staticmethod
    def _time_words(seconds):
        seconds = int(seconds or 0)
        if seconds % 60 == 0:
            minutes = seconds // 60
            return f"{minutes} min{'s' if minutes != 1 else ''}"
        return f"{seconds} seconds"

    def why_no_vote(self):
        """Why a vote can't start now (one chat-length line), or None.
        A mod's !startvote is announced only when this is None (13 #20)."""
        if self._vote_active:
            return "Vote is already running."
        try:
            if self.player_vote_running():
                return "A players' vote is running - try after it."
        except Exception:
            pass
        if not self.missions_tab._rotation_maps:
            return "No maps in the rotation to vote on."
        if not self._vote_pool():
            return "No other maps in the rotation to vote on."
        _seconds, why = self._vote_time()
        return why

    def _start_vote(self):
        """Start the end-of-match vote. True when it started."""
        import time
        import random
        if self._vote_active:
            return False
        why = self.why_no_vote()
        if why:
            self.log(f"No vote started: {why}")
            return False

        rotation = self.missions_tab._rotation_maps

        # --- FIX: Only blacklist current map if players are present ---
        has_players = len(self.server.players) > 0
        if has_players and self._current_map and self._current_map not in self._recently_played:
            bl_name = self.missions_tab._find_display_name(self._current_map)
            self.log(f"Players present. Blacklisting current map: {bl_name}")
            self._recently_played.append(self._current_map)
            self._save_recently_played()
        elif not has_players:
            self.log("Server empty. Current map not blacklisted.")
        # -------------------------------------------------------------------

        # Pick random maps, excluding recent if possible
        num_choices = self.choices_spin.value()
        every = self._vote_pool()
        recent = {str(n).casefold() for n in self._recently_played}
        pool = [item for item in every if item[1].casefold() not in recent]

        # If pool is too small, just use full rotation (the map being played
        # stays out: 13 #6)
        if len(pool) < num_choices:
            if self._recently_played:
                self.log(f"Fewer than {num_choices} non-blacklisted maps available. Clearing blacklist.")
                self._recently_played.clear()
                self._save_recently_played()
                schedule_once(self, 500, self._update_blacklist_label)
            pool = list(every)

        random.shuffle(pool)
        self._map_choices = pool[:num_choices]

        if not self._map_choices:
            self.log("No vote started: no maps to offer.")
            return False
        # 13 #14: every line counts the maps really offered, not the box.
        count = len(self._map_choices)
        seconds, _why = self._vote_time()
        self._vote_seconds = seconds

        self._vote_active = True
        self._vote_by_hand = manual_mode.acting_by_hand()
        self._vote_stage = 'voting'
        self._vote_start_time = time.time()
        self._votes = {}
        self._last_progress_update = 0

        self.log("Map voting started."
                 + (f" It runs {self._time_words(seconds)} to end before the map does."
                    if seconds and seconds < self.duration_spin.value() * 60 else ""))
        options_text = ", ".join([f"!{i+1}" for i in range(count)])
        self._send_vote_chat(
            f"Map Voting Started! Type {options_text} to vote.",
            "Announce map voting",
        )

        # Send options with delays to avoid truncation
        def send_opt(i):
            if i >= len(self._map_choices):
                return
            _mission, fname = self._map_choices[i]
            display = self.missions_tab._find_display_name(fname)
            # Leave room for the "N: " prefix so the name is trimmed here rather
            # than blindly chopped off the end by send_chat.
            room = CHAT_MAX_LEN - len(f"{i+1}: ")
            if len(display) > room:
                display = display[:room - 3] + "..."
            self._send_vote_chat(
                f"{i+1}: {display}", "Send map vote option"
            )

        # Dynamically queue chat messages for however many choices we have
        vote_id = self._vote_start_time

        def still_this_vote():
            # 13 #7: option lines queued before a cancel must not go out after it.
            return self._vote_active and self._vote_start_time == vote_id

        for i in range(count):
            schedule_once(
                self,
                (i + 1) * 1000,
                lambda idx=i: still_this_vote() and send_opt(idx),
            )

        time_words = self._time_words(seconds)
        schedule_once(
            self,
            (count + 1) * 1000,
            lambda: still_this_vote() and self._send_vote_chat(
                f"Type {options_text}. You have {time_words}!",
                "Send map vote instructions",
            ),
        )
        return True

    def _send_progress_update(self):
        """Send a mid-vote progress update to chat."""
        try:
            counts, _, total = self._tally_votes()
            num_choices = len(self._map_choices) or self.choices_spin.value()
            if total == 0:
                options = ", ".join([f"!{i+1}" for i in range(num_choices)])
                self._send_vote_chat(
                    f"No votes yet! Type {options} to vote.",
                    "Send map vote progress",
                )
            else:
                parts = []
                for i in range(num_choices):
                    parts.append(f"{i+1}:{counts.get(i+1,0)}")
                self._send_vote_chat(
                    f"Votes: {', '.join(parts)} ({total} total)",
                    "Send map vote progress",
                )
        except Exception:
            pass

    def _tally_votes(self):
        """Tally current votes. Returns (counts_dict, winner_opt, total_votes).
        Over the options this vote started with (13 #15: changing the box
        mid-vote threw votes away)."""
        num_choices = len(self._map_choices) or self.choices_spin.value()
        counts = {i:0 for i in range(1, num_choices + 1)}
        for v in self._votes.values():
            if v in counts:
                counts[v] += 1
        winner_opt = 1
        max_v = -1
        for opt, c in counts.items():
            if c > max_v:
                max_v = c
                winner_opt = opt
        total = sum(counts.values())
        return counts, winner_opt, total

    def _end_vote(self):
        wire_log("[VOTE] _end_vote called")
        self._vote_active = False
        self._vote_stage = 'finishing'
        self.status_lbl.setText("Status: Applying vote winner...")

        try:
            if not self._map_choices:
                self._vote_winner_failed("selected mission")
                return

            # Tally
            counts, _, total = self._tally_votes()

            tally_parts = []
            for k in sorted(counts.keys()):
                tally_parts.append(f"{k}={counts[k]}")
            self.log(f"Vote ended. Tally: {', '.join(tally_parts)}")

            # 13 #9 / candidate not on the server: only options still in the
            # server's rotation can win (one removed during the vote is skipped).
            in_rotation = {m.filename.casefold()
                           for m in (getattr(self.server, 'mission_entries', None) or ())}
            gone = [opt for opt in counts
                    if opt - 1 < len(self._map_choices)
                    and in_rotation
                    and self._map_choices[opt - 1][1].casefold() not in in_rotation]
            live = {opt: c for opt, c in counts.items() if opt not in gone}
            if gone:
                self.log("No longer in the rotation, so it can't win: " + ", ".join(
                    self._map_choices[opt - 1][1] for opt in gone))

            if total == 0 or not any(live.values()):
                # 13 #8: no votes (or only for maps gone from the rotation):
                # the rotation carries on as it is, and players are told.
                self._vote_stage = 'done'
                self._vote_done_map = self._current_map
                self.status_lbl.setText("Status: No votes - the rotation continues.")
                why = "0 votes cast" if total == 0 else "the voted maps left the rotation"
                self.log(f"{why}: the next map stays as the rotation has it.")
                self._send_vote_chat("No votes - the rotation continues.",
                                     "Announce map vote with no votes")
                self._save_recently_played()
                return
            import random
            max_v = max(live.values())
            tied_opts = [opt for opt, c in live.items() if c == max_v]
            winner_opt = random.choice(tied_opts)   # a tie: the server's coin flip
            is_draw = len(tied_opts) > 1

            winner_idx = winner_opt - 1
            if winner_idx >= len(self._map_choices):
                winner_idx = 0

            mission, fname = self._map_choices[winner_idx]
            display = self.missions_tab._find_display_name(fname)
            # 13 #9: send the exact row that was offered when it is still
            # there; otherwise the file name (refused if it is listed twice).
            target = fname
            for entry in getattr(self.server, 'mission_entries', None) or ():
                if (entry.queue_index == mission.queue_index
                        and entry.filename.casefold() == fname.casefold()):
                    target = entry
                    break

            mtab = getattr(self, 'missions_tab', None)
            if not mtab and hasattr(self.parent(), 'missions_tab'):
                mtab = self.parent().missions_tab

            if mtab:
                wire_log(f"[VOTE] submit_admin: mission={mission} fname={fname} display={display}")
                # Use fname (string) instead of stale MissionEntry so
                # _resolve_mission looks up the current snapshot.
                submit_admin(
                    self,
                    lambda: self.server.set_next_mission(
                        target, add_if_missing=False
                    ),
                    lambda _result: self._vote_winner_queued(
                        fname, display, total, is_draw, max_v, mtab
                    ),
                    f"Queue voted mission {display}",
                    lambda _message: (
                        wire_log(f"[VOTE] FAILED: {_message}"),
                        self._vote_winner_failed(display, _message)
                    ),
                    automatic=not getattr(self, "_vote_by_hand", False),
                )
            else:
                wire_log("[VOTE] FAILED: missions_tab not found")
                self.log(
                    f"Winner {display} was not queued: mission context unavailable"
                )
                self._vote_winner_failed(display)

        except Exception as e:
            wire_log(f"[VOTE] EXCEPTION: {e}")
            self.log(f"Error ending vote: {e}")
            self._vote_winner_failed("selected mission")

    def _vote_winner_queued(
        self, fname, display, total, is_draw, max_v, missions_tab
    ):
        wire_log(f"[VOTE] SUCCESS: {display} queued")
        self._vote_stage = 'done'
        self._vote_done_map = self._current_map
        self.status_lbl.setText("Status: Vote Complete")
        self.log(f"Winner queued: {display}")

        if total > 0:
            # 13 #19: the map name is trimmed so the line stays one line.
            fit = ModsTab._fit_line
            if is_draw:
                message = fit("Draw! Server coin flip selected: ", display, "")
            else:
                suffix = "s" if max_v != 1 else ""
                message = fit("Vote Complete! ", display,
                              f" wins with {max_v} vote{suffix}!")
            self._send_vote_chat(message, "Announce map vote winner")

        if missions_tab._rotation_maps:
            total_maps = len(missions_tab._rotation_maps)
            pct = self.reset_pool_slider.value() / 100.0
            limit = max(1, int(total_maps * pct))
            if len(self._recently_played) >= limit:
                self.log(
                    f"Recent maps reached {limit} "
                    f"({self.reset_pool_slider.value()}% of {total_maps}). "
                    "Clearing list."
                )
                self._recently_played.clear()

        if total > 0:
            if fname not in self._recently_played:
                self._recently_played.append(fname)
        else:
            self.log(f"0 votes cast. {fname} not added to blacklist.")

        self._save_recently_played()
        schedule_once(self, 500, self._update_blacklist_label)

    def _vote_winner_failed(self, display, message=""):
        self._vote_stage = 'done'
        self._vote_done_map = self._current_map
        self._save_recently_played()
        text = str(message or "")
        # 'confirmation failed' = the read-back itself failed after the OK
        # (link dropped, map change): probably set. 'readback did not
        # confirm' = the list was read and does NOT show it next (Round 2:
        # SETNEXT now checks the <NEXT MISSION> row): really unchanged.
        if "not verified" in text and "did not confirm" not in text:
            # 13 #10: the server said OK but the read-back after it failed (a
            # map change, the link dropping): the map is probably set.
            self.status_lbl.setText("Status: Vote winner sent; the server's list could not be read back")
            self.log(f"{display}: the server took it, but WolfRAT could not read the list back to check.")
            self._send_vote_chat(
                ModsTab._fit_line("Vote over: ", display, " should be next."),
                f"Announce unconfirmed {display}",
            )
            return
        self.status_lbl.setText("Status: Vote failed; map unchanged")
        if text:
            self.log(f"The server did not take {display}: {text}")
        self._send_vote_chat(
            "Vote ended with an error. Map unchanged.",
            f"Announce failure to queue {display}",
        )

    def _another_vote_seen(self):
        """13 #13: another WolfRAT (or admin tool) announced a map vote on
        this server.  Two votes with different maps under the same numbers
        confuse everyone: this copy runs none on this map, and an AUTOMATIC
        vote of its own still running stops quietly."""
        if self._vote_active and self._vote_stage == 'voting':
            if getattr(self, "_vote_by_hand", False):
                return   # the owner started this one here: it runs on
            self._vote_active = False
            self._votes = {}
            self._map_choices = []
        elif self._vote_stage != 'idle':
            return
        self._vote_stage = 'done'
        self.status_lbl.setText("Status: another WolfRAT runs this server's map vote.")
        self.log("Another WolfRAT (or admin tool) started a map vote on this "
                 "server: this copy runs none on this map.")
        wire_log("[VOTE] another copy's vote seen: standing down for this map")

    def on_vote(self, sender, opt):
        """Record one player's vote (!1 .. !5).

        This is the ONLY place a vote is written.  Every feed (raw chat, parsed
        chat, anything added later) must come through here so the "already
        voted" guard is checked once, on one canonical key.  The key is the
        lower-cased name: v2.8.4 and earlier counted every vote twice because
        the Mods tab forwarded ``fmj-badgerlove`` while the raw-chat listener
        recorded ``FMJ-BadgerLove`` - two keys, one player.
        """
        if not self._vote_active:
            return
        sender = (sender or '').strip()
        if not sender or sender.lower() == 'server':
            return
        try:
            opt = int(opt)
        except (TypeError, ValueError):
            return
        if opt < 1 or opt > len(self._map_choices):
            return
        key = sender.lower()
        if key in self._votes:
            return  # already voted
        self._votes[key] = opt
        self.log(f"Vote recorded: {sender} -> {opt}")

    def on_chat(self, chat_messages):
        """Votes from the NEW chat lines (the main window's chat signal).

        Each line arrives once (so a line typed before the vote, or counted
        by an earlier vote, never counts again) with its speaker checked
        against the players on the server (so 'a: !1', a colon in a name or
        the wrapped tail of a long line is nobody's vote).  A vote is a line
        that is exactly the player's name, ':' and !1 .. !5."""
        if not isinstance(chat_messages, list):
            return
        for chat_msg in chat_messages:
            # Never a wrapped tail: a player's long line could carry the
            # words onto its second piece (review-1215 verify N-S5).
            if (isinstance(chat_msg, dict) and not chat_msg.get('own')
                    and not chat_msg.get('speaker')
                    and not chat_msg.get('continued')
                    and not chat_speaker.is_continuation(str(chat_msg.get('text', '')))
                    # Round 2 N2: on a long-chat server the other copy's line
                    # comes back as '<cffff00>Map Voting Started! ...'.
                    and chat_markup.visible(str(chat_msg.get('text', ''))).lstrip()
                    .startswith("Map Voting Started!")):
                self._another_vote_seen()
        if not self._vote_active:
            return
        for chat_msg in chat_messages:
            speaker, said = chat_speaker.speaker_and_said(
                chat_msg, getattr(self.server, 'players', None) or ()
            )
            if not speaker:
                continue
            said = said.strip()
            if len(said) == 2 and said[0] == '!' and said[1] in '12345':
                self.on_vote(speaker, int(said[1]))


class WeaponsTab(QWidget):
    """Weapons Availability Matrix Tab"""

    map_status_signal = pyqtSignal(str)

    def __init__(self, server):
        super().__init__()
        self.server = server
        self.map_weapons = None              # map_weapons.MapWeaponsKeeper, attached by the main window
        self._display_name = lambda filename: filename
        self._map_list = None                # () -> [(map file, display name)], every map the server has
        self._admin_futures = QtAdminDispatcher(
            parent=self, error_sink=self.server._log
        )
        self._weapons_by_row = []
        self._row_groups = []
        self._loading = False
        # Clicking a saved map in Map Weapons shows ITS weapons in the grid, and
        # clicks then change that rule (Dale 2026-11-16: the grid only ever showed
        # the server, so a saved map could not be seen or changed).
        self._live_weapons = []              # the server's list, kept while a rule is shown
        self._rule_view = None               # match of the rule the grid shows, None = the server
        self._loaded_map = None              # () -> map the server has loaded (memory), or None
        self._read_at = None                 # 07 A4: when the server's list was last read
        self._connected_view = True
        self._build_ui()
        # 07 A4: the grid says 'the server now', so the list is read again
        # every 45 s while this tab is on screen (changes from the console,
        # another admin tool or the server's own console used to never show).
        self._reread_timer = QTimer(self)
        self._reread_timer.timeout.connect(self._reread_weapons)
        self._reread_timer.start(45000)

    def _reread_weapons(self):
        if not self.isVisible() or not getattr(self.server, "is_connected", False):
            return
        try:
            self.server.refresh_weapons(quiet=True)
        except Exception:
            pass   # disconnected meanwhile: the next read tries again

    def set_connected(self, connected):
        """07 A4: grey the grid and say so while the link is down."""
        self._connected_view = bool(connected)
        self.weapon_table.setEnabled(self._connected_view)
        self._refresh_grid_source()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.addWidget(self._build_map_weapons())

        weapon_group = QGroupBox("Weapons Availability")
        self.weapon_group = weapon_group
        weapon_layout = QVBoxLayout()

        override_row = QHBoxLayout()
        override_row.addWidget(QLabel("Set All:"))

        all_yes_btn = SatisfyingButton("Yes")
        all_yes_btn.setToolTip("Make every weapon available")
        all_yes_btn.clicked.connect(
            lambda: self._set_all_weapons(WeaponMode.ALWAYS)
        )
        override_row.addWidget(all_yes_btn)

        all_armory_btn = SatisfyingButton("Armory")
        all_armory_btn.setToolTip("Make every weapon armory-only")
        all_armory_btn.clicked.connect(
            lambda: self._set_all_weapons(WeaponMode.ARMORY)
        )
        override_row.addWidget(all_armory_btn)

        all_no_btn = SatisfyingButton("No")
        all_no_btn.setToolTip("Disable every weapon")
        all_no_btn.clicked.connect(
            lambda: self._set_all_weapons(WeaponMode.NEVER)
        )
        override_row.addWidget(all_no_btn)

        override_row.addStretch()
        weapon_layout.addLayout(override_row)

        update_list_btn = SatisfyingButton("Update List from Server")
        update_list_btn.setToolTip("Refresh weapons list from server")
        update_list_btn.clicked.connect(lambda: when_connected(
            self.server, self.server.refresh_weapons, update_list_btn, "Update List from Server"))
        weapon_layout.addWidget(update_list_btn)


        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("Search:"))
        self.weapon_search = QLineEdit()
        self.weapon_search.setPlaceholderText("Type part of a weapon name, e.g. m4, sniper, 357, grenade")
        self.weapon_search.setClearButtonEnabled(True)
        self.weapon_search.textChanged.connect(self._apply_weapon_filter)
        search_row.addWidget(self.weapon_search)
        weapon_layout.addLayout(search_row)

        view_row = QHBoxLayout()
        self.grid_source_label = QLabel()
        self.grid_source_label.setWordWrap(True)
        view_row.addWidget(self.grid_source_label, 1)
        self.show_server_btn = SatisfyingButton("Show the server's weapons")
        self.show_server_btn.setToolTip("Stop showing the saved map and show the weapons the server has now")
        self.show_server_btn.clicked.connect(self._show_server_weapons)
        view_row.addWidget(self.show_server_btn)
        weapon_layout.addLayout(view_row)

        self.weapon_table = QTableWidget()
        self.weapon_table.setColumnCount(4)
        self.weapon_table.setHorizontalHeaderLabels(["Weapon", "Y", "A", "N"])
        self.weapon_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.weapon_table.setColumnWidth(1, 60)
        self.weapon_table.setColumnWidth(2, 60)
        self.weapon_table.setColumnWidth(3, 60)
        self.weapon_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.weapon_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        weapon_layout.addWidget(self.weapon_table)

        weapon_group.setLayout(weapon_layout)
        layout.addWidget(weapon_group)
        self._refresh_grid_source()

    # ------------------------------------------------------------- map weapons
    def _build_map_weapons(self):
        box = QGroupBox("Map Weapons")
        box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        col = QVBoxLayout(box)
        self.map_enabled_cb = QCheckBox("Set the weapons for each map when it loads")
        self.map_enabled_cb.setToolTip(
            "When the server goes to a new map, WolfRAT sends that map's saved weapons\n"
            "before it loads (WolfRAT's own switches always; a map that ends by itself\n"
            "only when WolfRAT runs on the server's PC - otherwise a few seconds after\n"
            "the load). Players already holding a weapon keep it until they die.\n\n"
            "While this is ticked it overrides the server's own (game.cfg) weapon\n"
            "settings on every map; pick 'My saved default weapons' below to keep\n"
            "your normal list on maps without a rule.")
        self.map_enabled_cb.toggled.connect(self._on_map_enabled)
        col.addWidget(self.map_enabled_cb)

        row = QHBoxLayout()
        row.addWidget(QLabel("Maps without a rule:"))
        self.map_no_rule_combo = QComboBox()
        for key, label in map_weapons.NO_RULE_LABELS.items():
            self.map_no_rule_combo.addItem(label, key)
        self.map_no_rule_combo.setToolTip(
            "Every weapon Yes: maps without a rule get every weapon.\n"
            "Keep the last map's weapons: nothing is sent (the game keeps the last\n"
            "map's list - it does not reset at a map change).\n"
            "My saved default weapons: the list saved with 'Save as default'.")
        self.map_no_rule_combo.currentIndexChanged.connect(self._on_map_no_rule)
        row.addWidget(self.map_no_rule_combo)
        default_btn = SatisfyingButton("Save as default")
        default_btn.setToolTip(
            "Save the weapons the server has now as your default for maps without\n"
            "a rule (e.g. your game.cfg list), used with 'My saved default weapons'.")
        default_btn.clicked.connect(self._save_default_weapons)
        row.addWidget(default_btn)
        row.addStretch()
        col.addLayout(row)

        self.map_rules_table = QTableWidget()
        self.map_rules_table.setColumnCount(3)
        self.map_rules_table.setHorizontalHeaderLabels(["Map", "Weapons", "Saved"])
        self.map_rules_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.map_rules_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.map_rules_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.map_rules_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.map_rules_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.map_rules_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.map_rules_table.setMaximumHeight(130)
        self.map_rules_table.setToolTip("Click a map to see and change its saved weapons below")
        self.map_rules_table.itemSelectionChanged.connect(self._on_rule_selected)
        col.addWidget(self.map_rules_table)

        buttons = QHBoxLayout()
        save_btn = SatisfyingButton("Save for this map")
        save_btn.setToolTip("Set the weapons below the way this map should have them, then click this:\n"
                            "the current map gets those weapons every time it loads.")
        save_btn.clicked.connect(self._save_map_rule)
        buttons.addWidget(save_btn)
        copy_btn = SatisfyingButton("Copy rule to maps...")
        copy_btn.setToolTip("Give other maps the same weapons as a saved rule\n"
                            "(they do not need to be playing). Select a rule first, or it\n"
                            "starts with the current map's.")
        copy_btn.clicked.connect(self._copy_map_rule)
        buttons.addWidget(copy_btn)
        remove_btn = SatisfyingButton("Remove rule")
        remove_btn.setToolTip("Delete the highlighted map's rule")
        remove_btn.clicked.connect(self._remove_map_rule)
        buttons.addWidget(remove_btn)
        apply_btn = SatisfyingButton("Apply now")
        apply_btn.setToolTip("Send the current map's weapons now (undoes any hand changes on this map)")
        apply_btn.clicked.connect(self._apply_map_rule_now)
        buttons.addWidget(apply_btn)
        buttons.addStretch()
        col.addLayout(buttons)

        self.map_current_label = QLabel("Current map: not connected")
        self.map_current_label.setWordWrap(True)
        col.addWidget(self.map_current_label)
        self.map_status_label = QLabel("Last: not run yet")
        self.map_status_label.setWordWrap(True)
        self.map_status_label.setStyleSheet("color: #c8c8c8;")
        col.addWidget(self.map_status_label)
        self.map_status_signal.connect(lambda text: self.map_status_label.setText(f"Last: {text}"))
        return box

    def attach_map_weapons(self, keeper, display_name=None, map_list=None, loaded_map=None):
        self.map_weapons = keeper
        if display_name is not None:
            self._display_name = display_name
        self._map_list = map_list
        self._loaded_map = loaded_map
        self.map_enabled_cb.blockSignals(True)
        self.map_enabled_cb.setChecked(keeper.config.enabled)
        self.map_enabled_cb.blockSignals(False)
        index = self.map_no_rule_combo.findData(keeper.config.no_rule)
        self.map_no_rule_combo.blockSignals(True)
        self.map_no_rule_combo.setCurrentIndex(max(index, 0))
        self.map_no_rule_combo.blockSignals(False)
        self._refresh_map_rules()

    def _refresh_map_rules(self):
        """Rebuild the rules list, keeping the rule the grid shows selected."""
        keeper = self.map_weapons
        rules = keeper.config.rules if keeper else []
        table = self.map_rules_table
        viewed = map_weapons.map_key(self._rule_view) if self._rule_view else None
        keep = None
        table.blockSignals(True)
        table.setRowCount(0)
        try:
            known = [name for name, _label in (self._map_list() if self._map_list else [])]
        except Exception:
            known = []
        for i, rule in enumerate(rules):
            table.insertRow(i)
            shown = rule.match if not rule.label else f"{rule.label}  ({rule.match})"
            item = QTableWidgetItem(shown)
            if known and not map_weapons.rule_matches_a_map(rule, known):
                # 05 B4 / 07: a renamed map (or an old partial rule such as
                # 'western') matches no map file now: say so.
                item.setText(f"{shown}  - no map with this file name on the server")
                item.setForeground(QColor("#ff8060"))
                item.setToolTip("Rules match the exact map file name. Copy this rule to the "
                                "map's new name, then remove it.")
            table.setItem(i, 0, item)
            table.setItem(i, 1, QTableWidgetItem(rule.summary()))
            table.setItem(i, 2, QTableWidgetItem(rule.saved))
            if viewed and map_weapons.map_key(rule.match) == viewed:
                keep = i
        if keep is not None:
            table.selectRow(keep)
        table.blockSignals(False)
        if self._rule_view is not None and keep is None:
            self._rule_view = None                   # its rule was removed: back to the server
            self._render_weapons(self._live_weapons)
        self._refresh_grid_source()
        self._refresh_map_current()

    # ---- the grid shows a saved map's rule -------------------------------------
    def _viewed_rule(self):
        keeper = self.map_weapons
        if keeper is None or self._rule_view is None:
            return None
        key = map_weapons.map_key(self._rule_view)
        for rule in keeper.config.rules:
            if map_weapons.map_key(rule.match) == key:
                return rule
        return None

    def _rule_entries(self, rule):
        """The rule as grid rows: the server's weapons (so the rows and ADMDEF numbers
        match), each with the rule's mode.  Without a server list, the rule's own names."""
        import dataclasses
        from wolfrat.admin_commands import WeaponEntry
        live = list(self._live_weapons or getattr(self.server, "weapon_entries", None) or ())
        if live:
            return [dataclasses.replace(entry, mode=rule.mode_for(entry.name)) for entry in live]
        return [WeaponEntry(-1 - i, name, WeaponMode(word)) for i, (name, word) in enumerate(rule.weapons.items())]

    def _rule_is_live(self, rule):
        """True when this rule is the one for the map being played (and Map Weapons is on)."""
        keeper = self.map_weapons
        if keeper is None or not keeper.config.enabled or not keeper.current_map:
            return False
        return map_weapons.rule_for(keeper.current_map, keeper.config.rules) is rule

    def _on_rule_selected(self):
        keeper = self.map_weapons
        rows = self.map_rules_table.selectionModel().selectedRows()
        row = rows[0].row() if rows else -1
        if keeper is None or not 0 <= row < len(keeper.config.rules):
            if self._rule_view is not None:
                self._rule_view = None
                self._render_weapons(self._live_weapons)
            self._refresh_grid_source()
            return
        rule = keeper.config.rules[row]
        self._rule_view = rule.match
        self._render_weapons(self._rule_entries(rule))
        self._refresh_grid_source()

    def _show_server_weapons(self):
        self.map_rules_table.clearSelection()
        if self._rule_view is not None:              # nothing was selected to clear
            self._rule_view = None
            self._render_weapons(self._live_weapons)
        self._refresh_grid_source()

    def _refresh_grid_source(self):
        rule = self._viewed_rule()
        if rule is None:
            # 07 A4: when it was read, and greyed when not connected.
            if not getattr(self, "_connected_view", True):
                self.weapon_group.setTitle("Weapons Availability - not connected")
                when = (f" (read at {self._read_at})" if getattr(self, "_read_at", None) else "")
                self.grid_source_label.setText(
                    f"Not connected: this is the server's list as last read{when}.")
                self.show_server_btn.setVisible(False)
                return
            read = getattr(self, "_read_at", None)
            self.weapon_group.setTitle("Weapons Availability - the server"
                                       + (f" (read at {read})" if read else ""))
            self.grid_source_label.setText(
                "Showing the weapons the server had when WolfRAT last read them (every "
                "45 s, and after every change). Changes go straight to the server. "
                "Click a map in Map Weapons above to see or change its saved weapons.")
            self.show_server_btn.setVisible(False)
            return
        name = rule.label or rule.match
        self.weapon_group.setTitle(f"Weapons Availability - saved for {name}")
        if self._rule_is_live(rule):
            where = "saved to this map and sent to the server too (it is the map being played)."
        else:
            where = "saved to this map and used the next time it loads."
        self.grid_source_label.setText(
            f"Showing the saved weapons for {name} ({rule.summary()}). Changes are {where}")
        self.show_server_btn.setVisible(True)

    def _edit_rule(self, rule, changes, single=None, all_mode=None):
        """Change a saved rule from the grid: save it, and send it to the server
        when it is the rule for the map being played."""
        keeper = self.map_weapons
        weapons = {name: word for name, word in rule.weapons.items()
                   if name.lower() not in {changed.lower() for changed in changes}}
        weapons.update({name: mode.value for name, mode in changes.items()})
        rule.weapons = weapons                       # one swap: the keeper's thread may be reading it
        rule.saved = time.strftime("%Y-%m-%d %H:%M")
        keeper.save()
        name = rule.label or rule.match
        if all_mode is not None:
            what = f"every weapon {map_weapons.MODE_WORD[all_mode]}"
        else:
            what = f"{single.name} {map_weapons.MODE_WORD[changes[single.name]]}"
        self.server._log(f"[MAP WEAPONS] rule '{rule.match}': {what} (saved)")
        sent = ""
        if self._rule_is_live(rule) and all_mode is not None:
            sent = ", sent to the server too"
            submit_admin(
                self,
                lambda: self.server.set_all_weapons(all_mode),
                lambda _result: self.server.refresh_weapons(),
                f"Map Weapons: {name} {what}",
                lambda _message: self.server.refresh_weapons(),
            )
        elif self._rule_is_live(rule) and single.admdef_id >= 0:
            sent = ", sent to the server too"
            mode = changes[single.name]
            submit_admin(
                self,
                lambda: self.server.set_weapon(single.admdef_id, mode),
                lambda _result: self.server.refresh_weapons(),
                f"Map Weapons: {name} {what}",
                lambda _message: self.server.refresh_weapons(),
            )
        self.map_status_label.setText(f"Last: {name}: {what} - saved{sent}")
        self._refresh_map_rules()                    # the Weapons column; keeps the selection

    def _refresh_map_current(self):
        keeper = self.map_weapons
        current = keeper.current_map if keeper else None
        if not current:
            self.map_current_label.setText("Current map: not known yet")
            return
        rule = map_weapons.rule_for(current, keeper.config.rules)
        if rule is not None:
            what = f"rule '{rule.match}' ({rule.summary()})"
        else:
            what = "no rule: " + map_weapons.NO_RULE_LABELS[keeper.config.no_rule].lower()
            if keeper.config.no_rule == map_weapons.NO_RULE_DEFAULT and not keeper.config.default:
                what += " (none saved yet: every weapon Yes)"
        state = "" if keeper.config.enabled else "  [off]"
        self.map_current_label.setText(f"Current map: {self._display_name(current)}  ->  {what}{state}")

    def on_missions_updated(self, missions):
        if self.map_weapons is None:
            return
        # The map the server really has loaded (memory, same PC) first: the admin
        # list only tags <CURRENT MISSION> when that map is in the rotation.
        current = None
        if self._loaded_map is not None:
            try:
                current = self._loaded_map()
            except Exception:  # noqa: BLE001 - fall back to the admin list
                current = None
        current = current or map_weapons.current_map_from_missions(missions)
        before = self.map_weapons.current_map
        self.map_weapons.on_next(map_weapons.next_map_from_missions(missions))
        self.map_weapons.on_map(current, map_weapons.current_half(missions))
        if current and current != before:
            self._refresh_map_current()
            self._refresh_grid_source()

    def _offer_all_yes(self, why, reason):
        """07 A1: Map Weapons turned off / 'keep the last map's weapons' /
        the playing map's rule removed: the server keeps its restricted list on
        every map after this (the game does not reset it at a map change:
        Game_ApplySessionSettingsToGlobals @0x551500 only on a session's
        first map, Kong.c L315733; vault Development/Map Weapons.md). Ask."""
        if self.map_weapons is None:
            return
        entries = list(getattr(self.server, "weapon_entries", None) or ())
        limited = [e for e in entries if e.mode is not WeaponMode.ALWAYS]
        if entries and not limited:
            return                                   # every weapon is Yes already
        if not getattr(self.server, "is_connected", False):
            self.map_status_label.setText(
                "Last: not connected - the server keeps the weapons it has now.")
            return
        count = f"{len(limited)} weapon(s) are not Yes" if entries else "it may still have a map's restricted list"
        answer = QMessageBox.question(
            self, "Map Weapons",
            f"{why}\n\nThe server keeps the weapons it has now ({count}) on every map "
            "after this: the game does not reset them at a map change.\n\n"
            "Put every weapon back to Yes now?")
        if answer == QMessageBox.StandardButton.Yes:
            self.map_weapons.all_yes_now(reason)
            self.server._log(f"[MAP WEAPONS] every weapon back to Yes ({reason})")
        else:
            self.map_status_label.setText("Last: the server keeps the weapons it has now.")

    def _on_map_enabled(self, checked):
        if self.map_weapons is not None:
            self.map_weapons.set_enabled(checked)
            self.server._log(f"[MAP WEAPONS] {'on' if checked else 'off'}")
            self._refresh_map_current()
            if not checked:
                self._offer_all_yes("Map Weapons is off now.", "Map Weapons turned off")

    def _on_map_no_rule(self, _index):
        if self.map_weapons is not None:
            choice = self.map_no_rule_combo.currentData()
            self.map_weapons.set_no_rule(choice)
            self._refresh_map_current()
            keeper = self.map_weapons
            if (choice == map_weapons.NO_RULE_LEAVE and keeper.config.enabled
                    and map_weapons.rule_for(keeper.current_map, keeper.config.rules) is None):
                self._offer_all_yes("Maps without a rule now keep the last map's weapons.",
                                    "maps without a rule keep the last list")

    def _save_default_weapons(self):
        """07 A7: the server's list now = the default for maps without a rule."""
        keeper = self.map_weapons
        entries = list(getattr(self.server, "weapon_entries", None) or ())
        if keeper is None or not entries:
            QMessageBox.information(self, "Map Weapons",
                                    "Connect to the server first: WolfRAT needs its weapon list.")
            return
        count = keeper.save_default(entries)
        index = self.map_no_rule_combo.findData(map_weapons.NO_RULE_DEFAULT)
        if index >= 0:
            self.map_no_rule_combo.setCurrentIndex(index)
        self.server._log(f"[MAP WEAPONS] saved the server's {count} weapons as the default for maps without a rule")
        self.map_status_label.setText(
            f"Last: saved the server's weapons as your default for maps without a rule")
        self._refresh_map_current()

    def _busy_switching(self, title):
        """07 A10: between a round's end and the next load the server already
        has the NEXT map's weapons; Save / Apply would mix the two maps."""
        keeper = self.map_weapons
        upcoming = keeper.preparing_next() if keeper is not None else None
        if upcoming is None:
            return False
        QMessageBox.information(
            self, title,
            f"The round has ended and the weapons for the next map "
            f"({self._display_name(upcoming)}) are already on the server. "
            "Wait until it has loaded, then try again.")
        return True

    def _picked_rule_row(self):
        """The highlighted rule's row, or -1 (07 A13: currentRow() acted on a
        rule that was no longer highlighted)."""
        rows = self.map_rules_table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _save_map_rule(self):
        keeper = self.map_weapons
        if keeper is None:
            return
        if self._busy_switching("Save for this map"):
            return
        self._show_server_weapons()                  # it saves the server's weapons: show those
        current = keeper.current_map
        entries = list(self.server.weapon_entries)
        if not current or not entries:
            QMessageBox.information(self, "Map Weapons",
                                    "Connect to the server first: WolfRAT needs the current map "
                                    "and its weapon list.")
            return
        existing = map_weapons.rule_for(current, keeper.config.rules)
        match = existing.match if existing is not None else current   # exact names only now
        rule = keeper.save_rule(current, entries, label=self._display_name(current), match=match)
        self.server._log(f"[MAP WEAPONS] saved rule '{rule.match}': {rule.summary()}")
        self.map_status_label.setText(
            f"Last: saved the weapons for {self._display_name(current)} ({rule.summary()})")
        self._refresh_map_rules()

    def _copy_map_rule(self):
        keeper = self.map_weapons
        if keeper is None:
            return
        if not keeper.config.rules:
            QMessageBox.information(self, "Map Weapons",
                                    "No saved rule to copy yet: play a map, set its weapons, "
                                    "then click 'Save for this map'.")
            return
        from wolfrat.map_weapons_copy_dialog import CopyRuleDialog
        row = self._picked_rule_row()
        if 0 <= row < len(keeper.config.rules):
            source = keeper.config.rules[row]
        else:
            source = map_weapons.rule_for(keeper.current_map, keeper.config.rules)
        try:
            maps = list(self._map_list()) if self._map_list else []
        except Exception:
            maps = []
        dialog = CopyRuleDialog(keeper, maps, source=source, display_name=self._display_name, parent=self)
        dialog.exec()
        for rule in dialog.made:
            self.server._log(f"[MAP WEAPONS] copied rule to '{rule.match}': {rule.summary()}")
        if dialog.made:
            self.map_status_label.setText(f"Last: copied a rule to {len(dialog.made)} map(s)")
            self._refresh_map_rules()

    def _remove_map_rule(self):
        keeper = self.map_weapons
        row = self._picked_rule_row()
        if keeper is None or row < 0 or row >= len(keeper.config.rules):
            return
        rule = keeper.config.rules[row]
        answer = QMessageBox.question(self, "Map Weapons", f"Remove the weapons rule for '{rule.match}'?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        playing = self._rule_is_live(rule)
        keeper.remove_rule(rule.match)
        self.server._log(f"[MAP WEAPONS] removed rule '{rule.match}'")
        self._refresh_map_rules()
        if playing and keeper.config.no_rule == map_weapons.NO_RULE_LEAVE:
            self._offer_all_yes("The rule for the map being played is removed.",
                                "the playing map's rule removed")
        elif playing:
            keeper.apply_now()   # the map now gets 'maps without a rule'

    def _apply_map_rule_now(self):
        if self.map_weapons is not None:
            if self._busy_switching("Apply now"):
                return
            self.map_weapons.apply_now()

    def _note_manual_weapon_change(self):
        if self.map_weapons is not None:
            self.map_weapons.note_manual_change()

    # Words a search can use beside the weapon's own name.
    # Whole names after "WPN_" (so "m24" does not catch the M249).
    _WEAPON_SEARCH_WORDS = {
        "sniper": ("dragunov", "l115a", "sr25", "m21", "m24", "barret", "m14_aimpoint"),
        "pistol": ("colt45", "m9beretta", "357", "mk23", "glock17"),
        "shotgun": ("remmingtonsg",),
        "machine gun": ("pkm", "rpk", "m249saw", "m60", "mag58"),
    }

    def _weapon_matches(self, weapon, text):
        text = text.strip().lower()
        if not text:
            return True
        name = weapon.name.lower()
        if text in name or text.replace(" ", "") in name.replace("_", ""):
            return True
        for word, parts in self._WEAPON_SEARCH_WORDS.items():
            if word.startswith(text) or text.startswith(word):
                if name.removeprefix("wpn_") in parts:
                    return True
        return False

    def _apply_weapon_filter(self, *_):
        text = self.weapon_search.text()
        for row, weapon in enumerate(self._weapons_by_row):
            self.weapon_table.setRowHidden(row, not self._weapon_matches(weapon, text))

    def update_weapons(self, weapons):
        """The authoritative ADMDEF list returned by retail.  Shown unless the grid
        is showing a saved map's rule (then it only keeps the rows in step)."""
        self._live_weapons = list(weapons)
        self._read_at = time.strftime("%H:%M:%S")
        rule = self._viewed_rule()
        self._render_weapons(self._live_weapons if rule is None else self._rule_entries(rule))
        self._refresh_grid_source()

    def _render_weapons(self, weapons):
        weapons = list(weapons)
        same_rows = (
            self.weapon_table.rowCount() == len(weapons)
            and len(getattr(self, "_row_groups", ())) == len(weapons)
            and [(w.admdef_id, w.name) for w in weapons]
            == [(w.admdef_id, w.name) for w in self._weapons_by_row]
        )
        if same_rows:
            # Same weapons: move the ticks only, so the list stays where the admin scrolled it.
            self._loading = True
            self._weapons_by_row = weapons
            column = {WeaponMode.ALWAYS: 1, WeaponMode.ARMORY: 2, WeaponMode.NEVER: 3}
            for group, weapon in zip(self._row_groups, weapons):
                button = group.button(column[weapon.mode])
                if button is not None and not button.isChecked():
                    button.setChecked(True)
            self._loading = False
            return
        scroll = self.weapon_table.verticalScrollBar().value()
        self._loading = True
        self._weapons_by_row = weapons
        self._row_groups = []
        self.weapon_table.setRowCount(0)
        for i, weapon in enumerate(self._weapons_by_row):
            self.weapon_table.insertRow(i)

            w_item = QTableWidgetItem(
                f"{weapon.name}  [ADMDEF {weapon.admdef_id}]" if weapon.admdef_id >= 0 else weapon.name
            )
            self.weapon_table.setItem(i, 0, w_item)

            bg_group = QButtonGroup(self)
            bg_group.setExclusive(True)
            self._row_groups.append(bg_group)

            for col in range(1, 4):
                cb = QRadioButton()
                cb.setStyleSheet("margin-left: 10px;")
                mode = {
                    1: WeaponMode.ALWAYS,
                    2: WeaponMode.ARMORY,
                    3: WeaponMode.NEVER,
                }[col]
                cb.setChecked(weapon.mode is mode)
                bg_group.addButton(cb, col)

                widget = QWidget()
                cell_layout = QHBoxLayout(widget)
                cell_layout.addWidget(cb)
                cell_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
                cell_layout.setContentsMargins(0, 0, 0, 0)

                self.weapon_table.setCellWidget(i, col, widget)

                cb.toggled.connect(lambda checked, r=i, c=col: self._on_weapon_toggled(checked, r, c))
        self._loading = False
        self._apply_weapon_filter()
        self.weapon_table.verticalScrollBar().setValue(scroll)

    def _on_weapon_toggled(self, checked, row, col):
        if self._loading or not checked or row >= len(self._weapons_by_row):
            return
        mode = {
            1: WeaponMode.ALWAYS,
            2: WeaponMode.ARMORY,
            3: WeaponMode.NEVER,
        }[col]
        weapon = self._weapons_by_row[row]
        rule = self._viewed_rule()
        if rule is not None:
            self._edit_rule(rule, {weapon.name: mode}, single=weapon)
            return
        def done(_result):
            # 07 A12: marked as a hand change only once the server took it.
            self._note_manual_weapon_change()
            self.server._log(f"ADMDEF {weapon.admdef_id} is now {mode.value}")

        submit_admin(
            self,
            lambda: self.server.set_weapon(weapon.admdef_id, mode),
            done,
            f"Change weapon ADMDEF {weapon.admdef_id}",
            lambda _message: when_connected(self.server, self.server.refresh_weapons),
        )

    def _set_all_weapons(self, mode):
        rule = self._viewed_rule()
        if rule is not None:
            self._edit_rule(rule, {w.name: mode for w in self._weapons_by_row}, all_mode=mode)
            self._render_weapons(self._rule_entries(rule))
            return
        def done(_result):
            self._note_manual_weapon_change()   # 07 A12: only once the server took it
            self.server._log(f"Every weapon is now {mode.value}")

        submit_admin(
            self,
            lambda: self.server.set_all_weapons(mode),
            done,
            "Change every weapon",
            lambda _message: when_connected(self.server, self.server.refresh_weapons),
        )


class WebAdminTab(QWidget):
    """Web Admin settings tab - configure the embedded web server for mobile access."""

    _web_start_finished_signal = pyqtSignal(object)
    # From the web server's thread: a device signed in / out or was used.
    _devices_changed_signal = pyqtSignal()
    # From the web server's thread: (device id, name) used the pairing code.
    _paired_signal = pyqtSignal(str, str)

    def __init__(
        self,
        web_server,
        runtime: DesktopRuntime | None = None,
    ):
        super().__init__()
        self.ws = web_server
        self.runtime = runtime or DesktopRuntime.production()
        self._config_path = self._get_config_path()
        self._loading = True
        self._internet_key_added = False
        self._config = self._load_config()
        self._pending_web_start = None
        self._web_start_is_autostart = False
        self._web_autostart_retries = 0
        self._pair_dialog = None
        self._device_rows = {}
        self._web_start_finished_signal.connect(
            self._web_start_completed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._devices_changed_signal.connect(
            self._on_devices_changed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._paired_signal.connect(
            self._on_paired,
            Qt.ConnectionType.QueuedConnection,
        )
        self._build_ui()
        self._apply_config()
        # Keeps "last used 3m ago" current in the device list.
        self._devices_timer = QTimer(self)
        self._devices_timer.timeout.connect(self._refresh_devices)
        self._devices_timer.start(30_000)

    def _get_config_path(self):
        return str(self.runtime.path("wolfrat_web.json"))

    _WEB_LABEL = "Web Admin settings and paired phones (wolfrat_web.json)"

    def _load_config(self):
        # safe_store + one check per value (review-1215 15-web-admin 8,
        # 17-core pattern 1): a damaged file is kept aside and the owner told
        # (paired phones can be read back from the kept copy); a wrong value
        # falls back to its own default instead of stopping the tab.
        cfg = safe_store.load_data(self._config_path, label=self._WEB_LABEL)
        label = self._WEB_LABEL
        pick = safe_store.pick
        for key, default, kind, lo, hi in (('web_enabled', False, bool, None, None),
                                           ('web_port', 8070, int, 1024, 65535),
                                           ('web_username', 'admin', str, None, None),
                                           ('web_token', '', str, None, None),
                                           ('web_allow_internet', False, bool, None, None),
                                           ('web_behind_proxy', False, bool, None, None),
                                           ('web_phone_address', '', str, None, None),
                                           ('devices', [], list, None, None)):
            if key in cfg:
                cfg[key] = pick(cfg, key, default, kind, lo=lo, hi=hi, label=label)
        if 'web_allow_internet' not in cfg:
            # New installs: this network only. An install that already had
            # Web Admin on keeps taking phones from the internet after the update.
            cfg['web_allow_internet'] = bool(cfg.get('web_enabled', False))
            self._internet_key_added = True
        return cfg

    def _save_config(self):
        """Write wolfrat_web.json (Qt thread only; the web server's changes are
        queued here), through safe_store (temp file + swap, .bak kept)."""
        try:
            cfg = {
                'web_enabled': self.enable_cb.isChecked(),
                'web_port': self.port_spin.value(),
                'web_username': self.user_input.text().strip() or 'admin',
                'web_token': self._config.get('web_token', ''),
                'web_allow_internet': self.internet_cb.isChecked(),
                'web_behind_proxy': self.proxy_cb.isChecked(),
                # One record per phone: its name, last use, the SHA-256 of its
                # key (never the key) and its notification subscription.
                'devices': self.ws.devices_for_config(),
            }
            address = self.ws.internet_address
            if address:
                cfg['web_internet_address'] = address
            phone_address = self.ws.phone_address    # the box's text once it checked out
            if phone_address:
                cfg['web_phone_address'] = phone_address
            # notify_first_joins, and web_push_vapid once it is made.
            cfg.update(self.ws.push_config())
        except Exception as error:
            wire_log(f"WEB: could not save {self._config_path}: {error}")
            return
        if safe_store.save(self._config_path, cfg, label=self._WEB_LABEL):
            self._config = cfg

    def _apply_config(self):
        """Apply loaded config to UI widgets and start server if enabled."""
        self._loading = True
        self.enable_cb.setChecked(self._config.get('web_enabled', False))
        self.port_spin.setValue(self._config.get('web_port', 8070))
        self.user_input.setText(self._config.get('web_username', 'admin'))
        allow_internet = bool(self._config.get('web_allow_internet', False))
        self.internet_cb.setChecked(allow_internet)
        behind_proxy = bool(self._config.get('web_behind_proxy', False))
        self.proxy_cb.setChecked(behind_proxy)
        phone_address = self._config.get('web_phone_address', '')
        phone_address = phone_address.strip() if isinstance(phone_address, str) else ''
        self.phone_address_input.setText(phone_address)
        token = self._config.get('web_token', '')
        self.token_display.setText(token)
        self._loading = False
        # Apply auth to web server
        self.ws.set_auth(self._config.get('web_username', 'admin'), token or None)
        self.ws.load_devices(self._config.get('devices', []))
        self.ws.load_internet_address(self._config.get('web_internet_address'))
        self.ws.load_push_config(self._config)
        self.ws.phone_address = phone_address
        self.ws.allow_internet = allow_internet
        self.ws.behind_proxy = behind_proxy
        # The web server calls these on its own thread; the signals bring
        # them here (saving and the device list are Qt-thread work).
        self.ws.on_devices_changed = self._devices_changed_signal.emit
        self.ws.on_paired = self._paired_signal.emit
        if not token:
            token = generate_token()
            self._config['web_token'] = token
            self.token_display.setText(token)
            self.ws.set_auth(self._config.get('web_username', 'admin'), token)
            self._save_config()
        elif self._internet_key_added:
            self._save_config()
        self._internet_key_added = False
        self._update_internet_hint()
        self._refresh_devices()
        # Update status bar LED
        parent = self.window()
        if hasattr(parent, 'update_web_led'):
            parent.update_web_led(self.ws.is_running)

    def start_configured_server(self):
        """Start the persisted listener after the desktop lifecycle begins."""

        if not self._config.get("web_enabled", False):
            return
        self.ws.port = self._config.get("web_port", 8070)
        self._web_autostart_retries = 3
        self._observe_web_start(self.ws.start(), autostart=True)

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(12)

        # Title
        title = QLabel("Web Admin")
        title.setStyleSheet("font-size: 16pt; font-weight: bold; color: #e8c840;")
        layout.addWidget(title)

        desc = QLabel("Enable a mobile-friendly web interface for remote server administration.")
        desc.setStyleSheet("color: #888; font-size: 10pt;")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        # Warning (15-web-admin 21: says what the internet tick changes)
        self.warning_label = QLabel("")
        self.warning_label.setStyleSheet("color: #ff8040; font-size: 10pt; padding: 8px; background: #1a1000; border-radius: 6px;")
        self.warning_label.setWordWrap(True)
        layout.addWidget(self.warning_label)

        # Enable toggle
        self.enable_cb = QCheckBox("Enable Web Admin")
        self.enable_cb.setStyleSheet("font-size: 12pt; font-weight: bold; color: #e8c840;")
        self.enable_cb.stateChanged.connect(self._on_toggle)
        layout.addWidget(self.enable_cb)

        # Status
        status_group = QGroupBox("Status")
        status_layout = QGridLayout()
        self.status_label = QLabel("Stopped")
        self.status_label.setStyleSheet("font-size: 12pt; font-weight: bold; color: #ff4040;")
        status_layout.addWidget(QLabel("Server:"), 0, 0)
        status_layout.addWidget(self.status_label, 0, 1)
        self.url_label = QLabel("-")
        self.url_label.setStyleSheet("color: #888; font-size: 10pt;")
        self.url_label.setWordWrap(True)
        self.url_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        status_layout.addWidget(QLabel("URL:"), 1, 0)
        status_layout.addWidget(self.url_label, 1, 1)
        # Why it is not running, kept on screen (15-web-admin 18: the status bar
        # showed it for 3 seconds, as a raw system sentence).
        self.status_reason = QLabel("")
        self.status_reason.setStyleSheet("color: #ff8040; font-size: 10pt;")
        self.status_reason.setWordWrap(True)
        self.status_reason.setVisible(False)
        status_layout.addWidget(self.status_reason, 2, 0, 1, 2)
        status_group.setLayout(status_layout)
        layout.addWidget(status_group)

        # Settings
        settings_group = QGroupBox("Settings")
        settings_layout = QGridLayout()

        settings_layout.addWidget(QLabel("Port:"), 0, 0)
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(8070)
        self.port_spin.wheelEvent = lambda event: None  # Disable mouse wheel
        # On Enter / leaving the box, not at every digit (15-web-admin 19: typing
        # 18099 restarted on 1809, then 18099, dropping every phone each time).
        self.port_spin.setKeyboardTracking(False)
        self.port_spin.valueChanged.connect(self._update_internet_hint)
        self.port_spin.editingFinished.connect(
            lambda: self._on_port_change(self.port_spin.value()))
        settings_layout.addWidget(self.port_spin, 0, 1)

        settings_layout.addWidget(QLabel("Username:"), 1, 0)
        self.user_input = QLineEdit()
        self.user_input.setPlaceholderText("admin")
        self.user_input.textChanged.connect(self._on_user_change)
        settings_layout.addWidget(self.user_input, 1, 1)

        # One tick for phones away from home (Dale, 2026-11-23: keep it simple).
        self.internet_cb = QCheckBox("Allow phones from the internet")
        self.internet_cb.toggled.connect(self._on_internet_toggle)
        settings_layout.addWidget(self.internet_cb, 2, 0, 1, 2)
        self.internet_hint = QLabel("")
        self.internet_hint.setStyleSheet("color: #888; font-size: 9pt;")
        self.internet_hint.setWordWrap(True)
        settings_layout.addWidget(self.internet_hint, 3, 0, 1, 2)
        # 15-web-admin 7: a tunnel / forwarder on this PC that does not say who the
        # visitor is would make everyone on the internet look like this network.
        self.proxy_cb = QCheckBox("WolfRAT is behind a proxy or tunnel on this PC")
        self.proxy_cb.setToolTip(
            "Tick this if an https proxy or a tunnel program on this PC passes phones to "
            "WolfRAT. Then a connection from this PC that does not say which phone it is "
            "for is treated as coming from the internet.")
        self.proxy_cb.toggled.connect(self._on_proxy_toggle)
        settings_layout.addWidget(self.proxy_cb, 6, 0, 1, 2)

        # The address phones should use, when it is not this PC's own (an
        # https:// name in front of WolfRAT): Pair a phone's QR code uses it.
        settings_layout.addWidget(QLabel("Address for phones (optional):"), 4, 0)
        self.phone_address_input = QLineEdit()
        self.phone_address_input.setPlaceholderText("e.g. https://wolfrat.example.com")
        self.phone_address_input.editingFinished.connect(self._on_phone_address_change)
        settings_layout.addWidget(self.phone_address_input, 4, 1)
        # 15-web-admin 6: the address a phone used from outside (https only) is
        # shown, and can be cleared; the pairing QR code never changes unseen.
        learned_row = QHBoxLayout()
        self.learned_label = QLabel("")
        self.learned_label.setStyleSheet("color: #888; font-size: 9pt;")
        self.learned_label.setWordWrap(True)
        learned_row.addWidget(self.learned_label, 1)
        self.learned_clear_btn = QPushButton("Clear")
        self.learned_clear_btn.clicked.connect(self._clear_learned_address)
        learned_row.addWidget(self.learned_clear_btn)
        settings_layout.addLayout(learned_row, 5, 0, 1, 2)

        settings_group.setLayout(settings_layout)
        layout.addWidget(settings_group)

        # Phones: pairing and every signed-in device (replaces Recent Logins)
        devices_group = QGroupBox("Phones")
        devices_layout = QVBoxLayout()
        pair_row = QHBoxLayout()
        self.pair_btn = QPushButton("Pair a phone")
        self.pair_btn.setStyleSheet("font-weight: bold;")
        self.pair_btn.clicked.connect(self._pair_phone)
        pair_row.addWidget(self.pair_btn)
        pair_row.addStretch()
        devices_layout.addLayout(pair_row)
        # 15-web-admin 5: every paired phone is the owner (the design): say so
        owner_note = QLabel("A paired phone can do everything you can in WolfRAT: kick, ban, "
                            "change maps and settings, and sign other phones out. Pair only "
                            "phones you trust.")
        owner_note.setStyleSheet("color: #e8c840; font-size: 9pt;")
        owner_note.setWordWrap(True)
        devices_layout.addWidget(owner_note)
        self.devices_empty = QLabel("No phones signed in yet")
        self.devices_empty.setStyleSheet("color: #888; font-size: 10pt; padding: 4px;")
        devices_layout.addWidget(self.devices_empty)
        self.devices_box = QWidget()
        self.devices_box_layout = QVBoxLayout(self.devices_box)
        self.devices_box_layout.setContentsMargins(0, 0, 0, 0)
        self.devices_box_layout.setSpacing(4)
        devices_layout.addWidget(self.devices_box)
        devices_group.setLayout(devices_layout)
        layout.addWidget(devices_group)

        # Access Token
        token_group = QGroupBox("Access Token")
        token_layout = QVBoxLayout()

        token_desc = QLabel("Phones sign in with this username and token, or with Pair a phone above.")
        token_desc.setStyleSheet("color: #888; font-size: 9pt;")
        token_desc.setWordWrap(True)
        token_layout.addWidget(token_desc)

        self.token_display = QLineEdit()
        self.token_display.setReadOnly(True)
        self.token_display.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_display.setStyleSheet("font-family: monospace; font-size: 11pt; color: #e8c840; background: #0a0a00; padding: 8px;")
        self.token_display.setPlaceholderText("Made by WolfRAT the first time Web Admin starts")
        token_layout.addWidget(self.token_display)

        btn_row = QHBoxLayout()
        self.show_token_btn = QPushButton("Show")
        self.show_token_btn.setCheckable(True)
        self.show_token_btn.toggled.connect(self._toggle_token_visible)
        btn_row.addWidget(self.show_token_btn)
        copy_btn = QPushButton("Copy Token")
        copy_btn.clicked.connect(self._copy_token)
        btn_row.addWidget(copy_btn)
        regen_btn = QPushButton("Regenerate Token")
        regen_btn.setStyleSheet("color: #ff8040;")
        regen_btn.clicked.connect(self._regen_token)
        btn_row.addWidget(regen_btn)
        token_layout.addLayout(btn_row)

        token_group.setLayout(token_layout)
        layout.addWidget(token_group)

        layout.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _on_toggle(self, state):
        if self._loading:
            return
        enabled = state == 2  # Qt.CheckState.Checked
        # The choice is saved first (15-web-admin 2: a stop that failed used to
        # leave web_enabled true on disk and a crash box on screen).
        self._save_config()
        if enabled:
            self.ws.port = self.port_spin.value()
            self._observe_web_start(self.ws.start())
        else:
            self._pending_web_start = None
            self._stop_server()

    def _stop_server(self):
        """Stop it; while the old worker finishes a request it says 'Stopping...'
        and looks again, never a crash box."""
        try:
            stopped = self.ws.stop()
        except Exception as error:      # never a crash box from unticking
            wire_log(f"WEB: stop failed: {error}")
            stopped = False
        if stopped is False:
            self._show_stopping()
            return
        self._update_status()

    def _show_stopping(self):
        self.status_label.setText("Stopping…")
        self.status_label.setStyleSheet("font-size: 12pt; font-weight: bold; color: #e8c840;")
        self.url_label.setText("-")
        QTimer.singleShot(500, self._check_stopped)

    def _check_stopped(self):
        if getattr(self.ws, "stopping", False):
            QTimer.singleShot(500, self._check_stopped)
            return
        if self.enable_cb.isChecked() and not self.ws.is_running:
            # ticked again (or a port change) while it was stopping: start now
            self.ws.port = self.port_spin.value()
            self._observe_web_start(self.ws.start())
            return
        self._update_status()

    def _on_port_change(self, port):
        self._update_internet_hint()
        if self._loading:
            return
        if self.ws.port == port and (self.ws.is_running or not self.enable_cb.isChecked()):
            self._save_config()
            return                      # Enter on the same number: nothing to restart
        self._save_config()
        if self.enable_cb.isChecked():
            self.ws.port = port
            self._observe_web_start(self.ws.restart())

    def _on_user_change(self, text):
        if self._loading:
            return
        self.ws.set_auth(text.strip() or 'admin', self.token_display.text())
        self._save_config()

    def _copy_token(self):
        token = self.token_display.text()
        if token:
            QApplication.clipboard().setText(token)
            self._show_msg("Token copied to clipboard!")

    def _regen_token(self):
        reply = QMessageBox.question(
            self, "Regenerate Token",
            "This will invalidate the current token. Phones signed in now are signed out, "
            "and everyone will need the new token. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            token = generate_token()
            self.token_display.setText(token)
            self._config['web_token'] = token
            # A new token forgets every phone and closes its connections.
            self.ws.set_auth(self.user_input.text().strip() or 'admin', token)
            self._save_config()
            self._refresh_devices()
            self._show_msg("New token generated - every phone is signed out")

    def _observe_web_start(self, future, autostart=False):
        self._pending_web_start = future
        self._web_start_is_autostart = autostart
        self.status_label.setText("Starting…")
        self.status_label.setStyleSheet(
            "font-size: 12pt; font-weight: bold; color: #e8c840;"
        )
        self.url_label.setText("-")
        parent = self.window()
        if hasattr(parent, 'update_web_led'):
            parent.update_web_led(False)
        future.add_done_callback(self._web_start_finished_signal.emit)

    def _web_start_completed(self, future):
        if future is not self._pending_web_start:
            return
        self._pending_web_start = None
        autostart = self._web_start_is_autostart
        self._web_start_is_autostart = False
        try:
            outcome = future.result()
        except Exception as error:
            self._handle_web_start_failure(str(error), autostart)
            return
        if outcome.ok and self.ws.is_running:
            self._web_autostart_retries = 0
            self._update_status()
            return
        self._handle_web_start_failure(
            outcome.error or "Web server stopped before becoming ready", autostart
        )

    def _handle_web_start_failure(self, error, autostart):
        """A start attempt failed. Never erase the saved preference over it: the tick
        is what the user wants, so it stays ticked and saved true, and we just show the
        failure (2026-10-25: a transient boot-time failure used to untick the box and
        write web_enabled=false, so Dale kept finding Web Admin off and 'not saved').
        For an auto-start at launch, retry a few times in case the network/port was not
        ready yet."""
        if autostart and getattr(self, "_web_autostart_retries", 0) > 0:
            self._web_autostart_retries -= 1
            self.status_label.setText("Starting…")
            self.status_label.setStyleSheet(
                "font-size: 12pt; font-weight: bold; color: #e8c840;"
            )
            QTimer.singleShot(
                4000,
                lambda: self._observe_web_start(self.ws.start(), autostart=True),
            )
            return
        # Give up retrying, but keep the preference: show Failed, leave the box ticked
        # and web_enabled=true saved so the next launch tries again.
        self._update_status(error=error)

    def _web_error_words(self, error):
        """A start failure in plain words (15-web-admin 18)."""
        text = str(error or "")
        low = text.lower()
        port = self.port_spin.value()
        if "10048" in low or "only one usage" in low or "address already in use" in low:
            return (f"Port {port} is already used by another program (or another WolfRAT). "
                    f"Pick another port, or close that program.")
        if "10013" in low or "permission" in low or "access" in low:
            return (f"Windows did not let WolfRAT use port {port}. Pick another port.")
        if "still stopping" in low:
            return "The web server is still stopping. Tick Enable Web Admin again in a moment."
        return f"Web Admin could not start: {text}"

    def _update_status(self, error=None):
        self.status_reason.setVisible(False)
        if self.ws.is_running:
            self.status_label.setText("Running")
            self.status_label.setStyleSheet("font-size: 12pt; font-weight: bold; color: #50ff50;")
            self.url_label.setText(
                _web_admin_urls(self.port_spin.value(), _lan_ips()))
        elif error:
            self.status_label.setText("Failed")
            self.status_label.setStyleSheet(
                "font-size: 12pt; font-weight: bold; color: #ff8040;"
            )
            self.url_label.setText("-")
            self.status_reason.setText(self._web_error_words(error))
            self.status_reason.setVisible(True)
            self._show_msg(error)
        else:
            self.status_label.setText("Stopped")
            self.status_label.setStyleSheet("font-size: 12pt; font-weight: bold; color: #ff4040;")
            self.url_label.setText("-")
        # Update status bar LED
        parent = self.window()
        if hasattr(parent, 'update_web_led'):
            parent.update_web_led(self.ws.is_running)
        self._refresh_devices()

    def _show_msg(self, msg):
        """Temporary feedback via parent status bar if available."""
        parent = self.window()
        if hasattr(parent, 'show_feedback'):
            parent.show_feedback(msg)

    # --- Internet access ---

    def _on_internet_toggle(self, checked):
        self._update_internet_hint()
        if self._loading:
            return
        self.ws.allow_internet = checked
        self._save_config()

    def _on_proxy_toggle(self, checked):
        if self._loading:
            return
        self.ws.behind_proxy = bool(checked)
        self._save_config()

    def _clear_learned_address(self):
        self.ws.forget_internet_address()
        self._save_config()
        self._update_internet_hint()

    def _on_phone_address_change(self):
        from wolfrat.web_server import phone_address_url

        if self._loading:
            return
        text = self.phone_address_input.text().strip()
        address = phone_address_url(text)
        if text and address is None:
            self._show_msg("That address doesn't look right: use e.g. "
                           "https://wolfrat.example.com")
            return
        if (address or '') != self.phone_address_input.text():
            self.phone_address_input.setText(address or '')
        self.ws.phone_address = address
        if (address or '') != (self._config.get('web_phone_address') or ''):
            self._save_config()

    def _update_internet_hint(self, *_):
        # Plain HTTP is Dale's settled choice (2026-11-23); this only says what it means.
        self.internet_hint.setText(
            f"Open port {self.port_spin.value()} on your router to use it away from home. "
            f"Without an https address in front of WolfRAT, anyone on the same Wi-Fi or on "
            f"the way can read what the phone sends."
        )
        internet = self.internet_cb.isChecked()
        self.warning_label.setText(
            "⚠️ OFF by default. When on, phones on this PC's own network"
            + (" and phones on the internet" if internet else "")
            + " can open the page; they still need a key to do anything.")
        learned = self.ws.internet_address
        self.learned_label.setText(
            f"Phones reached WolfRAT from outside at: {learned} (the pairing window offers it)"
            if learned else "")
        self.learned_label.setVisible(bool(learned))
        self.learned_clear_btn.setVisible(bool(learned))

    def _toggle_token_visible(self, shown):
        self.token_display.setEchoMode(
            QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        )
        self.show_token_btn.setText("Hide" if shown else "Show")

    # --- Phones ---

    def _pair_phone(self):
        """Show a one-use code (and its QR code) a phone can sign in with."""
        from wolfrat.web_pairing_dialog import PairPhoneDialog

        if self._pair_dialog is not None:
            self._pair_dialog.close()
        lan = _lan_ips()
        internet = self.ws.internet_address if self.internet_cb.isChecked() else None
        dialog = PairPhoneDialog(
            self.ws,
            lan_address=lan[0] if lan else None,
            lan_addresses=lan,
            port=self.port_spin.value(),
            internet_address=internet,
            phone_address=self.ws.phone_address,
            web_running=self.ws.is_running,
            parent=self,
        )
        dialog.finished.connect(lambda _result: self._pair_dialog_closed(dialog))
        self._pair_dialog = dialog
        dialog.show()

    def _pair_dialog_closed(self, dialog):
        if self._pair_dialog is dialog:
            self._pair_dialog = None

    def _on_paired(self, device_id, name):
        if self._pair_dialog is not None:
            self._pair_dialog.paired(name)
        self._refresh_devices()
        self._show_msg(f"{name} is paired")

    def _on_devices_changed(self):
        self._save_config()
        self._refresh_devices()

    def _sign_out_device(self, device_id):
        if self.ws.sign_out_device(device_id, reason="signed out on the PC"):
            self._show_msg("Phone signed out")
        self._save_config()
        self._refresh_devices()

    @staticmethod
    def _ago(stamp, now=None):
        if not stamp:
            return "never"
        ago = max(0, int((time.time() if now is None else now) - stamp))
        if ago < 60:
            return "just now"
        if ago < 3600:
            return f"{ago // 60}m ago"
        if ago < 86400:
            return f"{ago // 3600}h ago"
        return f"{ago // 86400}d ago"

    def _refresh_devices(self):
        """Rebuild the device list: name, last use, address, Sign out."""
        devices = self.ws.list_devices()
        while self.devices_box_layout.count():
            item = self.devices_box_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._device_rows = {}
        self.devices_empty.setVisible(not devices)
        for device in devices:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            seen = device.get('last_seen')
            when = (time.strftime('%Y-%m-%d %H:%M', time.localtime(seen))
                    if seen else "-")
            text = (f"● {device['name']}  -  last used {when} ({self._ago(seen)})"
                    + (f"  from {device['last_ip']}" if device.get('last_ip') else ""))
            label = QLabel(text)
            label.setStyleSheet("color: #c8c8c8; font-size: 10pt;")
            label.setWordWrap(True)
            row_layout.addWidget(label, 1)
            button = QPushButton("Sign out")
            button.setMinimumWidth(100)
            button.clicked.connect(
                lambda _checked=False, device_id=device['id']: self._sign_out_device(device_id)
            )
            row_layout.addWidget(button)
            self.devices_box_layout.addWidget(row)
            self._device_rows[device['id']] = (label, button)


class DownloadWorker(QThread):
    """Downloads the update to ``<dest>.part``, checks it (update_swap.check_download:
    the whole length, version.json's exe_size / exe_sha256 when published, an exe
    header, a sane size), and only then names it ``dest``. Cancel = a stop flag the
    read loop checks (never QThread.terminate on a thread running Python).
    progress: 0-100, or -1 once when the server sends no length."""

    progress = pyqtSignal(int)
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, url, dest, expected_size=None, expected_sha256=None):
        super().__init__()
        self.url = url
        self.dest = dest
        self.expected_size = expected_size
        self.expected_sha256 = expected_sha256
        self._stop = threading.Event()

    def cancel(self):
        self._stop.set()

    @property
    def cancelled(self):
        return self._stop.is_set()

    def run(self):
        import hashlib
        part = self.dest + '.part'
        try:
            import urllib.request
            req = urllib.request.Request(self.url, headers={'User-Agent': 'Mozilla/5.0'})
            digest = hashlib.sha256()
            head = b''
            downloaded = 0
            with urllib.request.urlopen(req, timeout=10) as response, open(part, 'wb') as out_file:
                try:
                    total_size = int(response.getheader('Content-Length') or 0)
                except ValueError:
                    total_size = 0
                if total_size <= 0:
                    self.progress.emit(-1)
                last = -1
                while not self._stop.is_set():
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    if len(head) < 2:
                        head += chunk[:2 - len(head)]
                    digest.update(chunk)
                    out_file.write(chunk)
                    downloaded += len(chunk)
                    if total_size > 0:
                        percent = min(100, int((downloaded / total_size) * 100))
                        if percent != last:
                            last = percent
                            self.progress.emit(percent)
            if self._stop.is_set():
                self._forget(part)
                return
            update_swap.check_download(
                head=head, got=downloaded, content_length=total_size,
                expected_size=self.expected_size, expected_sha256=self.expected_sha256,
                sha256_hex=digest.hexdigest())
            os.replace(part, self.dest)
            self.finished.emit(self.dest)
        except update_swap.BadDownload as error:
            self._forget(part)
            self.error.emit(str(error))
        except OSError as error:
            self._forget(part)
            if self._stop.is_set():
                return
            folder = os.path.dirname(self.dest)
            if isinstance(error, PermissionError) or getattr(error, 'winerror', None) == 5:
                self.error.emit(
                    f"WolfRAT could not save the update in its own folder ({folder}). "
                    "If WolfRAT is in Program Files, move it to a folder you own (or run it "
                    "as administrator once). Nothing was changed.")
            else:
                self.error.emit(f"The download failed: {error}. Nothing was changed.")
        except Exception as error:
            self._forget(part)
            if not self._stop.is_set():
                self.error.emit(f"The download failed: {error}. Nothing was changed.")

    @staticmethod
    def _forget(path):
        try:
            os.remove(path)
        except OSError:
            pass


class _VersionCheckSignals(QObject):
    """The version check's answer, back on the window's thread."""
    answered = pyqtSignal(object, bool)     # version.json (dict), manual check?
    failed = pyqtSignal(str, bool)


def _fetch_version_json(url, signals, manual, timeout=10):
    """Worker thread: version.json, never on the window's thread (17-core
    fault 18: a slow or dead site froze the window for 5-20 s)."""
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(1_000_000))
        if not isinstance(data, dict):
            raise ValueError("the update information is not in the expected form")
        outcome = (signals.answered, (data, manual))
    except Exception as error:
        outcome = (signals.failed, (str(error), manual))
    try:
        outcome[0].emit(*outcome[1])
    except RuntimeError:            # the window closed meanwhile
        pass


class MainWindow(QMainWindow):
    """WolfRAT Main Window."""

    # A !command typed on the phone page, with the Future its answer goes in.
    _web_command_signal = pyqtSignal(str, object)

    def __init__(self, runtime: DesktopRuntime | None = None):
        super().__init__()
        self.runtime = runtime or DesktopRuntime.production()
        self._started = False
        self._shutdown = False
        # Pages / parts that could not be built (page_guard.py): their tab says
        # why, and one notice lists them after the window opens.
        self.broken_pages = []
        crash_log = self.runtime.path(crash_report.LOG_NAME)
        self.crash_reporter = (
            _ACTIVE_REPORTER
            if _ACTIVE_REPORTER is not None and _ACTIVE_REPORTER.log_path == crash_log
            else crash_report.CrashReporter(crash_log, MainWindow._CURRENT_VERSION))
        self._closing_for_update = False
        self._version_signals = _VersionCheckSignals(self)
        self._version_signals.answered.connect(self._on_version_answer)
        self._version_signals.failed.connect(self._on_version_failed)
        self._version_checking = False
        self.dl_worker = None
        MissionsStore = self._guarded("Map list store", "MissionsStore",
                                      "wolfrat_missions.json", widget=False)
        StatsStore = self._guarded("Player stats", "StatsStore", "wolfrat_stats.db", widget=False)
        WolfWebServer = self._guarded("Web Admin server", "WolfWebServer", widget=False)
        self._web_led_timer = QTimer(self)
        self._web_led_timer.setSingleShot(True)
        self._web_led_timer.timeout.connect(self._refresh_web_led)
        self._autoconnect_timer = QTimer(self)
        self._autoconnect_timer.setSingleShot(True)
        self._autoconnect_timer.timeout.connect(self._auto_connect_last)
        # Server connection page: where chat is read from (01-server 55, 56)
        self._chat_source_timer = QTimer(self)
        self._chat_source_timer.timeout.connect(self._refresh_chat_source)
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(self._clear_feedback)
        self._sync_led_timer = QTimer(self)
        self._sync_led_timer.setSingleShot(True)
        self._sync_led_timer.timeout.connect(self._clear_sync_led)
        self.setWindowTitle(window_title())

        # Set Window Icon
        icon_path = os.path.join(os.path.dirname(__file__), 'icon.ico')
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.setMinimumSize(960, 650)
        self.resize(1000, 720)
        # Open at the size/place it was closed at (wolfrat_window.json).
        try:
            window_size.restore(
                self, window_size.load(self.runtime.path(window_size.FILENAME))
            )
        except Exception as error:
            wire_log(f"Could not restore the window size: {error}")

        # Server manager
        self.server = ServerManager()
        # Chat, joins/leaves and map changes from the server's memory when it
        # runs on this PC (memory_feed.py); the 5 s poll otherwise.
        self.memory_feed = self._page(
            "Server memory chat reader",
            lambda: memory_feed.MemoryFeed(self.server, log=wire_log), widget=False)
        self.signals = LogSignals()
        self.missions_store = MissionsStore(self.runtime)
        self.stats_store = StatsStore(self.runtime)

        # Web server for mobile access - disabled by default
        self.web_server = WolfWebServer(self.server)
        # Don't start here - WebAdminTab controls start/stop

        # Wire up callbacks
        self.server.set_callbacks(
            on_players=lambda p: self.signals.players_signal.emit(p),
            on_chat=lambda c: self.signals.chat_signal.emit(c),
            on_gamestate=lambda g: self.signals.gamestate_signal.emit(g),
            on_missions=lambda m: self.signals.missions_signal.emit(m),
            on_settings=lambda s: self.signals.settings_signal.emit(s),
            on_available_maps=lambda d: self.signals.available_maps_signal.emit(d),
            on_weapons=lambda entries: self.signals.weapons_signal.emit(entries),
            on_log=lambda msg: self.signals.log_signal.emit(msg),
            on_disconnect_ui=lambda: self.signals.disconnected_signal.emit(),
        )

        # Build UI
        self._build_ui()

        # The phone page's way into this window (web_bridge.py): its actions
        # (ban list, kick/ban/warn, private lines, weather, lag comp, Manual
        # mode) run on this thread through one queued signal, and what only
        # this window knows is published to the web server as one snapshot.
        def _phone_bridge():
            bridge = PhoneBridge(self, self.web_server, parent=self)
            bridge.attach()
            return bridge
        self.phone_bridge = self._page("Phone page link", _phone_bridge, widget=False)
        # A map list going on the server: the page follows it map by map.
        self.missions_tab.on_feed_changed = self.phone_bridge.publish_soon
        # The page's alerts: kicks, bans and warnings the server took (chat
        # commands and the phone's buttons), and a look at the player list
        # after every update (joins, leaves, notifications).
        self.mods_tab.on_admin_event = self.web_server.admin_event
        # A zone, a flag or the hill changing hands (the Bans tab sees it in its poll).
        self.bans_tab.on_objective_event = self.web_server.add_event
        self.signals.players_signal.connect(lambda _players: self.web_server.watch_now())
        for signal in (
            self.signals.missions_signal,
            self.signals.manual_mode_signal,
            self.weather_tab.link_changed,        # after every Weather/lag comp poll
        ):
            signal.connect(self.phone_bridge.schedule_publish)

        # Connect signals
        # Not to server_tab.log: ServerManager already wrote these lines to
        # the wire log, and that second write doubled every line.
        self.signals.log_signal.connect(self.console_tab.log)
        self.signals.players_signal.connect(self.players_tab.update_players)
        self.signals.players_signal.connect(lambda p: self.server_tab.update_player_count(p))
        self.signals.players_signal.connect(lambda p: self.status_players_label.setText(f"Players: {len(p)}"))
        self.signals.players_signal.connect(self.phone_bridge.schedule_publish)
        self.signals.players_signal.connect(self.mods_tab.update_players)
        self.signals.players_signal.connect(self.messages_tab.check_new_players)
        self.signals.players_signal.connect(self.spree_tab.check_sprees)
        self.signals.players_signal.connect(self.spree_tab.refresh_stats_hint)
        self.signals.chat_signal.connect(self.chatbot_tab.update_chat)
        self.signals.chat_signal.connect(lambda c: self.web_server.broadcast_chat())
        self.signals.chat_signal.connect(self.mods_tab.update_chat)
        # Commands typed on the phone run here as Web Admin, on this thread.
        # They are not posted to chat and read back.
        self._web_command_signal.connect(
            self._run_web_command, Qt.ConnectionType.QueuedConnection
        )
        self.web_server.on_command = self._queue_web_command
        self.signals.gamestate_signal.connect(self.server_tab.update_gamestate)
        self.signals.gamestate_signal.connect(self.phone_bridge.schedule_publish)
        self.signals.missions_signal.connect(self.missions_tab.update_missions)
        self.signals.missions_signal.connect(self.missions_store.update_rotation)
        self.signals.available_maps_signal.connect(self.missions_tab.update_available_maps)
        self.signals.available_maps_signal.connect(self.missions_store.update_available)
        self.signals.gamestate_signal.connect(self._update_status_bar)
        self.signals.settings_signal.connect(self.settings_tab.update_settings)
        self.signals.settings_signal.connect(self.server_tab.update_settings)
        self.signals.weapons_signal.connect(self.weapons_tab.update_weapons)
        self.map_weapons = None
        self._page("Map Weapons", self._start_map_weapons, files=("wolfrat_map_weapons.json",),
                   widget=False)
        # Link settings tab to map voting tab for GameTime sync
        self.settings_tab._map_voting_tab = self.map_voting_tab
        self.signals.settings_signal.connect(lambda s: self._update_title(s.get('servername', '')))
        self.signals.settings_signal.connect(lambda s: print(f"[WolfRAT] settings_signal received: {len(s)} keys"))
        self.signals.settings_signal.connect(lambda s: self.flash_sync_led())
        self.signals.settings_signal.connect(self.phone_bridge.schedule_publish)
        self.signals.settings_signal.connect(self.update_status_time)
        self.signals.gamestate_signal.connect(lambda s: self.flash_sync_led())
        self.signals.players_signal.connect(lambda s: self.flash_sync_led())
        self.signals.connected_signal.connect(lambda: self.set_connected(True))
        self.signals.connected_signal.connect(self.chatbot_tab.reset_chat)
        self.signals.connected_signal.connect(self.mods_tab.on_connect)
        self.signals.connected_signal.connect(lambda: self.missions_tab.set_connected(True))   # review-1215 05 A15
        self.signals.disconnected_signal.connect(lambda: self.missions_tab.set_connected(False))
        self.signals.connected_signal.connect(lambda: self.weapons_tab.set_connected(True))   # 07 A4
        self.signals.disconnected_signal.connect(lambda: self.weapons_tab.set_connected(False))
        self.signals.connected_signal.connect(self.phone_bridge.schedule_publish)
        self.signals.connected_signal.connect(lambda: sounds.play("connect"))
        self.signals.disconnected_signal.connect(lambda: self.set_connected(False, 'Disconnected'))
        self.signals.disconnected_signal.connect(lambda: self.setWindowTitle(window_title()))
        self.signals.disconnected_signal.connect(self.phone_bridge.schedule_publish)
        self.signals.disconnected_signal.connect(lambda: self.server_tab.handle_disconnect_ui())
        self.signals.disconnected_signal.connect(lambda: self.mods_tab.entrance_panel.on_disconnected())
        self.signals.disconnected_signal.connect(lambda: self.update_status_time({}))
        self.signals.reconnecting_signal.connect(lambda attempt: self.set_connected(False, f'Reconnecting (Attempt {attempt})...'))
        self.signals.disconnected_signal.connect(lambda: sounds.play("disconnect"))

        # Status bar

    def _whisper_tick(self):
        try:
            self.whisperer.tick()
        except Exception as exc:                       # never let the timer die
            wire_log(f"[WHISPER] tick failed: {exc}")
        self._private_table_ticks = getattr(self, "_private_table_ticks", 0) + 1
        if self._private_table_ticks % 20 == 1:        # every 5 s
            try:
                self._private_table_refresh()
            except Exception as exc:                   # never let the timer die
                wire_log(f"[WHISPER] fixed private lines: {exc}")

    def _route_line(self, name, text, everyone):
        """chat_out.route.line and the spree / lead lines: one line through the
        chat helper (rank_tone.queue_line), added to the chat feed when it
        went to everyone (``_feed_own_line``)."""
        sent = self.rank_tone.queue_line(name, text, tone=-1, everyone=everyone)
        if sent and everyone:
            self._feed_own_line(text)
        return sent

    def _feed_own_line(self, text):
        """A line the chat helper took for everyone, added to the chat feed as
        WolfRAT's own.  Helper lines never reach the server's chat log, so
        without this the phone and the Chat tab never showed WolfRAT's
        replies (Dale, 2026-12-18: '!add' answered in game, nothing on the web
        admin since 2.10.45)."""
        try:
            self.server.add_own_line(text)
        except Exception as error:      # never cost the line itself
            wire_log(f"[CHAT] helper line not added to the chat feed: {error}")

    def _queue_web_command(self, text):
        """Web server thread: hand a typed phone command to this window's thread."""
        from concurrent.futures import Future
        answer = Future()
        self._web_command_signal.emit(str(text), answer)
        return answer

    def _run_web_command(self, text, answer):
        try:
            result = self.mods_tab.run_web_command(text)
        except Exception as error:        # the phone gets the reason, WolfRAT carries on
            wire_log(f"[MODS] Web Admin command failed: {error}")
            result = {'ok': False, 'error': str(error)}
        if not answer.done():
            answer.set_result(result)

    def _update_title(self, server_name=""):
        """Update window title with server name when connected."""
        self.setWindowTitle(window_title(server_name))

    # ---- one bad page never stops WolfRAT opening (page_guard.py) --------
    def _page(self, label, make, files=(), widget=True):
        """``make()``, or a 'could not load' stand-in when it raises."""
        return page_guard.build(
            label, make, files=files, widget=widget, broken=self.broken_pages,
            reporter=self.crash_reporter, folder=str(self.runtime.data_dir),
            note=page_guard.DEPENDS.get(label, ""), log=wire_log)

    def _guarded(self, label, class_name, *files, widget=True):
        """The class ``class_name`` (this module's), built through ``_page``."""
        cls = globals()[class_name]

        def make(*args, **kwargs):
            return self._page(label, lambda: cls(*args, **kwargs), files=files, widget=widget)
        return make

    def broken_pages_text(self):
        lines = ["Some parts of WolfRAT could not be opened. Each shows a 'could not load' "
                 "page instead; everything else opened and works.", ""]
        for label, reason, files, note in self.broken_pages:
            line = f"- {label}: {reason}"
            if files:
                line += f" (reads {', '.join(files)})"
            lines.append(line)
            if note:
                lines.append(f"   {note}")
        lines += ["", "If a settings file was damaged (a crash or power cut while it was being "
                  "saved, or an edit by hand), rename or remove it and restart WolfRAT. "
                  f"The files are in: {self.runtime.data_dir}",
                  "", f"The details are in {crash_report.LOG_NAME} in the same folder."]
        return "\n".join(lines)

    def _show_broken_pages(self):
        """One notice after the window opens. Never modal: WolfRAT keeps running."""
        if not self.broken_pages or self._shutdown:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("WolfRAT: some pages could not load")
        box.setText(self.broken_pages_text())
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.setModal(False)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._broken_pages_box = box
        box.show()

    def _check_last_update(self):
        """The last Update could not be put in place: say so (17-core fault 19),
        and clear a downloaded file left behind."""
        if not getattr(sys, 'frozen', False):
            return
        folder = os.path.dirname(os.path.abspath(sys.executable))
        reason = update_swap.take_failed_marker(folder)
        update_swap.remove_leftover(folder)
        if reason is None:
            return
        text = (f"The last update could not be put in place ({reason}). You are still on "
                f"v{self._CURRENT_VERSION}. Press 'Check for Updates' to try again. "
                f"The steps are in {update_swap.LOG_NAME} in WolfRAT's folder.")
        wire_log(f"Update: the last update was NOT applied - {reason}")
        try:
            self.server_tab.log(text)
        except Exception:
            pass
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Update not applied")
        box.setText(text)
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        box.show()

    def _build_ui(self):
        # Every page and panel below is built through a guard (page_guard.py,
        # review 2026-12-15 pattern 2): one that raises becomes a 'could not
        # load' page and the rest of WolfRAT opens. The names are rebound here
        # so the construction lines further down stay exactly as they were.
        guard = self._guarded
        ServerTab = guard("Server", "ServerTab", "wolfrat_servers.json")
        ConsoleTab = guard("Console", "ConsoleTab")
        PlayersTab = guard("Players", "PlayersTab")
        MissionsTab = guard("Missions", "MissionsTab", "wolfrat_rotations.json")
        SettingsTab = guard("Settings", "SettingsTab", "wolfrat_mods.json")
        WeaponsTab = guard("Weapons", "WeaponsTab")
        ChatBotTab = guard("Chat Bot", "ChatBotTab", "wolfrat_chat.json")
        MessagesTab = guard("Messages", "MessagesTab", "wolfrat_messages.json",
                            "wolfrat_private_welcome.json")
        SpreeTab = guard("Sprees", "SpreeTab", "wolfrat_sprees.json")
        ModsTab = guard("Mods", "ModsTab", "wolfrat_mods.json", "wolfrat_mod_grant.json",
                        "wolfrat_mod_entrance.json")
        MapVotingTab = guard("Map Voting", "MapVotingTab", "wolfrat_recently_played.json")
        WebAdminTab = guard("Web Admin", "WebAdminTab", "wolfrat_web.json")
        WeatherTab = guard("Weather/Wildlife", "WeatherTab", "wolfrat_weather.json",
                           "wolfrat_sky.json", "wolfrat_missions.json")
        ServerLinkPanel = guard("Server link", "ServerLinkPanel")
        ServerPatchesPanel = guard("Server patches", "ServerPatchesPanel")
        LivePatchesPanel = guard("Live patches", "LivePatchesPanel", "wolfrat_live_patches.json")
        LagCompPanel = guard("Lag comp", "LagCompPanel", "wolfrat_lag_comp.json",
                             "wolfrat_lag_comp_history.json", "wolfrat_player_tune.json")
        ServerPatcherPanel = guard("Server patcher", "ServerPatcherPanel")
        ClientPatcherPanel = guard("Client patcher", "ClientPatcherPanel",
                                   "wolfrat_client_patcher.json")
        ManualModePanel = guard("Manual mode", "ManualModePanel", "wolfrat_manual_mode.json")
        BansTab = guard("Bans", "BansTab", "wolfrat_bans.json", "wolfrat_player_history.json",
                        "wolfrat_ip_checks.json", "wolfrat_idle.json")
        NowPlayingTab = guard("Now Playing", "NowPlayingTab")
        AutoBalancePanel = guard("Auto-balance", "AutoBalancePanel", "wolfrat_balance.json")
        KeepStatsPanel = guard("Keep stats", "KeepStatsPanel", "wolfrat_keep_stats.json")
        ScoreboardTimePanel = guard("Scoreboard time", "ScoreboardTimePanel",
                                    "wolfrat_scoreboard_time.json")
        CareerPanel = guard("Career (ranks)", "CareerPanel", "wolfrat_career.json",
                            "wolfrat_career.db")
        MatchRecordsPanel = guard("Match records", "MatchRecordsPanel", "wolfrat_matches.json",
                                  "wolfrat_matches.db")
        GlobalStatsPanel = guard("Global TAC stats", "GlobalStatsPanel", "wolfrat_global.json",
                                 "wolfrat_global.db")

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        # Header
        header = QLabel(f"WolfRAT {version_text(' - ')}")
        header.setStyleSheet("font-size: 22pt; font-weight: bold; color: #e8c840; padding: 12px; letter-spacing: 4px;")
        header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(header)

        subheader = QLabel("Joint Operations Server Admin Tool")
        subheader.setStyleSheet("font-size: 10pt; color: #6a6a20; padding-bottom: 8px; letter-spacing: 2px;")
        subheader.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(subheader)

        # Tabs
        self.tabs = QTabWidget()

        self.server_tab = ServerTab(self.server, self.signals, self.runtime)
        self.console_tab = ConsoleTab(
            self.server, prefs_path=self.runtime.path("wolfrat_console.json"))
        self.players_tab = PlayersTab(self.server)
        self.missions_tab = MissionsTab(
            self.server, self.missions_store, self.runtime
        )
        self.settings_tab = SettingsTab(self.server, self.runtime)
        self.weapons_tab = WeaponsTab(self.server)
        self.chatbot_tab = ChatBotTab(self.server, self.runtime)
        self.messages_tab = MessagesTab(
            self.server, self.stats_store, self.runtime
        )
        self.spree_tab = SpreeTab(
            self.server, self.messages_tab, self.runtime
        )
        self.mods_tab = ModsTab(
            self.server, self.missions_store, self.runtime
        )
        self.map_voting_tab = MapVotingTab(
            self.server, self.missions_tab, self.runtime
        )
        self.web_admin_tab = WebAdminTab(self.web_server, self.runtime)
        self.weather_tab = WeatherTab(
            self.runtime,
            # Weather and sky are left out of Manual mode on purpose (Dale
            # 2026-12-15): exempt from the backstop.  Coloured like any line.
            send_chat=lambda message: say_public(
                self.mods_tab, message, tone=chat_out.INFO,
                context="Weather announcement", exempt=True,
            ),
            button_cls=SatisfyingButton,
            context=lambda: {
                "connected": self.server.is_connected,
                "map": self.weather_tab.current_map,
                "players": len(self.server.players or ()),
            },
            map_list=lambda: [
                (m.get('file', ''), m.get('name', ''))
                for m in self.missions_store._data.get('available', [])
            ],
        )
        self.server._weather_tab = self.weather_tab  # mods system forwards !storm etc.

        from wolfrat.map_timeline import MapClock
        map_clock = MapClock()

        def sky_minutes_left():
            """Whole minutes left on the map from the server's game time (the Map
            Voting tab keeps it), None when unknown, stale or untimed (a co-op
            map says 0 left all game: see MapClock)."""
            tab = self.map_voting_tab
            now = time.time()
            updated = getattr(tab, "_server_time_updated", 0) or 0
            remaining = getattr(tab, "_server_game_time_remaining", None)
            if not updated or now - updated > 60:
                remaining = None
            elif not (getattr(tab, "_server_game_time_total", 0) or 0):
                remaining = None
            map_name = self.weather_tab._server_context()[0]
            return map_clock.minutes_left(map_name=map_name, remaining=remaining,
                                          read_at=updated, now=now)
        self.weather_tab.sky_page.time_left = sky_minutes_left
        # Load Preset / Edit Order wait for a fresh map when this one is
        # nearly over (MissionsTab._feed_time_ok).
        self.missions_tab.minutes_left = sky_minutes_left
        # Players' !vote / !skip are refused near the end of a map (vote_end_guard).
        self.mods_tab.minutes_left = sky_minutes_left

        def round_over_now():
            """The server's round-over latch (scoreboard), None when unreadable."""
            raw = self.weather_tab.read_server(map_weapons.ROUND_OVER_FLAG, 4)
            if not raw or len(raw) != 4:
                return None
            return int.from_bytes(raw, "little") != 0
        self.mods_tab.round_over_now = round_over_now
        self.server_link_panel = ServerLinkPanel(
            self.weather_tab.link_state,
            self.weather_tab.link_to_server,
            recheck=lambda: self.weather_tab._poll(),
            log=self.server_tab.log,
            button_cls=SatisfyingButton,
        )
        self.weather_tab.link_changed.connect(self.server_link_panel.refresh)
        self.server_tab.add_link_panel(self.server_link_panel)
        self.server_patches_panel = ServerPatchesPanel(self.weather_tab.server_exe, self.weather_tab.read_server,
                                                       reason=self.weather_tab.server_problem)
        self.weather_tab.link_changed.connect(self.server_patches_panel.refresh)
        self.server_tab.add_patches_panel(self.server_patches_panel)
        # The Chat Bot tab's long chat tick against what the exe really has (01-server 19).
        if hasattr(self.chatbot_tab, "note_server_long_chat"):
            self.server_patches_panel.on_long_chat = self.chatbot_tab.note_server_long_chat
            if hasattr(self.server_patches_panel, "_tell_long_chat"):
                self.server_patches_panel._tell_long_chat()
        self.live_patches_panel = LivePatchesPanel(
            self.runtime.path("wolfrat_live_patches.json"),
            log=self.server_tab.log,
            poll_now=self.weather_tab.poll_now,
        )
        self.weather_tab.add_server_ticker(self.live_patches_panel)
        self.server_tab.add_live_panel(self.live_patches_panel)
        self.lag_comp_panel = LagCompPanel(
            self.runtime.path("wolfrat_lag_comp.json"),
            self.runtime.path("wolfrat_lag_comp_history.json"),
            self.runtime.data_dir,
            log=self.server_tab.log,
            poll_now=self.weather_tab.poll_now,
        )
        self.weather_tab.add_server_ticker(self.lag_comp_panel)
        self.server_tab.add_lagcomp_panel(self.lag_comp_panel)
        self.server_patcher_panel = ServerPatcherPanel(self.weather_tab.server_exe, self.weather_tab.read_server)
        self.weather_tab.link_changed.connect(lambda *_: self.server_patcher_panel.refresh())
        self.server_tab.add_patcher_panel(self.server_patcher_panel)
        self.client_patcher_panel = ClientPatcherPanel(self.runtime.path("wolfrat_client_patcher.json"))
        self.server_tab.add_client_patcher_panel(self.client_patcher_panel)
        # Manual mode (manual_mode.py): a second WolfRAT on a server only
        # does what its admin clicks.
        self._manual_mode_dialog_open = False
        self._manual_mode_asked = set()     # servers asked this run (06 M6: once per run)
        manual_mode.state.reset()
        chat_out.route.reset()        # wired to this window's chat helper below
        try:
            manual_mode.state.configure(
                self.runtime.path("wolfrat_manual_mode.json"),
                log=lambda text: self.server._log(text),
            )
        except Exception as error:      # a damaged file must not stop the window opening
            wire_log(f"[PAGES] Manual mode settings could not be read: {error}")
        self.manual_mode_panel = ManualModePanel(
            self._manual_mode_switch)
        self.server_tab.add_manual_mode_panel(self.manual_mode_panel)
        self.server_tab.before_connect = self._manual_mode_before_connect
        self.server.on_session_ready = self._manual_mode_session_ready
        self.signals.manual_mode_signal.connect(self._manual_mode_changed)
        manual_mode.state.on_change(self.signals.manual_mode_signal.emit)
        self.signals.connected_signal.connect(self._manual_mode_connected)
        # "checks it once you are connected" must turn over the moment you are
        self.signals.connected_signal.connect(self.server_link_panel.refresh)
        self.signals.disconnected_signal.connect(self.server_link_panel.refresh)

        def _punt_banned(player, why):
            target_entry = player_entry_from_legacy(player)
            # Ban list / connection check / idle kicks are automatic: held in
            # Manual mode.  The Bans tab's Ban button punts inside by_hand().
            submit_admin(
                self.mods_tab,
                lambda: self.server.punt_player(target_entry, why),
                context=why,
                policy=CompletionPolicy.ACCEPTED,
                automatic=True,
            )

        def _kick_after_ban(player, why, expiry):
            # The Bans tab's Ban buttons (inside by_hand): the game's own ban
            # too when safe (game_ban.py), else the plain punt.
            target_entry = player_entry_from_legacy(player)
            submit_admin(
                self.mods_tab,
                lambda: game_ban.kick_after_ban(self.server, target_entry, why, expiry=expiry),
                context=why,
                policy=CompletionPolicy.ACCEPTED,
                automatic=True,
            )

        self.bans_tab = BansTab(
            os.path.dirname(str(self.runtime.path("wolfrat_bans.json"))),
            punt=_punt_banned,
            kick_after_ban=_kick_after_ban,
            announce=lambda text: say_public(
                self.mods_tab, text, tone=chat_out.WARN,
                context="Ban announcement",
                policy=CompletionPolicy.ACCEPTED,
            ),
            log=lambda text: wire_log(f"[BANS] {text}"),
            button_cls=SatisfyingButton,
            mods=lambda: [name for name, _rank in self.mods_tab.roster.members()],
        )
        self.server._bans_tab = self.bans_tab  # Players tab + mods' !ban go through the list
        # Now Playing: looks at the match through the Bans tab's read-only handle.
        self.now_playing_tab = NowPlayingTab(
            reader=(None if page_guard.is_broken(self.bans_tab)
                    else getattr(self.bans_tab, "_reader", None)),
            server_info=self._now_playing_info,
        )
        self.messages_tab.bans_tab = self.bans_tab  # where-from line reads its connection checks
        self.bans_tab.zone_capture = self.spree_tab.announce_zone_capture
        # Zone / flag lines are tagged as such in the wire log, not '[BANS]'.
        self.bans_tab.zone_log = lambda text: wire_log(f"[ZONES] {text}")
        self.map_voting_tab.zones_left = self.bans_tab.zones_left
        self.map_voting_tab.coop_objectives = self.bans_tab.objectives_now
        self.map_voting_tab.game_type_now = self.bans_tab.game_type_now
        self.map_voting_tab.caps_to_go = self.bans_tab.caps_to_go_now
        self.map_voting_tab.coop_ai_left = self.bans_tab.ai_left_now

        def _score_mode():
            family = vote_rules.family_from_game_type(self.bans_tab.game_type_now())
            return family or vote_rules.game_mode(self.map_voting_tab._current_map)

        # Private replies ride on the Weather tab's writable handle (whisper.py).
        self.whisperer = self._page(
            "Private replies", lambda: whisper.Whisperer(self.weather_tab.writable_memory),
            widget=False)
        self.mods_tab.whisperer = self.whisperer
        self._whisper_timer = QTimer(self)
        self._whisper_timer.timeout.connect(self._whisper_tick)
        self._whisper_timer.start(250)
        self.spree_tab.score_mode_source = _score_mode
        self.spree_tab.team_caps_source = self.bans_tab.team_caps_now
        self.chatbot_tab.coop_guard.game_type_source = self.bans_tab.game_type_now

        def _balance_move(player, _to_team):
            try:
                player_target = player_entry_from_legacy(player)
            except (TypeError, ValueError) as error:
                wire_log(f"[BALANCE] cannot target {player.get('name')!r}: {error}")
                return
            submit_admin(
                self.players_tab,
                lambda: self.server.swap_and_kill(player_target, player_target.name),
                context=f"Auto-balance {player_target.name}",
                automatic=True,
            )

        def _balance_place(player, to_team):
            # A player still loading in: the server's plain team swap.  No kill (there is
            # no body yet, so no death on their card) and nothing said to anybody.
            try:
                player_target = player_entry_from_legacy(player)
            except (TypeError, ValueError) as error:
                wire_log(f"[BALANCE] cannot target {player.get('name')!r}: {error}")
                return
            submit_admin(
                self.players_tab,
                lambda: self.server.swap_player(player_target),
                context=f"Auto-balance, joining player {player_target.name}",
                on_success=lambda _result: _balance_log(
                    f"Join: {player_target.name} is on {'Joint Ops' if to_team == 1 else 'Rebels'} "
                    "(the server's player list agrees)"),
                on_failure=lambda message: _balance_log(
                    f"Join: the swap of {player_target.name} was not confirmed - {message}"),
                automatic=True,
            )

        def _balance_log(text):
            wire_log(f"[BALANCE] {text}")
            self.server._log(f"Auto-balance: {text}")

        self.auto_balance_panel = AutoBalancePanel(
            os.path.dirname(str(self.runtime.path("wolfrat_balance.json"))),
            say=lambda text: say_public(
                self.players_tab, text, tone=chat_out.BALANCE,
                context="Auto-balance announcement",
                policy=CompletionPolicy.ACCEPTED,
            ),
            move=_balance_move,
            set_jo_balance=lambda on: submit_admin(
                self.players_tab,
                lambda: self.server.set_setting("AutoBalanceOnRecycle", on),
                context="Joint Ops auto-balance on map start",
            ),
            place=_balance_place,
            log=_balance_log,
        )
        self.auto_balance_panel.game_type_source = self.bans_tab.game_type_now
        self.auto_balance_panel.current_map_source = lambda: self.map_voting_tab._current_map
        self.auto_balance_panel.vote_active_source = lambda: self.map_voting_tab._vote_active

        # Balance by rating: the ratings and the round's age come from the Match records
        # box (made further down), the time left from the server's GameTime.
        def _balance_records(method, *args):
            panel = getattr(self, "match_records_panel", None)
            return getattr(panel, method)(*args) if panel is not None else None

        self.auto_balance_panel.rating_source = lambda name: _balance_records("balance_rating", name)
        self.auto_balance_panel.has_ratings_source = lambda: bool(_balance_records("has_ratings"))
        self.auto_balance_panel.round_source = lambda: _balance_records("round_now")
        self.auto_balance_panel.round_state_source = lambda: _balance_records("round_state")
        self.auto_balance_panel.arrived_source = lambda name: _balance_records("arrived", name)
        self.auto_balance_panel.joining_source = lambda name: _balance_records("joining", name)

        def _balance_score_kept():
            keeper = getattr(getattr(self, "keep_stats_panel", None), "keeper", None)
            return bool(keeper is not None and keeper.keep_on_team_change)

        def _balance_helper_line(name, text, everyone):
            return self._helper_line(name, text, chat_out.BALANCE, everyone=everyone,
                                     context="Auto-balance line")

        self.auto_balance_panel.score_kept_source = _balance_score_kept
        # Coloured lines through the chat helper: to the moved player only, and to everybody.
        self.auto_balance_panel.private_source = lambda name, text: _balance_helper_line(name, text, False)
        self.auto_balance_panel.broadcast_source = lambda name, text: _balance_helper_line(name, text, True)
        self.auto_balance_panel.minutes_left_source = lambda: web_state.parse_gametime(
            (getattr(self.server, "game_settings", None) or {}).get("gametime"))[0]
        self.players_tab.balance_layout.addWidget(self.auto_balance_panel)
        self.mods_tab.auto_balance_panel = self.auto_balance_panel     # !autobalance / !mmrbalance
        # !reload = the Rescan Maps button (None when the Missions page did not load)
        self.mods_tab.reload_maps = getattr(self.missions_tab, "rescan_from_chat", None)

        # Stats back for a player who drops and rejoins.
        def _keep_stats_log(text):
            wire_log(f"[KEEP STATS] {text}")
            self.server._log(f"Keep stats: {text}")

        self.keep_stats_panel = KeepStatsPanel(
            os.path.dirname(str(self.runtime.path("wolfrat_keep_stats.json"))),
            log=_keep_stats_log,
            restored=self.spree_tab.note_stats_restored,
        )
        self.players_tab.stats_layout.addWidget(self.keep_stats_panel)
        self.weather_tab.add_server_ticker(self.keep_stats_panel)

        # Shorter end-of-map scoreboard (scoreboard_time.py), Settings tab under Limits & Timers.
        def _scoreboard_time_log(text):
            wire_log(f"[SCOREBOARD TIME] {text}")
            self.server._log(f"End of map scoreboard: {text}")

        self.scoreboard_time_panel = ScoreboardTimePanel(
            os.path.dirname(str(self.runtime.path("wolfrat_scoreboard_time.json"))),
            log=_scoreboard_time_log,
        )
        # left_col ends with its stretch: go just above it
        self.settings_tab.left_col.insertWidget(
            max(0, self.settings_tab.left_col.count() - 1), self.scoreboard_time_panel
        )
        self.weather_tab.add_server_ticker(self.scoreboard_time_panel)

        # Lifetime stats, XP and ranks (career.py), fed by the same once-a-second read.
        def _career_log(text):
            wire_log(f"[CAREER] {text}")

        def _career_announce(text):
            if manual_mode.skip("Rank announcements"):
                return
            self.mods_tab._send_mod_chat(text, "Rank up announcement")

        def _career_tone(name, text):
            # True = handled: sent with the sound, or skipped like the announcement.
            if manual_mode.skip("Rank announcements"):
                return True
            sent = self.rank_tone.queue_line(name, text)
            if sent:
                wire_log(f"[CAREER] rank up with sound for {name}: {text}")
            return sent

        self.career_panel = CareerPanel(
            os.path.dirname(str(self.runtime.path("wolfrat_career.json"))),
            log=_career_log,
            announce=_career_announce,
            chat_limit=chat_limit,
            colour=extended_chat,
            tone=_career_tone,
        )
        # The rank-up sound for the promoted player only (rank_tone.py).  The
        # same helper carries !mycmd's private answers, so it is loaded whether
        # or not the rank sound is ticked (the career panel still decides the
        # sound itself before it queues a rank-up line).
        def _rank_tone_log(text):
            # Once per server process (rank_tone.py): the Server page shows it
            # too, so the owner sees why !mycmd and the welcome are quiet
            # (2026-12-16).
            _career_log(text)
            if text.startswith(("rank sound ready", "rank sound unavailable")):
                try:
                    self.server_tab.log("Private lines and rank-up sound: " + text[len("rank sound "):])
                except Exception:
                    pass

        self.rank_tone = self._page("Rank sounds and private lines", lambda: rank_tone.RankTone(
            str(self.runtime.data_dir),
            enabled=lambda: True,
            quiet=manual_mode.quiet,
            log=_rank_tone_log,
        ), widget=False)
        self.weather_tab.add_server_ticker(self.rank_tone)
        # !mycmd: the answer goes to the one player through the helper, no sound.
        self.mods_tab.private_line = lambda name, text: self._helper_line(
            name, text, chat_out.REPLY, context="Private reply")
        # Without the helper: the same answer from the server script's fixed
        # lines, or a short 'can't send that privately' (2026-12-16).
        self.mods_tab.private_fallback = lambda name, lines: self._private_fallback(
            name, lines, "Private reply")
        self.mods_tab.private_note = lambda name: self._private_note(name, "Private reply")
        self.mods_tab.private_status = lambda: (
            self.rank_tone.status_text() if self.rank_tone is not None else "")
        # The private welcome too: the same helper, no sound, to the one player.
        self.messages_tab.private_welcome.send_private = (
            lambda name, text: self._helper_line(
                name, text, chat_out.WELCOME, context="Private welcome"))
        self.messages_tab.private_welcome.send_fallback = (
            lambda name: self._private_fallback(
                name, self._welcome_fixed_lines(), "Private welcome", chat_out.WELCOME)
            if self._welcome_fixed_lines() else False)
        self.messages_tab.private_welcome.helper_status = (
            lambda: self.rank_tone.status_text() if self.rank_tone is not None else "")
        self.messages_tab.private_welcome.why_not_sent = (
            lambda: getattr(self, "private_problem", ""))
        self.messages_tab.private_welcome.helper_ready = self.rank_tone.ready
        # Any tab can send one player a private line the same way (through the server).
        # Sent exactly as written and never held: the phone's private line (typed by
        # the admin) and other tabs' own private lines, which choose their own
        # colours and Manual mode checks, use this one.
        self.server._private_line = lambda name, text: self._helper_line(
            name, text, chat_out.KEEP, context="Private line", exempt=True)
        self.server._private_line_ready = self.rank_tone.ready
        # Killing sprees, spree ended and lead lines: to everyone through the same
        # helper, in colour, 118 characters on any server (Dale 2026-11-29).
        # Folded to what the game can show like every other helper line (a
        # typed curly apostrophe arrived as '?', 10 #11); the tab holds its own
        # lines in Manual mode before this.
        self.spree_tab.broadcast_line = lambda name, text: self._route_line(
            name, wire_text.fold(text), True)
        self.spree_tab.broadcast_ready = self.rank_tone.ready
        # Every other public line (app.say_public) goes the same way when it fits
        # one helper line (review 2026-12-15 pattern 3).
        chat_out.route.ready = self.rank_tone.ready
        chat_out.route.line = self._route_line
        chat_out.route.players = lambda: [
            str(p.get('name', '')) for p in (self.server.players or ())
            if str(p.get('id', '')) != '0']
        self.mods_tab.player_commands = lambda: mycmd.player_commands(
            vote=self.mods_tab._vote_enabled,
            skip=self.mods_tab._skip_enabled,
            switch=self.chatbot_tab.swap_trigger if self.chatbot_tab.auto_swap_enabled else None,
            mmr=bool(getattr(self, "match_records_panel", None) is not None
                     and self.match_records_panel.has_ratings()),
        )
        self.players_tab.stats_layout.addWidget(self.career_panel)

        # Match records for the player rating (mmr_collector.py): read-only, on its own thread.
        def _match_records_log(text):
            wire_log(f"[MATCHES] {text}")

        self.match_records_panel = MatchRecordsPanel(
            os.path.dirname(str(self.runtime.path("wolfrat_matches.json"))),
            log=_match_records_log,
            quiet=manual_mode.quiet,
        )
        # What Keep stats gives back is not earned again (kills counted twice, Dale 2026-12-22).
        _put_back = self.keep_stats_panel.keeper.notes
        if not page_guard.is_broken(_put_back):      # that box did not load: nothing is written back
            self.match_records_panel.collector.put_back_notes = _put_back
        self.players_tab.stats_layout.addWidget(self.match_records_panel)
        self.mods_tab.match_records_panel = self.match_records_panel      # !mmr

        # Global TAC MMR, stats and ranks (global_stats.py): two tick boxes and the hub key.
        def _global_log(text):
            wire_log(f"[GLOBAL] {text}")

        _collector = self.match_records_panel.collector

        def _server_pid():
            reader = getattr(_collector, "_reader", None)
            return getattr(reader, "pid", None) if reader is not None and reader.mem is not None else None

        self.global_stats_panel = GlobalStatsPanel(
            os.path.dirname(str(self.runtime.path("wolfrat_global.json"))),
            _collector.database_path,
            log=_global_log,
            server_pid=_server_pid,
            quiet=manual_mode.quiet,
            open_round=lambda: getattr(getattr(_collector, "_tracker", None), "round", None),
        )
        _collector.global_link = self.global_stats_panel.link
        self.career_panel.global_link = self.global_stats_panel.link
        self.players_tab.stats_layout.addWidget(self.global_stats_panel)
        self.players_tab.stats_layout.addStretch(1)
        self.keep_stats_panel.set_watcher(self.career_panel.observe)
        self.career_panel.memory_source = lambda: getattr(self.keep_stats_panel, "_reader", None)
        self.career_panel.waiting_reason = lambda: getattr(self.keep_stats_panel, "waiting_reason", "")
        self.mods_tab.career_panel = self.career_panel

        # Wire up cross-tab references
        self.missions_tab._main_window = self
        self.missions_store._missions_tab = self.missions_tab
        self.settings_tab.mods_tab = self.mods_tab
        self.mods_tab.messages_tab = self.messages_tab
        self.mods_tab.lag_comp_panel = self.lag_comp_panel
        self.settings_tab.load_vote_settings()
        self.settings_tab.load_skip_settings()

        # Connect MapVoting signals
        self.signals.missions_signal.connect(self.map_voting_tab.on_missions_updated)
        # review-1215: players' votes end at a map change (08 3.10); one vote at a
        # time between them and the end-of-match vote (13 #16); the map being
        # played from the server's memory when it is on this PC (13 #3).
        self.signals.missions_signal.connect(self.mods_tab.on_missions_updated)
        self.mods_tab.switch_word = self.chatbot_tab.live_switch_word   # 08 3.9
        self.map_voting_tab.player_vote_running = self.mods_tab.player_vote_running
        self.map_voting_tab.loaded_map = lambda: (
            self.weather_tab.loaded_map()
            if getattr(self, 'weather_tab', None) is not None else None)
        self.signals.missions_signal.connect(self.spree_tab.on_missions_updated)
        self.signals.settings_signal.connect(self.spree_tab.on_settings_updated)
        self.signals.chat_signal.connect(self.map_voting_tab.on_chat)
        self.signals.players_signal.connect(self.bans_tab.on_players)
        self.signals.players_signal.connect(self.now_playing_tab.on_players)
        self.signals.players_signal.connect(self.auto_balance_panel.on_players)
        self.signals.players_signal.connect(self.spree_tab.score_tick)
        self.signals.chat_signal.connect(self.auto_balance_panel.on_chat)
        self.signals.settings_signal.connect(self.auto_balance_panel.on_settings)
        self.signals.connected_signal.connect(self.auto_balance_panel.reset_chat)
        self.signals.chat_signal.connect(self.bans_tab.on_chat)
        self.signals.missions_signal.connect(self.bans_tab.on_missions_updated)
        self.signals.missions_signal.connect(self.weather_tab.on_missions_updated)
        self.signals.available_maps_signal.connect(self.weather_tab.refresh_maps)

        self.tabs.addTab(self.server_tab, "🖥️ Server")
        self.tabs.addTab(self.now_playing_tab, "🎯 Now Playing")
        self.tabs.addTab(self.console_tab, "👥 Console")
        self.tabs.addTab(self.players_tab, "👥 Players")
        self.tabs.addTab(self.missions_tab, "🗺️ Missions")
        self.tabs.addTab(self.settings_tab, "⚙️ Settings")
        self.tabs.addTab(self.weapons_tab, "🔫 Weapons")
        self.tabs.addTab(self.chatbot_tab, "💬 Chat Bot")
        self.tabs.addTab(self.messages_tab, "📢 Messages")
        self.tabs.addTab(self.spree_tab, "🔥 Sprees")
        self.tabs.addTab(self.mods_tab, "🛡️ Mods")
        self.tabs.addTab(self.bans_tab, "🚫 Bans")
        self.tabs.addTab(self.map_voting_tab, "🌐 Map Voting")
        self.tabs.addTab(self.weather_tab, "⛈️ Weather/Wildlife")
        self.tabs.addTab(self.web_admin_tab, "🌐 Web Admin")

        layout.addWidget(self.tabs)

        # Load available maps from persistent store (avoids server polling conflicts)
        self.missions_tab.load_available_from_store()

        # --- Status bar ---
        status_bar = QHBoxLayout()
        status_bar.setContentsMargins(4, 2, 4, 2)
        status_bar.setSpacing(0)

        self.status_connected_label = QLabel(" ● Disconnected ")
        self.status_connected_label.setStyleSheet("font-size: 9pt; color: #ff6040; padding: 2px 8px;")
        status_bar.addWidget(self.status_connected_label)

        self.status_manual_label = QLabel("")
        self.status_manual_label.setStyleSheet(
            "font-size: 9pt; font-weight: bold; color: #1a1000; background: #ff9040; padding: 2px 8px;")
        self.status_manual_label.setToolTip(
            "This WolfRAT only does what you click on this server. Change it on the Server tab.")
        self.status_manual_label.setVisible(False)
        status_bar.addWidget(self.status_manual_label)
        self._manual_mode_changed()

        sep1 = QLabel("│")
        sep1.setStyleSheet("color: #333; padding: 0 4px;")
        status_bar.addWidget(sep1)

        self.status_mode_label = QLabel(" Game: - ")
        self.status_mode_label.setStyleSheet("font-size: 9pt; color: #a89830; padding: 2px 8px;")
        status_bar.addWidget(self.status_mode_label)

        sep2 = QLabel("│")
        sep2.setStyleSheet("color: #333; padding: 0 4px;")
        status_bar.addWidget(sep2)

        self.status_map_label = QLabel(" Map: - ")
        self.status_map_label.setStyleSheet("font-size: 10pt; color: #ffff00; font-weight: bold; padding: 2px 8px;")
        status_bar.addWidget(self.status_map_label)

        sep_time = QLabel("│")
        sep_time.setStyleSheet("color: #333; padding: 0 4px;")
        status_bar.addWidget(sep_time)

        # Game time left, same numbers as the Settings tab, on every page.
        self.status_time_label = QLabel(" Time left: - ")
        self.status_time_label.setStyleSheet("font-size: 10pt; color: #40e040; font-weight: bold; padding: 2px 8px;")
        self.status_time_label.setToolTip("Game time left on this map / the time limit (server sends whole minutes)")
        status_bar.addWidget(self.status_time_label)

        sep3 = QLabel("│")
        sep3.setStyleSheet("color: #333; padding: 0 4px;")
        status_bar.addWidget(sep3)

        self.status_players_label = QLabel(" Players: 0 ")
        self.status_players_label.setStyleSheet("font-size: 9pt; color: #a89830; padding: 2px 8px;")
        status_bar.addWidget(self.status_players_label)

        sep4 = QLabel("│")
        sep4.setStyleSheet("color: #333; padding: 0 4px;")
        status_bar.addWidget(sep4)

        self.feedback_label = QLabel("")
        self.feedback_label.setStyleSheet("font-size: 9pt; color: #50ff50; padding: 2px 8px;")
        status_bar.addWidget(self.feedback_label, 1)  # stretch

        self.sync_led_label = QLabel("●")
        self.sync_led_label.setStyleSheet("font-size: 10pt; color: #444444; padding: 2px 4px;")
        self.sync_led_label.setToolTip("Server Sync Activity")
        status_bar.addWidget(self.sync_led_label)

        sep5 = QLabel("│")
        sep5.setStyleSheet("color: #333; padding: 0 4px;")
        status_bar.addWidget(sep5)

        self.web_led_label = QLabel(" ● Web: Off ")
        self.web_led_label.setStyleSheet("font-size: 9pt; color: #555; padding: 2px 8px;")
        self.web_led_label.setToolTip("Web Admin Server Status")
        status_bar.addWidget(self.web_led_label)

        self.mute_cb = QCheckBox(" Mute")
        self.mute_cb.setStyleSheet("font-size: 9pt; color: #6a6a20;")
        self.mute_cb.stateChanged.connect(lambda s: sounds.set_muted(s == 2))
        status_bar.addWidget(self.mute_cb)

        status_bar.addSpacing(10)

        ver_label = QLabel(f"v{version_text()} · Built by BadgerLove · FMJ Squad")
        ver_label.setStyleSheet("font-size: 9pt; color: #444;")
        status_bar.addWidget(ver_label)

        self.update_btn = QPushButton("Check for Updates")
        self.update_btn.setStyleSheet("font-size: 8pt; padding: 2px 8px; background: #222; border: 1px solid #444; border-radius: 3px;")
        self.update_btn.clicked.connect(self._check_for_updates)
        status_bar.addWidget(self.update_btn)

        status_widget = QWidget()
        status_widget.setLayout(status_bar)
        status_widget.setStyleSheet("background-color: #0a0a00; border-top: 1px solid #1a1a00;")
        layout.addWidget(status_widget)

    def start(self):
        """Begin explicitly permitted external startup behavior."""

        if self._started:
            return
        self._started = True
        self._web_led_timer.start(100)
        self.memory_feed.start()
        self._chat_source_timer.start(2000)
        self.match_records_panel.start()
        self.global_stats_panel.start()
        if self.runtime.web_autostart_enabled:
            self.web_admin_tab.start_configured_server()
        if self.runtime.auto_connect_enabled:
            self._autoconnect_timer.start(500)
        if self.broken_pages:
            schedule_once(self, 0, self._show_broken_pages)
        try:
            self._check_last_update()
        except Exception as error:
            wire_log(f"Update: could not check the last update: {error}")
        # Check for updates in background (non-blocking, silent if up to date).
        # Not in an isolated run (tests, the smoke check): no outside contact there.
        if self.runtime.auto_connect_enabled or self.runtime.telemetry_enabled:
            schedule_once(self, 2000, self._auto_check_updates)

    def _helper_line(self, name, text, tone, *, everyone=False, context="Private line",
                     exempt=False):
        """One line through the chat helper (rank_tone): in its tone's colour
        when it has none of its own (``chat_out.KEEP`` = as written), folded to
        what the game can show, and held in Manual mode like any automatic
        line unless ``exempt`` (review 2026-12-15 patterns 3, 6, 10).  False =
        not sent (the caller says so or falls back; ``private_problem`` says
        why in plain words, 09 #14)."""
        if manual_mode.held(context, exempt=exempt):
            self.private_problem = "held: Manual mode"
            return False
        helper = getattr(self, "rank_tone", None)
        if helper is None:
            self.private_problem = "the private-line helper could not start (see the Server tab)"
            return False
        line = wire_text.fold(chat_out.coloured(text, tone))
        sent = bool(helper.queue_line(name, line, tone=-1, everyone=everyone))
        if sent and everyone:
            self._feed_own_line(line)       # Dale 2026-12-18: shown on the phone too
        self.private_problem = "" if sent else (
            getattr(helper, "last_problem", "") or "the private-line helper did not take it")
        return sent

    # ---- fixed private lines while the helper is not in the server ---------
    # 2026-12-16 (!mycmd silent on NY): the TAC mod's onHook held the game call
    # the helper needs.  !mycmd, !mmr and the private welcome then come from a
    # small table of fixed lines in the server script (whisper.py): at most 63
    # characters a line, live from the next map, never text the running map
    # did not compile.
    PRIVATE_NOTE = "Can't send that privately right now, sorry."

    @staticmethod
    def _fixed_lines(lines, tone) -> tuple:
        """Lines as the script table holds them: coloured like the helper's."""
        return tuple(wire_text.fold(chat_out.coloured(str(line), tone)) for line in lines)

    def _welcome_fixed_lines(self) -> tuple:
        """The private welcome as fixed lines, or () when it has none that the
        script can hold (a {player} name or a line over 63 characters)."""
        panel = getattr(getattr(self, "messages_tab", None), "private_welcome", None)
        return private_welcome.script_lines(getattr(panel, "settings", None))

    def _mycmd_fixed_lines(self, rank) -> tuple:
        mods = self.mods_tab
        source = getattr(mods, "player_commands", None)
        players = source() if source is not None else list(mycmd.PLAYER_COMMANDS)
        return self._fixed_lines(mycmd.reply_lines(rank, players, whisper.LINE_LIMIT),
                                 chat_out.REPLY)

    def _private_table(self):
        """The fixed lines the server script should hold: () while the helper
        works, the table while it is refused, None while that is not known
        yet (Manual mode, starting, no server): the file is left as it is."""
        helper = getattr(self, "rank_tone", None)
        if helper is None or manual_mode.quiet():
            return None
        if helper.ready():
            return ()
        if not helper.problem:
            return None
        entries = [("note", self._fixed_lines([self.PRIVATE_NOTE], chat_out.REPLY))]
        welcome = self._welcome_fixed_lines()
        if welcome:
            entries.append(("welcome", welcome))
        entries.append(("mycmd", self._mycmd_fixed_lines(None)))
        for rank in self.mods_tab.roster.ranks():
            entries.append((f"mycmd {rank.name}", self._mycmd_fixed_lines(rank)))
        return whisper.clean_table(entries)

    def _private_table_refresh(self) -> None:
        """Every 5 s: keep the table in server.wac's whisper block in step
        with the helper and what the answers are now; learn what it holds."""
        folder = self.weather_tab._server_dir()
        if not folder or not whisper.installed(folder):
            return                         # not linked: WolfRAT does not touch server.wac
        table = self._private_table()
        result = whisper.install(folder, table)
        _number, current = whisper.read_table(folder)
        self.whisperer.learn_table(current)
        if result != "unchanged":
            text = (f"Fixed private lines ({len(current)}) put in the server script for "
                    "!mycmd, !mmr and the welcome while WolfRAT's private-line helper is "
                    "not in the server - they work from the next map." if current else
                    "Fixed private lines taken out of the server script: the private-line "
                    "helper is in the server again.")
            wire_log(f"[WHISPER] {text}")
            self.server_tab.log(text)

    def _private_fallback(self, name, lines, context, tone=chat_out.REPLY) -> bool:
        """``lines`` to ``name`` from the script's fixed table, held in Manual
        mode like the helper's own line.  False: not in the table the map runs."""
        if manual_mode.held(context):
            return False
        whisperer = getattr(self, "whisperer", None)
        if whisperer is None:
            return False
        return bool(whisperer.whisper_lines(name, self._fixed_lines(lines, tone)))

    def _private_note(self, name, context) -> bool:
        """The one fixed 'can't send that privately' line, so a player is not
        met with silence."""
        return self._private_fallback(name, [self.PRIVATE_NOTE], context)

    # ---- Manual mode ----------------------------------------------------
    def _manual_mode_before_connect(self, host, port):
        # Tests and the smoke run cannot answer a question: they stay Full.
        can_ask = self.runtime.auto_connect_enabled or self.runtime.telemetry_enabled
        manual_mode.state.begin_connect(host, port, can_ask=can_ask)

    def _manual_mode_session_ready(self):
        """Connecting thread, logged in, nothing read yet: a server on this
        PC is never asked about, so settle that before the first poll.

        Unless another WolfRAT on this PC is already connected to the same
        server process (two folders): then this one is asked, like one on
        another PC (review 2026-12-15, pattern 5)."""
        pid = server_process.server_pid()
        shared = False
        if pid is not None:
            shared = not single_instance.claim_server(pid)
        elif server_process.on_another_pc():
            single_instance.release_server()
        self._server_shared_pid = pid if shared else None
        manual_mode.state.resolve(pid is not None and not shared)

    def _manual_mode_connected(self):
        state = manual_mode.state
        if state.mode == manual_mode.MANUAL:
            self.server_tab.log(
                "Manual mode: this WolfRAT only does what you click on this server. "
                "Change it on the Server tab.")
        elif state.mode == manual_mode.UNDECIDED:
            if state.key in self._manual_mode_asked:
                # Asked once this run already (Dale 2026-12-16, 06 M6): no
                # question at every map change, one log line instead.
                self.server_tab.log(
                    "Automatic features are still paused: answer the Manual mode "
                    "question with the button on the Server tab.")
                return
            if getattr(self, "_server_shared_pid", None) is not None:
                self.server_tab.log(
                    "Another WolfRAT on this PC is already connected to this server: "
                    "automatic features are paused until you answer.")
            else:
                self.server_tab.log(
                    "Connected from another PC: automatic features are paused until you answer.")
            schedule_once(self, 400, self._manual_mode_ask)

    def _manual_mode_ask(self, by_hand=False):
        state = manual_mode.state
        if self._manual_mode_dialog_open or not state.key:
            return
        if not by_hand and state.mode != manual_mode.UNDECIDED:
            return
        if not by_hand:
            if state.key in self._manual_mode_asked:
                return                      # once per run per server (06 M6)
            self._manual_mode_asked.add(state.key)
        self._manual_mode_dialog_open = True
        try:
            shared = getattr(self, "_server_shared_pid", None)
            reason = None if by_hand or shared is None else (
                f"Another WolfRAT on this PC is already connected to this server "
                f"({state.key}, game server process {shared}).")
            dialog = ManualModeDialog(state.key, self, by_hand=by_hand, reason=reason)
            dialog.exec()
            choice = dialog.choice
        except Exception as error:          # the question must never take WolfRAT down
            self.server_tab.log(f"Could not show the Manual mode question: {error}")
            choice = None
        finally:
            self._manual_mode_dialog_open = False
        if choice is None:
            if state.mode == manual_mode.UNDECIDED:
                self.server_tab.log(
                    "No answer: automatic features stay paused. Answer on the Server tab.")
            return
        if choice == state.mode:
            return
        self._manual_mode_switch(choice)

    def _manual_mode_switch(self, mode):
        from wolfrat.manual_mode_panel import ASK
        if mode == ASK:
            self._manual_mode_ask(by_hand=True)
            return
        manual_mode.state.choose(mode)
        if mode == manual_mode.MANUAL:
            self.server_tab.log(
                "Manual mode ON for this server: nothing is sent unless you click it.")
        else:
            self.server_tab.log(
                "Full mode for this server: automatic features work as normal.")

    def _now_playing_info(self) -> dict:
        """What the admin port knows about the running map, for the Now Playing tab."""
        sm = self.server
        entries = tuple(sm.mission_entries or ())
        current = web_state.current_entry(entries)
        upcoming, guessed = web_state.next_entry(entries)

        def title(entry):
            if entry is None:
                return None
            try:
                found = self.missions_tab._find_display_name(entry.filename)
            except Exception:
                found = None
            return found or web_state.plain_map_name(entry.filename)

        left, limit = web_state.parse_gametime((sm.game_settings or {}).get("gametime"))
        connected = bool(sm.is_connected)
        server_tab = getattr(self, "server_tab", None)
        reconnecting = (not connected and server_tab is not None
                        and (getattr(server_tab, "_reconnect_attempts", 0) or 0) > 0)

        def title_of(filename):
            try:
                found = self.missions_tab._find_display_name(filename)
            except Exception:
                found = None
            return found or web_state.plain_map_name(filename)

        return {
            "connected": connected,
            "reconnecting": reconnecting,
            "title_of": title_of,
            "map_title": title(current),
            "map_file": current.filename if current is not None else None,
            "next_title": title(upcoming),
            "next_guessed": guessed,
            "left_min": left,
            "limit_min": limit,
        }

    def _manual_mode_changed(self):
        panel = getattr(self, "manual_mode_panel", None)
        if panel is not None:
            panel.refresh()
        if manual_mode.quiet():
            # Votes already running when Manual mode starts end here (06 M1,
            # 13 #12); one the admin started by hand on the Map Voting tab runs on.
            for tab, method in (("mods_tab", "stop_votes_for_manual_mode"),
                                ("map_voting_tab", "stop_for_manual_mode")):
                stop = getattr(getattr(self, tab, None), method, None)
                if stop is not None:
                    try:
                        stop()
                    except Exception as error:     # never breaks the switch
                        wire_log(f"[MANUAL MODE] {method} failed: {error}")
        # Status lines that say 'on' get '(held: Manual mode)' (06-settings M5)
        for owner, method in (("auto_balance_panel", "refresh_status"),
                              ("bans_tab", "refresh_idle_status"),
                              ("messages_tab", "refresh_recur_status")):
            refresh = getattr(getattr(self, owner, None), method, None)
            if refresh is not None:
                try:
                    refresh()
                except Exception as exc:          # a status line never takes the window down
                    wire_log(f"[MANUAL] {owner} status: {exc}")
        label = getattr(self, "status_manual_label", None)
        if label is not None:
            mode = manual_mode.state.mode
            label.setVisible(mode != manual_mode.FULL)
            label.setText({manual_mode.MANUAL: " MANUAL ",
                           manual_mode.UNDECIDED: " PAUSED "}.get(mode, ""))

    def _refresh_web_led(self):
        self.update_web_led(self.web_server.is_running)

    def _refresh_chat_source(self):
        try:
            self.server_tab.set_chat_source(getattr(self.memory_feed, "status", None))
        except Exception as exc:                  # a status line never takes the window down
            wire_log(f"[MEMFEED] status line: {exc}")

    def set_connected(self, connected, text="Connected"):
        if connected:
            self.status_connected_label.setText(" ● Connected ")
            self.status_connected_label.setStyleSheet("font-size: 9pt; color: #50ff50; padding: 2px 8px;")
        else:
            # The text was ignored: the bar never said 'Reconnecting'
            # (review 2026-12-15, Server 38).
            self.status_connected_label.setText(f" ● {text or 'Disconnected'} ")
            self.status_connected_label.setStyleSheet("font-size: 9pt; color: #ff6040; padding: 2px 8px;")

    def _auto_connect_last(self):
        """On startup, load last server and auto-connect."""
        if self.server_tab._load_last_server():
            self.server_tab.log("Auto-connecting to last server...")
            self.server_tab._do_connect()

    def show_feedback(self, msg):
        """Show temporary feedback message in status bar."""
        self.feedback_label.setText(msg)
        self._feedback_timer.start(3000)

    def _clear_feedback(self):
        self.feedback_label.setText("")

    # ---- Auto-updater ---------------------------------------------------

    _VERSION_URL = "https://fmj-squad.com/version.json"
    _CURRENT_VERSION = VERSION     # what the update check compares

    @staticmethod
    def _is_newer(latest: str, current: str) -> bool:
        """Numeric compare. As text, '2.5.10' sorts below '2.5.9', which hid v2.5.10."""
        import re

        def parts(version):
            return tuple(int(n) for n in re.findall(r'\d+', str(version)))
        return parts(latest) > parts(current)

    def _auto_check_updates(self):
        """Silent startup check — only pop up if update available."""
        self._run_version_check(manual=False)

    def _check_for_updates(self):
        """Manual check — show popup either way."""
        self._run_version_check(manual=True)

    def _run_version_check(self, manual):
        """version.json is fetched on a worker; the answer comes back by signal
        (17-core fault 18: the window froze for 5-20 s on a slow site)."""
        if self._shutdown or self._version_checking:
            return
        self._version_checking = True
        if manual:
            try:
                self.update_btn.setEnabled(False)
                self.update_btn.setText("Checking...")
            except Exception:
                pass
        threading.Thread(
            target=_fetch_version_json,
            args=(self._VERSION_URL, self._version_signals, manual),
            name="wolfrat-version-check", daemon=True,
        ).start()

    def _version_check_done(self):
        self._version_checking = False
        try:
            self.update_btn.setEnabled(True)
            self.update_btn.setText("Check for Updates")
        except Exception:
            pass

    def _on_version_answer(self, data, manual):
        self._version_check_done()
        if self._shutdown:
            return
        wolfrat_data = data.get('wolfrat', {}) if isinstance(data, dict) else {}
        if not isinstance(wolfrat_data, dict):
            wolfrat_data = {}
        latest_version = wolfrat_data.get('version', self._CURRENT_VERSION)
        if self._is_newer(latest_version, self._CURRENT_VERSION):
            self._show_update_dialog(wolfrat_data, latest_version)
        elif manual:
            QMessageBox.information(self, 'Up to Date', 'You are running the latest version of WolfRAT.')

    def _on_version_failed(self, error, manual):
        self._version_check_done()
        if manual and not self._shutdown:
            QMessageBox.warning(self, 'Update Check Failed', f'Could not check for updates.\n\nError: {error}')

    def _show_update_dialog(self, wolfrat_data, latest_version):
        """Show the update dialog with scrollable changelog."""
        from PyQt6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout

        dlg = QDialog(self)
        dlg.setWindowTitle('Update Available')
        dlg.setMinimumSize(450, 350)
        dlg.setMaximumSize(600, 500)
        dlg.resize(500, 400)
        layout = QVBoxLayout(dlg)

        header = QLabel('A new version of WolfRAT is available!')
        header.setStyleSheet('font-weight: bold; font-size: 11pt; color: #e8c840;')
        layout.addWidget(header)

        versions = QLabel(f'Current: v{self._CURRENT_VERSION}    \u2192    Latest: v{latest_version}')
        versions.setStyleSheet('color: #a89830; font-size: 10pt;')
        layout.addWidget(versions)

        changelog = QTextEdit()
        changelog.setReadOnly(True)
        changelog.setPlainText(wolfrat_data.get('notes', 'No changelog available.'))
        changelog.setStyleSheet(
            "font-family: 'Segoe UI', Arial; font-size: 9pt; color: #e8c840; "
            "background-color: #050500; border: 1px solid #1a1a00; padding: 6px;"
        )
        layout.addWidget(changelog, 1)

        question = QLabel('Would you like to download and install it now?')
        question.setStyleSheet('color: #e8c840; font-size: 10pt; padding-top: 6px;')
        layout.addWidget(question)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        yes_btn = QPushButton('Yes')
        yes_btn.setMinimumWidth(80)
        yes_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(yes_btn)
        no_btn = QPushButton('No')
        no_btn.setMinimumWidth(80)
        no_btn.clicked.connect(dlg.reject)
        btn_row.addWidget(no_btn)
        layout.addLayout(btn_row)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._start_update_download(
                wolfrat_data.get('exe_url', 'https://fmj-squad.com/downloads/WolfRAT2.exe'),
                wolfrat_data,
            )

    def _update_folder(self):
        """Where the update is downloaded: next to the exe (same drive as the swap,
        no Windows user name in the path); the data folder when run from source."""
        if getattr(sys, 'frozen', False):
            return os.path.dirname(os.path.abspath(sys.executable))
        return str(self.runtime.data_dir)

    def _start_update_download(self, url, wolfrat_data=None):
        if not url:
            QMessageBox.warning(self, 'Error', 'No download URL provided in the update config.')
            return
        if self.dl_worker is not None and self.dl_worker.isRunning():
            return
        busy = self._busy_on_server_text()
        if busy and QMessageBox.question(
                self, 'Update WolfRAT',
                f"{busy}\n\nUpdating closes WolfRAT, which stops it half way. Update anyway?",
        ) != QMessageBox.StandardButton.Yes:
            return

        from PyQt6.QtWidgets import QProgressDialog
        self.progress_dialog = QProgressDialog('Downloading update...', 'Cancel', 0, 100, self)
        self.progress_dialog.setWindowTitle('Updating WolfRAT')
        self.progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.progress_dialog.setAutoClose(False)
        self.progress_dialog.show()

        expected_size, expected_sha256 = update_swap.expected_from(wolfrat_data)
        dest_path = os.path.join(self._update_folder(), update_swap.UPDATE_FILE)

        self.dl_worker = DownloadWorker(url, dest_path, expected_size, expected_sha256)
        self.dl_worker.progress.connect(self._on_download_progress)
        self.dl_worker.finished.connect(self._on_download_finished)
        self.dl_worker.error.connect(self._on_download_error)
        self.progress_dialog.canceled.connect(self.dl_worker.cancel)
        self.dl_worker.start()

    def _on_download_progress(self, percent):
        dialog = getattr(self, 'progress_dialog', None)
        if dialog is None:
            return
        if percent < 0:
            dialog.setRange(0, 0)           # no length from the server: a moving bar
        else:
            dialog.setValue(percent)

    def _close_progress_dialog(self):
        dialog = getattr(self, 'progress_dialog', None)
        if dialog is None:
            return
        try:
            dialog.canceled.disconnect()    # closing the box must not count as Cancel
        except (TypeError, RuntimeError):
            pass
        dialog.close()

    def _on_download_error(self, err):
        self._close_progress_dialog()
        QMessageBox.warning(self, 'Download Failed', f'Failed to download update:\n\n{err}')

    def _on_download_finished(self, dest_path):
        self._close_progress_dialog()

        if not getattr(sys, 'frozen', False):
            QMessageBox.information(self, 'Update', 'Update downloaded! (Running from source, skipping update).')
            return

        current_exe = os.path.abspath(sys.executable)
        exe_dir = os.path.dirname(current_exe)
        bat_path = os.path.join(exe_dir, update_swap.BATCH_NAME)

        # Paths go to cmd as environment variables, never as batch text
        # (update_swap.py: a u-umlaut or % in a folder name stopped the swap).
        try:
            update_swap.write_batch(bat_path)
        except OSError as error:
            QMessageBox.warning(
                self, 'Update not applied',
                f"WolfRAT could not write in its own folder ({exe_dir}): {error}\n\n"
                "If WolfRAT is in Program Files, move it to a folder you own (or run it "
                "as administrator once), then update again. Nothing was changed.")
            return

        import subprocess
        # CREATE_NO_WINDOW only. Combining it with DETACHED_PROCESS stops the
        # batch completing (proven by test: swapped=False with DETACHED).
        # Scrub PyInstaller bootloader env vars before spawning: cmd inherits
        # _PYI_APPLICATION_HOME_DIR (et al) from THIS process, pointing at our
        # _MEIxxxxx temp dir, which is deleted when we exit. The relaunched exe
        # would read the stale var and die at the bootloader with
        # "Failed to load Python DLL ...Temp\_MEIxxxxx\python311.dll"
        # (proven by standalone harness, 2026-08-31).
        clean_env = {
            k: v for k, v in os.environ.items()
            if not (k.startswith('_PYI') or k.startswith('_MEI'))
        }
        env = update_swap.update_env(
            clean_env, new_path=dest_path, exe_path=current_exe, batch_path=bat_path)
        try:
            subprocess.Popen(
                update_swap.batch_command(),
                creationflags=subprocess.CREATE_NO_WINDOW,
                env=env
            )
        except OSError as error:
            QMessageBox.warning(
                self, 'Update not applied',
                f"WolfRAT could not start the update step: {error}\n\nNothing was changed.")
            return
        wire_log('Update: exiting for swap')
        self._closing_for_update = True
        QApplication.quit()

    def flash_sync_led(self):
        """Flash the sync LED green to indicate server data reception."""
        if hasattr(self, 'sync_led_label'):
            self.sync_led_label.setStyleSheet("font-size: 10pt; color: #50ff50; padding: 2px 4px;")
            self._sync_led_timer.start(300)

    def _clear_sync_led(self):
        self.sync_led_label.setStyleSheet(
            "font-size: 10pt; color: #444444; padding: 2px 4px;"
        )

    def update_web_led(self, running):
        """Update the web server status LED in the status bar."""
        if hasattr(self, 'web_led_label'):
            if running:
                self.web_led_label.setText(" ● Web: On ")
                self.web_led_label.setStyleSheet("font-size: 9pt; color: #50ff50; padding: 2px 8px;")
            else:
                self.web_led_label.setText(" ● Web: Off ")
                self.web_led_label.setStyleSheet("font-size: 9pt; color: #555; padding: 2px 8px;")


    def update_status_time(self, settings):
        """Status bar time left, from GameTime = "remaining/total" minutes."""
        if not hasattr(self, 'status_time_label'):
            return
        raw = str(settings.get('gametime', '')) if settings else ''
        remaining, slash, total = raw.partition('/')
        try:
            text = f" Time left: {int(float(remaining))}m / {int(float(total))}m " if slash else " Time left: - "
        except ValueError:
            text = " Time left: - "
        self.status_time_label.setText(text)

    def _start_map_weapons(self):
        """Map Weapons: each map loads with its own weapons (Weapons tab)."""
        calls = map_weapons.ServerWeapons(self.server)
        self.map_weapons = map_weapons.MapWeaponsKeeper(
            self.runtime.path("wolfrat_map_weapons.json"),
            list_weapons=calls.list_weapons,
            set_all=calls.set_all,
            set_one=calls.set_one,
            log=lambda text: self.server._log(text),
            status=lambda text: self.weapons_tab.map_status_signal.emit(text),
        )
        self.weapons_tab.attach_map_weapons(
            self.map_weapons, display_name=self.missions_tab._find_display_name,
            map_list=lambda: [(m.get('file', ''), m.get('name', ''))
                              for m in self.missions_store._data.get('available', [])],
            loaded_map=lambda: (self.weather_tab.loaded_map()
                                if getattr(self, 'weather_tab', None) is not None else None))
        self.signals.missions_signal.connect(self.weapons_tab.on_missions_updated)
        self.signals.connected_signal.connect(self.map_weapons.on_connected)
        # The next map's weapons go on before it loads (players' weapon menus
        # are fixed at load): before WolfRAT's own MISSION CYCLE ...
        self.server.before_cycle = self.map_weapons.steps_before_cycle
        # ... and when a round ends by itself (server memory, same PC only).
        self._round_over_seen = None
        self._round_over_timer = QTimer(self)
        self._round_over_timer.timeout.connect(self._watch_round_over)
        self._round_over_timer.start(1000)

    def _watch_round_over(self):
        keeper = self.map_weapons
        weather_tab = getattr(self, "weather_tab", None)
        if keeper is None or weather_tab is None or not keeper.config.enabled:
            self._round_over_seen = None
            return
        raw = weather_tab.read_server(map_weapons.ROUND_OVER_FLAG, 4)
        if not raw or len(raw) != 4:
            self._round_over_seen = None
            return
        over = int.from_bytes(raw, "little") != 0
        if over and self._round_over_seen is False:
            wire_log(f"[MAP WEAPONS] round over on {keeper.current_map} - next map {keeper.next_map}")
            keeper.round_over()
        self._round_over_seen = over

    def _update_status_bar(self, state):
        mode = state.get("mode", "")
        self.status_mode_label.setText(f" Game: {mode} " if mode else " Game: - ")

        # When map changes, update the status bar directly from the mission cycle parser
        # The true name is pushed by MissionsTab, but we can safely fallback to state if needed.

    def shutdown(self):
        """Release every application-owned resource. Safe to call repeatedly."""

        if self._shutdown:
            return
        self._shutdown = True
        # Remember the window's size/place for next time (first, while the
        # window is still whole).
        try:
            window_size.save(
                self.runtime.path(window_size.FILENAME), window_size.capture(self)
            )
        except Exception as error:
            wire_log(f"Could not save the window size: {error}")
        # Gone from the screen at once; the waits below (connection, web server,
        # telemetry) then never look like a hung window (17-core fault 23).
        try:
            self.hide()
        except Exception:
            pass
        for timer in self.findChildren(QTimer):
            timer.stop()

        cleanups = [
            ("global TAC numbers", self.global_stats_panel.shutdown),
            ("match records", self.match_records_panel.shutdown),
            ("server memory feed", self.memory_feed.stop),
            ("retail connection", self.server_tab.shutdown),
            ("web server", self.web_server.stop),
            ("stats database", self.stats_store.close),
            ("career database", self.career_panel.shutdown),
            # the player history's 'last seen' times (written every 5 min, 12-bans 3.8)
            ("bans and player history", self.bans_tab.shutdown),
            # what auto-tune per player has learned (saved at most once a minute)
            ("lag comp auto-tune", self.lag_comp_panel.shutdown),
            # its worker thread (17-core fault 22: close() had no caller)
            ("map weapons", self._close_map_weapons),
            ("update download", self._stop_update_download),
        ]
        if self.runtime.telemetry_enabled:
            from wolfrat import bstats

            # Daemon threads: wait half a second at most, not up to 6 s each.
            cleanups.append(("telemetry", lambda: bstats.bstats_stop(join_timeout=0.5)))

        for label, cleanup in cleanups:
            try:
                cleanup()
            except Exception as error:
                wire_log(f"Shutdown could not stop {label}: {error}")

    def _close_map_weapons(self):
        keeper = getattr(self, "map_weapons", None)
        if keeper is not None and not page_guard.is_broken(keeper):
            keeper.close()

    def _stop_update_download(self):
        worker = self.dl_worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            worker.wait(1000)

    def _busy_on_server_text(self):
        """What WolfRAT is still putting on the server (a map list, a weapon set),
        or None (17-core fault 22)."""
        parts = []
        try:
            feed = self.missions_tab._feed_busy_text()
        except Exception:
            feed = None
        if isinstance(feed, str) and feed:
            parts.append(feed)
        keeper = getattr(self, "map_weapons", None)
        applying = getattr(keeper, "applying", None) if keeper is not None else None
        if isinstance(applying, str) and applying:
            parts.append(f"WolfRAT is still setting the weapons for {applying}.")
        return " ".join(parts) or None

    def closeEvent(self, event):
        """Clean shutdown. Asks first while a map list or a weapon set is still
        going onto the server (closing would leave it half done)."""

        if not self._shutdown and not self._closing_for_update:
            busy = self._busy_on_server_text()
            if busy and QMessageBox.question(
                    self, 'Close WolfRAT',
                    f"{busy}\n\nClosing now stops it half way, and the server keeps what it "
                    "got so far. Close anyway?",
            ) != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.shutdown()
        event.accept()


def _set_dark_title_bar(window):
    """Enable dark title bar on Windows 10/11."""
    try:
        import ctypes
        hwnd = int(window.winId())
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(ctypes.c_int(1)), ctypes.sizeof(ctypes.c_int)
        )
    except Exception:
        pass  # Not on Windows or API not available


def start_desktop(
    app: QApplication,
    runtime: DesktopRuntime | None = None,
) -> MainWindow:
    """Construct, show, and start the desktop through one lifecycle seam."""

    runtime = runtime or DesktopRuntime.production()
    app.setStyleSheet(DARK_STYLE)
    app.setApplicationName(f"WolfRAT {VERSION}")
    sounds.set_enabled(runtime.audio_enabled)
    if runtime.audio_enabled:
        sounds.initialize()

    window = MainWindow(runtime)
    app.aboutToQuit.connect(window.shutdown)
    _set_dark_title_bar(window)
    window.show()
    # Settings files that could not be read: one non-modal message, then
    # held saves go ahead (review-1215 17-core pattern 1).
    from wolfrat import file_notice
    window._file_notice = file_notice.attach(window)
    window.start()
    return window


def schedule_desktop_smoke(
    app: QApplication,
    window: MainWindow,
    *,
    delay_ms: int = 750,
    exit_app: bool = False,
):
    """Verify a real desktop instance and write a machine-readable result."""

    result_path = window.runtime.path("wolfrat_smoke.json")

    def finish():
        try:
            package_dir = os.path.dirname(__file__)
            expected_routes = {
                "/",
                "/api/auth",
                "/api/status",
                "/static/style.css",
                "/static/app.js",
            }
            try:
                application = window.web_server.application
                actual_routes = {
                    route.resource.canonical
                    for route in application.router.routes()
                }
                web_application_available = expected_routes <= actual_routes
            except Exception:
                web_application_available = False
            resources = {
                "icon": os.path.isfile(
                    os.path.join(package_dir, "icon.ico")
                ),
                "web_templates": all(
                    os.path.isfile(
                        os.path.join(
                            package_dir,
                            "web_templates",
                            filename,
                        )
                    )
                    for filename in ("index.html", "style.css", "app.js")
                ),
                "sounds": all(
                    os.path.isfile(
                        os.path.join(package_dir, "sounds", filename)
                    )
                    for filename in (
                        "click.wav",
                        "connect.wav",
                        "disconnect.wav",
                        "warning.wav",
                    )
                ),
                "web_application": web_application_available,
            }
            checks = {
                "tab_count": window.tabs.count() == 15,
                "web_stopped": not window.web_server.is_running,
                "retail_disconnected": not window.server.is_connected,
                **resources,
                # The page guard lets the window open with a broken page; the
                # build check must still fail on one.
                "pages_built": not window.broken_pages,
            }
            payload = {
                "ok": all(checks.values()),
                "tab_count": window.tabs.count(),
                "broken_pages": [entry[0] for entry in window.broken_pages],
                "resources": resources,
                "checks": checks,
            }
        except BaseException as error:
            payload = {
                "ok": False,
                "error": f"{type(error).__name__}: {error}",
            }
        try:
            result_path.write_text(
                json.dumps(payload, indent=2),
                encoding="utf-8",
            )
        finally:
            window.close()
            if exit_app:
                app.exit(0 if payload["ok"] else 1)

    schedule_once(window, delay_ms, finish)
    return result_path


# One WolfRAT per folder (2026-11-20): the day before, two copies of the same
# WolfRAT ran against one server for hours and every message went out twice.
SECOND_COPY_TEXT = ("WolfRAT is already running from this folder. Two copies both talk to the "
                    "server, so every message and vote would be sent twice.")


def _second_copy_box():
    """The question a second copy from the same folder asks: (box, close, open)."""
    box = QMessageBox()
    box.setStyleSheet(DARK_STYLE)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle("WolfRAT is already running")
    box.setText(SECOND_COPY_TEXT)
    close_btn = box.addButton("Close this one", QMessageBox.ButtonRole.RejectRole)
    open_btn = box.addButton("Open anyway", QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(close_btn)
    box.setEscapeButton(close_btn)
    return box, close_btn, open_btn


def _ask_open_second_copy() -> bool:
    """True when the admin chose "Open anyway"."""
    box, _close_btn, open_btn = _second_copy_box()
    box.exec()
    return box.clickedButton() is open_btn


def main(argv=None, runtime: DesktopRuntime | None = None):
    raw_arguments = list(sys.argv if argv is None else argv)
    try:
        launch = parse_launch_args(raw_arguments)
    except ValueError as error:
        print(f"WolfRAT startup error: {error}")
        return 2
    runtime = runtime or launch.runtime
    # From source the wire log goes to the data folder, not wherever Python
    # was started (review-1215 fault 30).  The exe keeps its own folder.
    from wolfrat.protocol import set_wire_dir
    set_wire_dir(runtime.data_dir)
    wire_log(f"=== WolfRAT {VERSION} STARTED ===")

    # Every unexpected error: appended to wolfrat_crash.log (UTF-8, dated, with
    # the version), from the window and from background threads; while WolfRAT
    # runs, one non-modal notice with a count, never a box that stops it
    # (crash_report.py, review 2026-12-15 faults 9, 16, 17, 27).
    global _ACTIVE_REPORTER
    reporter = crash_report.CrashReporter(
        runtime.path(crash_report.LOG_NAME), MainWindow._CURRENT_VERSION,
        parent=lambda: _ACTIVE_WINDOW)
    _ACTIVE_REPORTER = reporter

    def write_smoke_failure(error):
        payload = {
            "ok": False,
            "error": f"{type(error).__name__}: {error}",
        }
        try:
            runtime.path("wolfrat_smoke.json").write_text(
                json.dumps(payload, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def smoke_failure(error):
        write_smoke_failure(error)
        application = QApplication.instance()
        if application is not None:
            application.exit(1)

    if launch.smoke_test:
        reporter.smoke_failure = smoke_failure
    reporter.install()

    try:
        app = QApplication(list(launch.qt_argv))
        reporter.attach_qt()
        # One WolfRAT per folder.  Never in the smoke run (the tests and the
        # build check use it), and before anything connects to the server.
        if not launch.smoke_test and not single_instance.claim(
                runtime.data_dir, _ask_open_second_copy):
            wire_log("Already running from this folder - this copy was closed")
            return 0
        window = start_desktop(app, runtime)
    except BaseException as error:
        if launch.smoke_test:
            write_smoke_failure(error)
            return 1
        raise
    global _ACTIVE_WINDOW
    _ACTIVE_WINDOW = window
    reporter.window_up = True

    if runtime.telemetry_enabled:
        try:
            from wolfrat import bstats

            bstats.bstats_start(
                "wolfrat",
                VERSION,
                data_dir=runtime.data_dir,
            )
        except Exception:
            pass
    if launch.smoke_test:
        schedule_desktop_smoke(app, window, exit_app=True)
    try:
        return app.exec()
    finally:
        window.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
