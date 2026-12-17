"""The Bans tab: WolfRAT's own ban list, punt on sight, copy-paste firewall
lines, import/export, a whitelist, and the player history page.

The tab is fed by the main window: ``on_players`` every admin-port poll and
``on_chat`` for chat.  It punts through the ``punt`` callable it is given
and announces through ``announce``.  A new ban's kick also uses JO's own
``PLAYER BAN`` when ``game_ban.check`` proves the player's account ID is his
alone (``kick_banned``; Dale 2026-12-16).  IPs come from
``jo_players.LocalServerPlayers`` when the server runs on this PC; without
them name bans still work.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from typing import Callable, Iterable, Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QMenu
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox,
                             QDialog, QDialogButtonBox, QFileDialog, QFrame, QGroupBox,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                             QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                             QSpinBox, QSplitter, QTableWidget, QTableWidgetItem,
                             QTabWidget, QVBoxLayout, QWidget)

from wolfrat import ban_rules as br
from wolfrat import game_ban
from wolfrat import manual_mode
from wolfrat import idle_rules
from wolfrat import ip_checks
from wolfrat import safe_store
from wolfrat import objective_watch
from wolfrat import zone_rules
from wolfrat.ban_rules import BanEntry, BanList, Enforcer, KIND_IP, KIND_NAME
from wolfrat import coop_guard
from wolfrat import chat_speaker
from wolfrat import table_selection
from wolfrat.table_selection import KeptSelection, player_key
from wolfrat.jo_players import HILL_GAME_TYPES, LocalServerPlayers, ips_by_name, positions_by_name
from wolfrat.player_history import PlayerHistory, describe_when
from wolfrat.admin_commands import MAX_CHAT_LEN

BANS_FILE = "wolfrat_bans.json"
HISTORY_FILE = "wolfrat_player_history.json"
CHECKS_FILE = "wolfrat_ip_checks.json"
IDLE_FILE = "wolfrat_idle.json"
SAVE_RETRIES = 5                     # file busy -> try again 100 ms later, then give up with a warning
EXPIRY_CHOICES = [("never", ""), ("1 hour", "1h"), ("1 day", "1d"), ("7 days", "7d"),
                  ("30 days", "30d"), ("90 days", "90d")]

_HELP = (
    "<b>How this works:</b> Joint Ops' own ban works only on a real NovaWorld server "
    "(by account ID), so WolfRAT keeps its <b>own</b> list. Anyone on it is removed the "
    "moment WolfRAT sees them (every 5 seconds), by <b>name</b> or by <b>IP</b>. "
    "IPs are read from the server running on this PC - the admin port never sends them.<br>"
    "<b>Firewall:</b> next to every IP entry is a ready PowerShell line. Copy it, "
    "run it <b>as administrator on the PC hosting the server</b>, and that address "
    "cannot even reach the game. Unblock the same way. WolfRAT never touches the "
    "firewall itself, so it needs no admin rights.<br>"
    "<b>Whitelist</b> entries are never removed, whatever else matches.<br>"
    "<b>The game's own ban</b> (tick box under the players): on a real NovaWorld server, a ban "
    "that never runs out also bans the player's account ID in the game, when WolfRAT can see on "
    "this PC that the ID is his alone, so a new name doesn't get him back in. Nothing changes on "
    "a LAN or TAC server (nobody has an account ID there)."
)

_HELP_SHORT = "WolfRAT's own ban list - by name or IP, removed on sight. Hover here for how it works."


def _fit(text: str, limit: int = MAX_CHAT_LEN) -> str:
    """One chat line, cut at a word with '...' when too long - never mid-word (12-bans 3.19)."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 3].rsplit(" ", 1)[0].rstrip(" -:,")
    return (cut or text[:limit - 3]) + "..."

_TABLE_STYLE = "QTableWidget { background: #0a0a00; color: #d0c060; gridline-color: #2a2a00; }"


@contextlib.contextmanager
def _columns_held(table):
    """While a table is being filled, its columns do not re-measure themselves.

    The tables size their columns to their contents (``BansTab._table``).  Left
    on during a fill, every single ``setItem`` made a showing table measure
    every row again: 206 players took 10 s on the window's own thread (45 s on
    the live server), every 30 s, for as long as the Player history page was
    open (Dale 2026-12-17).  The modes are put back at the end, which measures
    once."""
    header = table.horizontalHeader()
    modes = [header.sectionResizeMode(i) for i in range(header.count())]
    table.setUpdatesEnabled(False)
    for i in range(header.count()):
        header.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
    try:
        yield
    finally:
        for i, mode in enumerate(modes):
            header.setSectionResizeMode(i, mode)
        table.setUpdatesEnabled(True)


class ImportDialog(QDialog):
    """Paste a list, see exactly what will be added, then add it."""

    def __init__(self, now: float, added_by: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import a ban list")
        self.setMinimumSize(640, 480)
        self._now, self._by = now, added_by
        self.parsed: list = []
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "One entry per line: <b>value</b>, or <b>value | reason</b>, or <b>value | reason | expiry</b>.<br>"
            "Value = a name, an IP, <code>198.51.*</code>, <code>198.51.0.0/16</code> or <code>a.b.c.d-e.f.g.h</code>. "
            "Expiry = never, 7d, 12h, 30m or a date. Babstats <code>ip=reason</code> lines and JO "
            "<code>banlist.txt</code> lines are understood. Comments (#, //, ;) are skipped."))
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText("198.51.100.92 | griefing | 7d\nTroll\n10.0.0.*")
        self.edit.textChanged.connect(self._preview)
        layout.addWidget(self.edit, 2)
        self.preview = QPlainTextEdit(); self.preview.setReadOnly(True)
        layout.addWidget(self.preview, 1)
        row = QHBoxLayout()
        load = QPushButton("Load from file..."); load.clicked.connect(self._load)
        row.addWidget(load); row.addStretch()
        layout.addLayout(row)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept); self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._preview()

    def _load(self):
        path, _ = QFileDialog.getOpenFileName(self, "Ban list file", "", "Text files (*.txt *.ini *.csv);;All files (*)")
        if path:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    self.edit.setPlainText(handle.read())
            except OSError as exc:
                QMessageBox.warning(self, "Could not read", str(exc))

    def _preview(self):
        self.parsed = br.parse_import(self.edit.toPlainText(), now=self._now, added_by=self._by)
        good = [p for p in self.parsed if p.entry]
        lines = [f"Will add {len(good)} entr{'y' if len(good) == 1 else 'ies'}:"]
        for p in good:
            e = p.entry
            lines.append(f"  {e.kind:4} {e.value}" + (f"  - {e.reason}" if e.reason else "")
                         + ("" if e.expires_at is None else f"  (until {br.format_expiry(e.expires_at)})"))
        skipped = [p for p in self.parsed if not p.entry]
        if skipped:
            lines.append(f"Skipping {len(skipped)}:")
            lines += [f"  {p.raw.strip()!r}: {p.problem}" for p in skipped]
        self.preview.setPlainText("\n".join(lines))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(good))

    def entries(self) -> list:
        return [p.entry for p in self.parsed if p.entry]


class BansTab(QWidget):
    _verdict_signal = pyqtSignal(object)     # worker thread -> Qt thread
    _game_ban_signal = pyqtSignal(str)       # a game ban's answer (admin link's thread) -> the log
    _game_banned_signal = pyqtSignal(str, str)   # (account ID, name) the game banned -> the record

    def __init__(self, settings_dir: str,
                 punt: Callable[[dict, str], None],
                 announce: Callable[[str], None],
                 log: Optional[Callable[[str], None]] = None,
                 reader: Optional[LocalServerPlayers] = None,
                 clock: Callable[[], float] = time.time,
                 button_cls=QPushButton,
                 admin_name: str = "admin",
                 checker=None,
                 mods: Optional[Callable[[], Iterable[str]]] = None,
                 kick_after_ban: Optional[Callable[[dict, str, str], None]] = None,
                 parent=None):
        super().__init__(parent)
        self._dir = str(settings_dir)
        self._punt, self._announce = punt, announce
        # The Ban buttons' kick (player, why, expiry): the main window's
        # kick_banned (the game's own ban too when safe); None = the plain punt.
        self._kick_after_ban = kick_after_ban
        self._log_out = log or (lambda _t: None)
        self._reader = reader if reader is not None else LocalServerPlayers(clock=clock)
        self._clock = clock
        self._button_cls = button_cls
        self.admin_name = admin_name
        self._held_said: set = set()
        self.bans = self._load_bans()
        self.history = self._load_history()
        self.game_bans = self._load_game_bans()
        self._game_ban_signal.connect(self.log)
        self._game_banned_signal.connect(self._note_game_banned)
        self.enforcer = Enforcer()
        self.checks, self.verdicts = self._load_checks()
        self._checker = checker if checker is not None else ip_checks.Checker(self._verdict_signal.emit)
        self._verdict_signal.connect(self._on_verdict)
        self._check_acted: dict = {}          # name|ip -> when we last kicked for a connection check
        self._loading_checks = True
        self._mods = mods or (lambda: ())
        self.idle_cfg = self._load_idle()
        self.idle = idle_rules.IdleWatch()
        self._positions: dict = {}
        self._current_map: Optional[str] = None
        self.zones: list = []
        self.game_type: Optional[int] = None              # g_GameType, None when not on this PC
        self.objectives: Optional[tuple] = None           # (done, total) on a co-op map
        self.caps_to_go: Optional[int] = None             # CTF / Flagball: fewest a team still needs
        self.team_caps: Optional[dict] = None             # CTF / Flagball: {1: caps, 2: caps}
        self.ai_left: Optional[tuple] = None              # co-op: (AI alive, AI at mission start)
        self.cap_goals: Optional[dict] = None             # CTF / Flagball: {1: target, 2: target}
        self.hill = None                                  # King of the Hill clocks (jo_players.HillInfo)
        self._zone_watch = zone_rules.ZoneWatch()
        self.zone_capture: Optional[Callable] = None      # set by the main window (Sprees tab)
        self._objective_watch = objective_watch.ObjectiveWatch()
        self.on_objective_event: Optional[Callable] = None   # (kind, text): the phone page's bell
        self._loading_idle = True
        self._ips: dict = {}
        self._slots: list = []
        # Clock-jump guard from launch (verify round 2): the first reading is taken now, and
        # nothing ended is taken off in the first half hour, so a PC clock that is wrong at
        # boot and put right a little later never wipes the timed bans.
        self._clock_seen = (self._clock(), time.monotonic())
        self._purge_paused_until = time.monotonic() + self.START_PURGE_HOLD_SECONDS
        self._online: list = []
        self._dirty = False
        self._build_ui()
        # The owner's pick in each refreshing table is kept by who / what it
        # is, never by row number (review 2026-12-15 pattern 12, 12-bans 3.4).
        self._kept_online = KeptSelection(self.online_table, player_key)
        self._kept_bans = KeptSelection(self.ban_table, lambda e: (e.kind, e.value.lower()))
        self._kept_history = KeptSelection(self.hist_table, lambda r: r.name.lower())
        self._refresh_tables()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._housekeeping)
        self._timer.start(30_000)

    # ---- files ---------------------------------------------------------------
    # Every file goes through safe_store (review-1215 17-core pattern 1,
    # 12-bans 3.1 / 3.7 / 3.8): a damaged file is kept as .damaged-<date> and
    # the owner is told; a file that can't be opened is never saved over; one
    # bad entry is skipped, not the whole list; a write happens only when
    # something changed.  A second WolfRAT on the same folder: the ban list
    # and the history are merged entry by entry and taken into this one.
    _LABELS = {BANS_FILE: "Your ban list (wolfrat_bans.json)",
               HISTORY_FILE: "Player history (wolfrat_player_history.json)",
               CHECKS_FILE: "Connection checks (wolfrat_ip_checks.json)",
               IDLE_FILE: "Idle kick settings (wolfrat_idle.json)",
               game_ban.GAME_BANS_FILE: "The game's own bans (wolfrat_game_bans.json)"}

    def _file(self, name: str) -> str:
        return os.path.join(self._dir, name)

    def _load_game_bans(self) -> game_ban.Record:
        return game_ban.Record.from_json(
            safe_store.load_data(self._file(game_ban.GAME_BANS_FILE),
                                 label=self._LABELS[game_ban.GAME_BANS_FILE]))

    def _load_bans(self) -> BanList:
        data = safe_store.load_data(self._file(BANS_FILE), label=self._LABELS[BANS_FILE])
        bans = BanList.from_json(data)
        if bans.skipped:
            safe_store.report_value(self._LABELS[BANS_FILE], self._file(BANS_FILE),
                                    f"{bans.skipped} ban entr{'y' if bans.skipped == 1 else 'ies'} in "
                                    f"wolfrat_bans.json could not be read and were left out; the rest of "
                                    f"the list loaded.")
        return bans

    def _load_history(self) -> PlayerHistory:
        data = safe_store.load_data(self._file(HISTORY_FILE), label=self._LABELS[HISTORY_FILE])
        history = PlayerHistory.from_json(data)
        if history.skipped:
            safe_store.report_value(self._LABELS[HISTORY_FILE], self._file(HISTORY_FILE),
                                    f"{history.skipped} player record(s) in wolfrat_player_history.json "
                                    f"could not be read and were left out; the rest loaded.")
        return history

    def _load_checks(self):
        data = safe_store.load_data(self._file(CHECKS_FILE), label=self._LABELS[CHECKS_FILE])
        return ip_checks.ChecksConfig.from_json(data.get("config")), ip_checks.VerdictCache.from_json(data.get("cache"))

    def _load_idle(self) -> idle_rules.IdleConfig:
        return idle_rules.IdleConfig.from_json(
            safe_store.load_data(self._file(IDLE_FILE), label=self._LABELS[IDLE_FILE]))

    def _adopt_bans(self, merged) -> None:
        """A second WolfRAT on this folder changed the list: take its changes in."""
        other = BanList.from_json(merged)
        self.bans.entries[:] = other.entries
        self.bans.whitelist[:] = other.whitelist
        try:
            self._refresh_ban_table()
        except Exception:
            pass

    def _adopt_history(self, merged) -> None:
        self.history._players = PlayerHistory.from_json(merged)._players

    def _retry_locked(self) -> None:
        """A ban / history file that could not be opened at start (another
        program held it): read it as soon as it can be, and keep anything
        added meanwhile."""
        for name, load, apply in ((BANS_FILE, self._load_bans, self._adopt_loaded_bans),
                                  (HISTORY_FILE, self._load_history, self._adopt_loaded_history)):
            if safe_store.is_locked(self._file(name)):
                loaded = load()
                if not safe_store.is_locked(self._file(name)):
                    apply(loaded)
                    self.log(f"{self._LABELS[name]} could be read again and is back in use")

    def _adopt_loaded_bans(self, loaded: BanList) -> None:
        added = [e for e in self.bans.entries if e not in loaded.entries]
        added_white = [e for e in self.bans.whitelist if e not in loaded.whitelist]
        self.bans.entries[:] = loaded.entries + added
        self.bans.whitelist[:] = loaded.whitelist + added_white
        self._dirty = True
        try:
            self._refresh_ban_table()
        except Exception:
            pass

    def _adopt_loaded_history(self, loaded: PlayerHistory) -> None:
        for key, rec in self.history._players.items():
            loaded._players.setdefault(key, rec)
        self.history._players = loaded._players
        self.history.dirty = True

    @staticmethod
    def _merge_bans(base, disk, ours):
        if not isinstance(disk, dict):
            return ours
        key = lambda e: (str(e.get("kind")), str(e.get("value", "")).lower())   # noqa: E731
        return {k: safe_store.merge_lists((base or {}).get(k) or [], disk.get(k) or [], ours.get(k) or [], key)
                for k in ("entries", "whitelist")}

    @staticmethod
    def _merge_history(base, disk, ours):
        if not isinstance(disk, dict):
            return ours
        key = lambda r: str(r.get("name", "")).lower()   # noqa: E731
        return {"players": safe_store.merge_lists((base or {}).get("players") or [],
                                                  disk.get("players") or [], ours.get("players") or [], key)}

    HISTORY_SAVE_SECONDS = 300      # 'last seen' alone is written at most this often (12-bans 3.8)

    def save(self, force: bool = False) -> None:
        self.verdicts.dirty = False
        # The history (up to 5,000 names x 200 chat lines) is the one big file: it goes
        # out at once for a real change (a new name, visit, address or chat line), and
        # otherwise every HISTORY_SAVE_SECONDS while players are on, and at close.
        mono = time.monotonic()
        history_due = (force or getattr(self.history, "important", True)
                       or mono - getattr(self, "_history_saved_at", -1e9) >= self.HISTORY_SAVE_SECONDS)
        files = [
            (BANS_FILE, lambda: self.bans.to_json(), self._merge_bans, self._adopt_bans),
            (CHECKS_FILE, lambda: {"config": self.checks.to_json(), "cache": self.verdicts.to_json()}, None, None),
            (IDLE_FILE, lambda: self.idle_cfg.to_json(), None, None),
        ]
        if history_due:
            files.insert(1, (HISTORY_FILE, lambda: self.history.to_json(), self._merge_history,
                             self._adopt_history))
            self._history_saved_at = mono
        # The game's own bans: only once there is something to keep (on a LAN /
        # TAC server, with no account IDs, the file is never made).
        game_bans = getattr(self, "game_bans", None)
        game_file = self._file(game_ban.GAME_BANS_FILE)
        if game_bans is not None and (game_bans.dirty or os.path.exists(game_file)):
            files.append((game_ban.GAME_BANS_FILE, lambda: game_bans.to_json(), None, None))
            game_bans.dirty = False
        for name, build, merge, adopt in files:
            payload = build()
            if not safe_store.save(self._file(name), payload, label=self._LABELS[name], indent=None,
                                   merge=merge, adopt=adopt):
                if safe_store.is_locked(self._file(name)):
                    if name not in self._held_said:
                        self._held_said.add(name)
                        self.log(f"Not saving {name}: it could not be read at start, so WolfRAT "
                                 f"will not write over it (see the settings files message)")
                else:
                    self.log(f"Could not save {name}: the file is busy or can't be written "
                             f"(another program may have it open)")
        self._dirty = False
        if history_due:
            self.history.dirty = False
            self.history.important = False

    def shutdown(self) -> None:
        """At close: write anything still waiting (the history's 'last seen' times)."""
        if self._dirty or self.history.dirty or self.verdicts.dirty:
            self.save(force=True)

    # ---- UI ------------------------------------------------------------------
    @staticmethod
    def _scrolling(page: QWidget) -> QScrollArea:
        """Small screens scroll the page instead of squashing it (like the other tabs)."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(page)
        return scroll

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        self.pages = QTabWidget()
        root.addWidget(self.pages, 1)
        self.pages.addTab(self._scrolling(self._build_bans_page()), "Ban list")
        self.pages.addTab(self._scrolling(self._build_whitelist_page()), "Whitelist")
        self.pages.addTab(self._scrolling(self._build_history_page()), "Player history")
        self.pages.addTab(self._scrolling(self._build_checks_page()), "Connection checks")
        self.pages.addTab(self._scrolling(self._build_idle_page()), "Idle kick")
        self.log_text = QPlainTextEdit(); self.log_text.setReadOnly(True)
        self.log_text.setMaximumBlockCount(1000)       # never grows for ever (12-bans 3.24)
        self.log_text.setMaximumHeight(56)
        self.log_text.setStyleSheet("font-family: Consolas, monospace; font-size: 9pt; background-color: #0a0a00; "
                                    "color: #a89830; border: 1px solid #3a3a00;")
        root.addWidget(self.log_text)
        self._keep_rows()

    # Whole rows each Ban list table keeps on screen however small the window:
    # the rest of the page (the buttons under the tables too) always stays in
    # view and the tables scroll inside themselves (2026-12-17).  Counted in
    # rows, not pixels: the dark look's header and rows are taller than Qt's
    # plain ones, and Windows' font is not the test platform's.
    MIN_TABLE_ROWS = {"online_table": 1, "ban_table": 1}

    def _keep_rows(self) -> None:
        for name, rows in self.MIN_TABLE_ROWS.items():
            table = getattr(self, name)
            table.ensurePolished()
            table.setMinimumHeight(table.horizontalHeader().sizeHint().height()
                                   + rows * table.verticalHeader().defaultSectionSize()
                                   + 2 * table.frameWidth())

    def showEvent(self, event):
        self._keep_rows()                 # the look may have changed since the tab was built
        super().showEvent(event)

    def _put_rows(self, table, rows) -> bool:
        """Show ``rows`` in ``table``; True when anything was written.

        ``rows`` is ``[[(text, colour or None), ...], ...]``.  Two things keep
        this off the window's back (Dale 2026-12-17, 'massive freezes' with the
        Player history page open):

        - a table that already shows exactly these rows is left alone (the
          30 s housekeeping asked for a whole refill every time);
        - otherwise only the cells that differ are written, with the columns'
          own re-measuring held until the end (``_columns_held``).
        """
        shown_all = getattr(self, "_shown_rows", None)
        if shown_all is None:
            shown_all = self._shown_rows = {}
        old = shown_all.get(id(table))
        if old is not None and table.rowCount() != len(old):
            old = None                           # the table is not what was written: write it all
        if old == rows:
            return False
        with _columns_held(table):
            table.setRowCount(len(rows))
            for r, cells in enumerate(rows):
                before = old[r] if old is not None and r < len(old) else ()
                for c, cell in enumerate(cells):
                    if c < len(before) and before[c] == cell:
                        continue
                    text, colour = cell
                    item = QTableWidgetItem(text)
                    if colour:
                        item.setForeground(QColor(colour))
                    table.setItem(r, c, item)
        shown_all[id(table)] = [list(cells) for cells in rows]
        return True

    def _table(self, headers, stretch_col=None):
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setStyleSheet(_TABLE_STYLE)
        # Tables ask for ~250 px each by default; on a 1024x768 desktop that forced
        # the whole page to scroll.  Let the layout give them whatever is left.
        table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        if stretch_col is not None:
            header.setSectionResizeMode(stretch_col, QHeaderView.ResizeMode.Stretch)
        return table

    def _build_bans_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 2, 4, 2); layout.setSpacing(3)
        help_lbl = QLabel(_HELP_SHORT); help_lbl.setWordWrap(True)
        help_lbl.setToolTip(_HELP)
        help_lbl.setStyleSheet("color: #a89830; font-size: 9pt; padding: 2px 4px;")
        layout.addWidget(help_lbl)
        self.status_lbl = QLabel("IPs: not looked yet.")
        self.status_lbl.setStyleSheet("color: #e8c840; padding: 2px 4px;")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        splitter = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(splitter, 1)

        # -- on the server now
        online_box = QGroupBox("On the server now")
        online_layout = QVBoxLayout(online_box)
        # Tight inside the box (the look's own title room is kept): the page must
        # fit the main window's 960x650 minimum in the dark look (2026-12-17).
        online_layout.setContentsMargins(9, 4, 9, 4); online_layout.setSpacing(4)
        self.online_table = self._table(["Name", "IP", "Connection", "Idle", "Visits", "Other names seen on this IP"], 5)
        online_layout.addWidget(self.online_table)
        online_row = QHBoxLayout()
        self.ban_name_btn = self._button_cls("Ban name"); self.ban_name_btn.clicked.connect(lambda: self._ban_selected(KIND_NAME))
        self.ban_ip_btn = self._button_cls("Ban IP"); self.ban_ip_btn.clicked.connect(lambda: self._ban_selected(KIND_IP))
        self.ban_both_btn = self._button_cls("Ban name + IP"); self.ban_both_btn.clicked.connect(lambda: self._ban_selected("both"))
        self.online_reason = QLineEdit(); self.online_reason.setPlaceholderText("reason (optional)")
        self.online_expiry = QComboBox()
        for label, _code in EXPIRY_CHOICES:
            self.online_expiry.addItem(label)
        for widget in (self.ban_name_btn, self.ban_ip_btn, self.ban_both_btn):
            online_row.addWidget(widget)
        online_row.addWidget(QLabel("Reason:")); online_row.addWidget(self.online_reason, 1)
        online_row.addWidget(QLabel("For:")); online_row.addWidget(self.online_expiry)
        # In the Ban row, not a line of its own: the page must fit the real
        # window in the dark look (tests/test_bans_small_window.py).
        self.game_ban_cb = QCheckBox("Also use the game's own ban")
        self.game_ban_cb.setToolTip(
            "Also use the game's own ban (retail NovaWorld servers).\n"
            "On a real NovaWorld server every player has an account ID. With this on, a ban that "
            "never runs out also uses the game's own ban on that ID, so a new name doesn't get them "
            "back in.\nWolfRAT only does it when it can see on this PC that the ID is the player's "
            "alone. On a LAN or TAC server nobody has an ID, and nothing changes.\nThe game's ban "
            "can't run out or be lifted from WolfRAT: to lift it, stop the server and delete the "
            "player's line from banlist.txt in the server's folder.")
        self.game_ban_cb.setChecked(self.game_bans.enabled)
        self.game_ban_cb.toggled.connect(self._game_ban_toggled)
        online_row.addWidget(self.game_ban_cb)
        online_layout.addLayout(online_row)
        splitter.addWidget(online_box)

        # -- the list
        list_box = QGroupBox("Banned  (select a row, then use the buttons or right-click it)")
        list_layout = QVBoxLayout(list_box)
        list_layout.setContentsMargins(9, 4, 9, 4); list_layout.setSpacing(4)
        btn_row = QHBoxLayout()
        self.remove_btn = self._button_cls("Remove from list"); self.remove_btn.clicked.connect(self._remove_selected)
        self.copy_block_btn = self._button_cls("Copy firewall block"); self.copy_block_btn.clicked.connect(lambda: self._copy_firewall(True))
        self.copy_unblock_btn = self._button_cls("Copy firewall unblock"); self.copy_unblock_btn.clicked.connect(lambda: self._copy_firewall(False))
        self.copy_all_btn = self._button_cls("Copy block for every IP"); self.copy_all_btn.clicked.connect(self._copy_all_blocks)
        self.import_btn = self._button_cls("Import..."); self.import_btn.clicked.connect(self._import)
        self.export_btn = self._button_cls("Export..."); self.export_btn.clicked.connect(self._export)
        for widget in (self.remove_btn, self.copy_block_btn, self.copy_unblock_btn, self.copy_all_btn, self.import_btn, self.export_btn):
            btn_row.addWidget(widget)
        btn_row.addStretch()
        list_layout.addLayout(btn_row)
        self.ban_table = self._table(["Kind", "Name / address", "Banned with", "Reason", "By", "Added", "Expires", "Hits", "Last seen trying"], 3)
        self.ban_table.itemSelectionChanged.connect(self._sync_buttons)
        self.ban_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.ban_table.customContextMenuRequested.connect(self._ban_table_menu)
        list_layout.addWidget(self.ban_table)
        add_row = QHBoxLayout()
        self.add_value = QLineEdit(); self.add_value.setPlaceholderText("name, IP, 198.51.*, 198.51.0.0/16 or a.b.c.d-e.f.g.h")
        self.add_reason = QLineEdit(); self.add_reason.setPlaceholderText("reason")
        self.add_expiry = QComboBox()
        for label, _code in EXPIRY_CHOICES:
            self.add_expiry.addItem(label)
        self.add_btn = self._button_cls("Add"); self.add_btn.clicked.connect(self._add_typed)
        self.add_value.returnPressed.connect(self._add_typed)
        add_row.addWidget(self.add_value, 2); add_row.addWidget(self.add_reason, 2)
        add_row.addWidget(QLabel("For:")); add_row.addWidget(self.add_expiry); add_row.addWidget(self.add_btn)
        self.announce_cb = QCheckBox("Tell the server in chat when a banned player is removed")
        # Remembered (12-bans 3.15): kept in wolfrat_ip_checks.json with the other page settings.
        self.announce_cb.setChecked(getattr(self.checks, "announce_removals", True))
        self.announce_cb.toggled.connect(self._announce_toggled)
        # At the end of the Add row, not a line of its own (2026-12-17: the page
        # must fit the main window's minimum size in the dark look).
        add_row.addSpacing(8); add_row.addWidget(self.announce_cb)
        list_layout.addLayout(add_row)
        splitter.addWidget(list_box)
        splitter.setStretchFactor(0, 1); splitter.setStretchFactor(1, 2)
        self._sync_buttons()
        return page

    def _build_idle_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        box = QGroupBox("Idle kick - remove players who have stopped moving")
        grid = QVBoxLayout(box)
        note = QLabel(
            "Watches each player's position on the map (read from the server on this PC, like the IPs). "
            "Someone who has not moved for the time below gets one chat warning a minute before, then is "
            "kicked with a message everyone sees. Kills do not count - a sniper lying still is playing, "
            "but a sniper who has not moved at all for ten minutes is not. The clock does not run while "
            "a map is loading, and a map change restarts it for everyone.")
        note.setWordWrap(True); note.setStyleSheet("color: #a89830; font-size: 9pt;")
        grid.addWidget(note)
        row = QHBoxLayout()
        self.idle_cb = QCheckBox("Kick players who have not moved for")
        self.idle_minutes = QSpinBox(); self.idle_minutes.setRange(idle_rules.MIN_MINUTES, idle_rules.MAX_MINUTES)
        self.idle_minutes.setSuffix(" min"); self.idle_minutes.setMaximumWidth(90)
        row.addWidget(self.idle_cb); row.addWidget(self.idle_minutes); row.addStretch()
        grid.addLayout(row)
        self.idle_mods_cb = QCheckBox("Never kick names on the Mods tab (the Whitelist page is always exempt)")
        grid.addWidget(self.idle_mods_cb)
        self.idle_status = QLabel(); self.idle_status.setStyleSheet("color: #e8c840;"); self.idle_status.setWordWrap(True)
        grid.addWidget(self.idle_status)
        layout.addWidget(box); layout.addStretch(1)
        self.idle_cb.setChecked(self.idle_cfg.enabled)
        self.idle_minutes.setValue(self.idle_cfg.minutes)
        self.idle_mods_cb.setChecked(self.idle_cfg.exempt_mods)
        self.idle_cb.stateChanged.connect(self._idle_changed)
        self.idle_mods_cb.stateChanged.connect(self._idle_changed)
        self.idle_minutes.valueChanged.connect(self._idle_changed)
        self._idle_changed()              # status line only - still loading, so no save
        self._loading_idle = False
        return page

    def _idle_changed(self):
        self.idle_cfg.enabled = self.idle_cb.isChecked()
        self.idle_cfg.minutes = self.idle_minutes.value()
        self.idle_cfg.exempt_mods = self.idle_mods_cb.isChecked()
        self.refresh_idle_status()
        if not self._loading_idle:
            self._dirty = True
            self.save()

    def refresh_idle_status(self) -> None:
        """The Idle kick line; '(held: Manual mode)' while quiet (06-settings M5)."""
        if not self.idle_cfg.enabled:
            self.idle_status.setText("Off. The 'Idle' column on the Ban list page still shows how long since each player moved.")
            return
        text = (f"On - warning at {self.idle_cfg.minutes - 1} min, kick at {self.idle_cfg.minutes} min"
                if self.idle_cfg.minutes > 1 else "On - warning straight away, kick at 1 min")
        if manual_mode.quiet():
            text += " (held: Manual mode, nobody is warned or kicked)"
        self.idle_status.setText(text)

    def _idle_exempt(self) -> set:
        # The whole whitelist, as the page promises: addresses, ranges and wildcard
        # names too, not only plain names (12-bans 3.9).
        now = self._clock()
        names = {e.value.lower() for e in self.bans.whitelist if e.kind == KIND_NAME}
        for player in self._online:
            name = str(player.get("name", ""))
            if name and br.find_match(self.bans.whitelist, name, self._ips.get(name, "") or "", now):
                names.add(name.lower())
        if self.idle_cfg.exempt_mods:
            try:
                names |= {str(n).lower() for n in self._mods()}
            except Exception:
                pass
        return names

    def _idle_tick(self, now: float) -> None:
        if manual_mode.quiet():
            self._idle_held = True
            return
        if getattr(self, "_idle_held", False):
            # Back in Full after Manual mode (06 M2): the clocks stood still
            # while held, so start everyone fresh - a player who stood still
            # the whole time gets his warning first, not an instant kick.
            self._idle_held = False
            self.idle.reset()
        for event in self.idle.tick(self.idle_cfg, self._online, self._positions, self._idle_exempt(), now):
            if event.kind == "warn":
                self.log(f"Idle warning to {event.name} ({event.idle_seconds // 60} min without moving)")
                for line in idle_rules.warn_lines(event.name, event.idle_seconds // 60):
                    self._announce(line)
            else:
                self.log(f"Kicked {event.name} for being idle {event.idle_seconds // 60} min")
                try:
                    self._punt(event.player, f"Idle for {event.idle_seconds // 60} min")
                except Exception as exc:
                    self.log(f"Punt failed for {event.name}: {exc}")
                self._announce(idle_rules.kick_text(event.name, self.idle_cfg.minutes))

    def on_missions_updated(self, missions) -> None:
        """A map change restarts every idle clock and the zone watch."""
        current = None
        for m in missions or ():
            if "<CURRENT MISSION>" in str(m):
                current = str(m).split(" - ")[0].strip()
                break
        if current and current != self._current_map:
            self._current_map = current
            self.idle.reset()
            self._zone_watch.reset()

    def ai_left_now(self) -> Optional[tuple]:
        """(alive, at start) co-op AI at the last poll, None off co-op."""
        return self.ai_left

    def team_caps_now(self) -> Optional[dict]:
        """Each team's CTF / Flagball captures at the last poll, None otherwise."""
        return self.team_caps

    def caps_to_go_now(self) -> Optional[int]:
        """CTF flags / Flagball goals the closest team still needs, at the last poll."""
        return self.caps_to_go

    def objectives_now(self) -> Optional[tuple]:
        """(done, total) co-op objectives at the last poll, None off co-op."""
        return self.objectives

    def game_type_now(self) -> Optional[int]:
        """Game type read at the last poll (coop_guard), or None."""
        return self.game_type

    def zones_now(self) -> list:
        """The AAS zones (tier, team, position) at the last poll, [] without any."""
        return list(self.zones)

    def hill_now(self):
        """The hill clocks at the last poll (jo_players.HillInfo), None off King of the Hill."""
        return self.hill

    def cap_goals_now(self) -> Optional[dict]:
        """What each team needs to win on CTF / Flagball, at the last poll."""
        return self.cap_goals

    def _ip_of(self, name: str) -> str:
        ip = self._ips.get(name, "")
        if not ip:
            wanted = (name or "").strip().lower()
            ip = next((v for k, v in self._ips.items() if str(k).strip().lower() == wanted), "")
        return ip or ""

    def connection_for(self, name: str) -> tuple:
        """(ip, cached Verdict or None) for someone online - never looks anything up."""
        ip = self._ip_of(name)
        return ip, (self.verdicts.get(ip, self._clock()) if ip else None)

    def look_up(self, name: str) -> None:
        """Queue one connection check for this player on the shared checker, only
        if nothing is cached or already queued (ip-api's 45/min is precious)."""
        ip = self._ip_of(name)
        if ip and not ip_checks.is_private(ip) and self.verdicts.get(ip, self._clock()) is None:
            self._checker.submit(ip, self.checks.provider, self.checks.api_key)

    def returning_player(self, name: str, min_age: float = 600) -> bool:
        """True when the player history already knew this name before this visit -
        a guard so a fresh welcome list doesn't treat regulars as first-timers."""
        rec = self.history.get(name)
        return rec is not None and (rec.visits >= 2 or self._clock() - rec.first_seen > min_age)

    def zones_left(self):
        """(leading team, zones it still needs) on an AAS map, else None."""
        return zone_rules.zones_left(self.zones)

    def _zone_tick(self) -> None:
        teams = {}
        for player in self._online:
            try:
                teams[str(player.get("name", ""))] = int(player.get("team", 0))
            except (TypeError, ValueError):
                pass
        for event in self._zone_watch.update(self.zones, self._positions, teams):
            if isinstance(event, zone_rules.LeadEvent):
                self._log_zone(f"{zone_rules.team_name(event.team)} now lead {event.owned}-{event.total - event.owned}")
            else:
                self._log_zone(f"{zone_rules.team_name(event.team)} took {event.name}"
                               + (f" ({event.player})" if event.player else "") + (" - first zone of the map" if event.first else ""))
            if self.zone_capture is not None:
                try:
                    self.zone_capture(event)
                except Exception as exc:
                    self._log_zone(f"Capture announcement failed: {exc}")

    def _objective_tick(self) -> None:
        """A zone, a flag or the hill changing hands, for the phone page's bell.
        Nothing goes to the game, so Manual mode makes no difference here."""
        try:
            events = self._objective_watch.update(self._current_map, self.game_type, self.zones,
                                                  self.team_caps, self.cap_goals, self.hill)
        except Exception as exc:
            self._objective_watch.reset()
            self._log_zone(f"Zone and flag alerts: {exc}")
            return
        if self.on_objective_event is None:
            return
        for kind, text in events:
            try:
                self.on_objective_event(kind, text)
            except Exception as exc:
                self._log_zone(f"Alert not shown ({text}): {exc}")

    def _build_checks_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(self._build_checks_box())
        layout.addStretch(1)
        return page

    def _build_checks_box(self):
        box = QGroupBox("Connection checks - VPN, proxy, Tor, hosting, country")
        grid = QVBoxLayout(box)
        note = QLabel(
            "Every new address is looked up once (cached a week) and, if it is a VPN, proxy, Tor exit or a "
            "hosting range, WolfRAT can kick or ban it. Real players at home are on ordinary ISPs. Some mobile "
            "networks get flagged, so <b>kick</b> is the safe choice - the log says why, and the Whitelist page "
            "covers anyone you trust. Needs internet from this PC.")
        note.setWordWrap(True); note.setStyleSheet("color: #a89830; font-size: 9pt;")
        grid.addWidget(note)
        row1 = QHBoxLayout()
        self.checks_cb = QCheckBox("Check every connection")
        row1.addWidget(self.checks_cb)
        row1.addWidget(QLabel("Lookup service:"))
        self.provider_combo = QComboBox()
        for _code, label in ip_checks.PROVIDERS:
            self.provider_combo.addItem(label)
        row1.addWidget(self.provider_combo)
        self.key_lbl = QLabel("Key:")
        self.key_edit = QLineEdit(); self.key_edit.setPlaceholderText("proxycheck.io key (optional, 1000/day free)")
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        row1.addWidget(self.key_lbl); row1.addWidget(self.key_edit, 1)
        grid.addLayout(row1)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("VPN / proxy / Tor:"))
        self.proxy_action = QComboBox(); self.proxy_action.addItems(ip_checks.ACTION_LABELS); row2.addWidget(self.proxy_action)
        row2.addWidget(QLabel("   Hosting / datacentre:"))
        self.hosting_action = QComboBox(); self.hosting_action.addItems(ip_checks.ACTION_LABELS); row2.addWidget(self.hosting_action)
        row2.addStretch()
        grid.addLayout(row2)
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Countries:"))
        self.country_mode = QComboBox(); self.country_mode.addItems(["ignore", "block these", "allow only these"]); row3.addWidget(self.country_mode)
        self.countries_edit = QLineEdit(); self.countries_edit.setPlaceholderText("two-letter codes, e.g. GB, IE, US")
        row3.addWidget(self.countries_edit, 1)
        row3.addWidget(QLabel("then:"))
        self.country_action = QComboBox(); self.country_action.addItems(ip_checks.ACTION_LABELS); row3.addWidget(self.country_action)
        grid.addLayout(row3)
        row4 = QHBoxLayout()
        self.probe_edit = QLineEdit(); self.probe_edit.setPlaceholderText("try an address, e.g. 8.8.8.8")
        self.probe_btn = self._button_cls("Check it"); self.probe_btn.clicked.connect(self._probe)
        self.probe_edit.returnPressed.connect(self._probe)
        self.checks_status = QLabel("Off."); self.checks_status.setStyleSheet("color: #e8c840;")
        row4.addWidget(self.probe_edit, 1); row4.addWidget(self.probe_btn); row4.addWidget(self.checks_status, 2)
        grid.addLayout(row4)
        # load config into the widgets
        cfg = self.checks
        self.checks_cb.setChecked(cfg.enabled)
        self.provider_combo.setCurrentIndex([c for c, _l in ip_checks.PROVIDERS].index(cfg.provider))
        self.key_edit.setText(cfg.api_key)
        self.proxy_action.setCurrentIndex(cfg.action_proxy)
        self.hosting_action.setCurrentIndex(cfg.action_hosting)
        self.country_mode.setCurrentIndex({ip_checks.COUNTRY_OFF: 0, ip_checks.COUNTRY_BLOCK: 1, ip_checks.COUNTRY_ALLOW: 2}[cfg.country_mode])
        self.countries_edit.setText(", ".join(cfg.countries))
        self.country_action.setCurrentIndex(cfg.action_country)
        for widget in (self.checks_cb,):
            widget.stateChanged.connect(self._checks_changed)
        for widget in (self.provider_combo, self.proxy_action, self.hosting_action, self.country_mode, self.country_action):
            widget.currentIndexChanged.connect(self._checks_changed)
        for widget in (self.key_edit, self.countries_edit):
            widget.editingFinished.connect(self._checks_changed)
        self._checks_changed()            # status line only - still loading, so no save
        self._loading_checks = False
        return box

    def _checks_changed(self):
        cfg = self.checks
        cfg.enabled = self.checks_cb.isChecked()
        cfg.provider = ip_checks.PROVIDERS[self.provider_combo.currentIndex()][0]
        cfg.api_key = self.key_edit.text().strip()
        cfg.action_proxy = self.proxy_action.currentIndex()
        cfg.action_hosting = self.hosting_action.currentIndex()
        cfg.country_mode = [ip_checks.COUNTRY_OFF, ip_checks.COUNTRY_BLOCK, ip_checks.COUNTRY_ALLOW][self.country_mode.currentIndex()]
        cfg.countries = ip_checks.parse_countries(self.countries_edit.text())
        cfg.action_country = self.country_action.currentIndex()
        uses_key = cfg.provider == ip_checks.PROVIDER_PROXYCHECK
        self.key_lbl.setVisible(uses_key); self.key_edit.setVisible(uses_key)
        self.countries_edit.setEnabled(cfg.country_mode != ip_checks.COUNTRY_OFF)
        self.country_action.setEnabled(cfg.country_mode != ip_checks.COUNTRY_OFF)
        self._update_checks_status()
        if not self._loading_checks:
            self._dirty = True
            self.save()

    def _update_checks_status(self):
        if not self.checks.enabled:
            self.checks_status.setText("Off.")
            return
        pending = self._checker.pending()
        self.checks_status.setText(f"On - {ip_checks.PROVIDERS[self.provider_combo.currentIndex()][1].split(' (')[0]}"
                                   + (f", {pending} lookup(s) waiting" if pending else ""))

    def _probe(self):
        ip = self.probe_edit.text().strip()
        if not ip:
            return
        if ip_checks.is_private(ip):
            self.log(f"{ip} is a private address - nothing to look up."); return
        self.verdicts.forget(ip)
        if self._checker.submit(ip, self.checks.provider, self.checks.api_key):
            self.log(f"Looking up {ip}...")
        self._update_checks_status()

    # ---- verdicts -------------------------------------------------------------
    def _on_verdict(self, verdict):
        self.verdicts.put(verdict)
        self.log(f"Connection check {verdict.ip}: {verdict.summary()}")
        self._act_on_checks()
        self._enforce(self._clock())          # a fresh connection-check ban removes them now, not next poll
        self._refresh_online()
        self._refresh_ban_table(); self._refresh_white_table()
        if self.pages.currentIndex() == 2:
            self._refresh_history()
        self._update_checks_status()
        self.save()

    def _with_country(self, ip: str) -> str:
        """'GB 198.51.100.92' when a connection check has told us the country."""
        if not ip:
            return "-"
        v = self.verdicts.get(ip, self._clock())
        return f"{v.country} {ip}" if v is not None and v.country else ip

    def _verdict_text(self, ip: str) -> str:
        if not ip:
            return "-"
        v = self.verdicts.get(ip, self._clock())
        if v is None:
            return "checking..." if self.checks.enabled else "-"
        return v.summary()

    def _act_on_checks(self):
        """Kick or ban anyone online whose cached verdict says so.  Runs on every
        poll and again when a lookup lands."""
        if not self.checks.enabled:
            return
        if manual_mode.quiet():
            return                       # Manual mode: nobody is removed automatically
        now = self._clock()
        present = set()
        counts: dict = {}
        for player in self._online:
            key = str(player.get("name", "")).lower()
            counts[key] = counts.get(key, 0) + 1
        for player in self._online:
            name = str(player.get("name", ""))
            if counts.get(name.lower(), 0) > 1:
                continue                 # two players, one name: whose address? (12-bans 3.10)
            ip = self._ips.get(name, "")
            if not ip or ip_checks.is_private(ip):
                continue
            mark = f"{name.lower()}|{ip}"
            present.add(mark)
            verdict = self.verdicts.get(ip, now)
            if verdict is None:
                self._checker.submit(ip, self.checks.provider, self.checks.api_key)
                continue
            outcome = ip_checks.decide(verdict, self.checks)
            if outcome.action == ip_checks.ACTION_NONE:
                continue
            if br.find_match(self.bans.whitelist, name, ip, now) is not None:
                continue
            if mark in self._check_acted and now - self._check_acted[mark] < br.PUNT_COOLDOWN_SECONDS:
                continue
            self._check_acted[mark] = now
            if outcome.action == ip_checks.ACTION_BAN:
                if self.bans.check(name, ip, now) is None:
                    self.bans.add(BanEntry(KIND_IP, ip, f"connection check: {outcome.reason}", "connection check",
                                           now, None, linked=name))
                    self.log(f"Banned ip {ip} ({name}) - {outcome.reason}")
                    self._dirty = True
                    self._refresh_ban_table()
                continue                     # the ban list removes them on this or the next poll
            self.log(f"Kicked {name} ({ip}) - {outcome.reason}")
            try:
                self._punt(dict(player), f"Kicked: {outcome.reason}"[:60])
            except Exception as exc:
                self.log(f"Punt failed for {name}: {exc}")
            if self.announce_cb.isChecked():
                # Never the provider or country in public (12-bans 3.20): the log has them.
                self._announce(_fit(f"{name} removed - connection check"))
        self._check_acted = {k: t for k, t in self._check_acted.items() if k in present}

    def _build_whitelist_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        note = QLabel("Names and addresses here are never removed by the ban list, even if a range covers them. "
                      "Put your admins and regulars here before adding wide ranges.")
        note.setWordWrap(True); note.setStyleSheet("color: #a89830; padding: 4px;")
        layout.addWidget(note)
        self.white_table = self._table(["Kind", "Name / address", "Note", "By", "Added"], 2)
        self.white_table.setMinimumHeight(220)
        layout.addWidget(self.white_table, 1)
        row = QHBoxLayout()
        self.white_value = QLineEdit(); self.white_value.setPlaceholderText("name or IP pattern")
        self.white_note = QLineEdit(); self.white_note.setPlaceholderText("note")
        add = self._button_cls("Add to whitelist"); add.clicked.connect(self._add_white)
        self.white_value.returnPressed.connect(self._add_white)
        rem = self._button_cls("Remove"); rem.clicked.connect(self._remove_white)
        row.addWidget(self.white_value, 2); row.addWidget(self.white_note, 2); row.addWidget(add); row.addWidget(rem)
        layout.addLayout(row)
        return page

    def _build_history_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        top = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText("search a name or part of an IP")
        self.search.textChanged.connect(self._refresh_history)
        top.addWidget(self.search, 1)
        self.hist_ban_name_btn = self._button_cls("Ban this name"); self.hist_ban_name_btn.clicked.connect(lambda: self._ban_from_history(KIND_NAME))
        self.hist_ban_ip_btn = self._button_cls("Ban last IP"); self.hist_ban_ip_btn.clicked.connect(lambda: self._ban_from_history(KIND_IP))
        top.addWidget(self.hist_ban_name_btn); top.addWidget(self.hist_ban_ip_btn)
        layout.addLayout(top)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.hist_table = self._table(["Name", "Last IP", "IPs", "Visits", "First seen", "Last seen"], 0)
        self.hist_table.setMinimumHeight(260)
        self.hist_table.itemSelectionChanged.connect(self._show_history_detail)
        splitter.addWidget(self.hist_table)
        self.hist_detail = QPlainTextEdit(); self.hist_detail.setReadOnly(True)
        self.hist_detail.setStyleSheet("font-family: Consolas, monospace; font-size: 9pt; background: #0a0a00; color: #d0c060;")
        splitter.addWidget(self.hist_detail)
        splitter.setStretchFactor(0, 3); splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        return page

    # ---- feeding --------------------------------------------------------------
    def on_players(self, players: list) -> None:
        """Every admin-port poll.  Reads IPs, records history, punts matches."""
        now = self._clock()
        slots = self._reader.read()
        self._slots = list(slots or [])
        self._ips = ips_by_name(slots)
        self._positions = positions_by_name(slots)
        self._online = list(players or [])
        self.zones = self._reader.read_zones() if hasattr(self._reader, "read_zones") else []
        self.game_type = (self._reader.read_game_type()
                          if hasattr(self._reader, "read_game_type") and self._reader.available else None)
        self.objectives = (self._reader.read_objectives()
                           if coop_guard.is_coop(self.game_type) and hasattr(self._reader, "read_objectives")
                           else None)
        self.ai_left = (self._reader.read_ai_left()
                        if coop_guard.is_coop(self.game_type) and hasattr(self._reader, "read_ai_left")
                        else None)
        self.team_caps = (self._reader.read_team_caps(self.game_type)
                          if self.game_type is not None and hasattr(self._reader, "read_team_caps")
                          else None)
        self.caps_to_go = (self._reader.read_caps_to_go(self.game_type)
                           if self.game_type is not None and hasattr(self._reader, "read_caps_to_go")
                           else None)
        self.cap_goals = (self._reader.read_cap_goals(self.game_type)
                          if self.game_type is not None and hasattr(self._reader, "read_cap_goals")
                          else None)
        self.hill = (self._reader.read_hill(self.game_type)
                     if self.game_type in HILL_GAME_TYPES and hasattr(self._reader, "read_hill")
                     else None)
        self._ip_status = (("IPs: " + self._reader.status) if not self._reader.available
                           else f"IPs: reading from the server on this PC ({len(self._ips)} known)")
        self._show_status()
        self.history.observe(self._online, self._ips, now)
        self.game_bans.observe(self._slots, now)      # account IDs + names (none on LAN / TAC)
        self._act_on_checks()
        self._enforce(now)
        self._idle_tick(now)
        self._zone_tick()
        self._objective_tick()
        self._refresh_online()
        self._update_checks_status()
        if self._dirty or self.history.dirty or self.verdicts.dirty or self.game_bans.dirty:
            self._refresh_ban_table()
            self.save()

    def _enforce(self, now: float) -> None:
        """Punt everyone online who trips the ban list (once per visit)."""
        if manual_mode.quiet():
            return                       # Manual mode: the other WolfRAT keeps the bans
        for removal in self.enforcer.decide(self.bans, self._online, self._ips, now,
                                            ips_by_id=self._ips_by_id()):
            why = removal.why()
            self.log(f"Removed {why}")
            try:
                self._punt(removal.player, f"Banned: {removal.entry.reason or removal.entry.value}")
            except Exception as exc:
                self.log(f"Punt failed for {removal.name}: {exc}")
            if self.announce_cb.isChecked():
                text = f"{removal.name} removed - banned"
                if removal.entry.reason:
                    text += f": {removal.entry.reason}"
                self._announce(_fit(text))            # cut at a word, never mid-word (12-bans 3.19)
            self._dirty = True
        unsure = getattr(self.enforcer, "unsure", [])
        if unsure and unsure != getattr(self, "_unsure_said", None):
            self.log("Two players share the name " + ", ".join(unsure) + ": their addresses can't be told "
                     "apart, so address bans and connection checks are not acted on for them")
        self._unsure_said = unsure
        self._warn_dodgers(unsure, now)

    def _show_status(self) -> None:
        warning = getattr(self, "_dodge_warning", "")
        text = getattr(self, "_ip_status", "") or "IPs: not looked yet."
        if warning:
            self.status_lbl.setText(warning + "\n" + text)
            self.status_lbl.setStyleSheet("color: #ff6040; font-weight: bold; padding: 2px 4px;")
        else:
            self.status_lbl.setText(text)
            self.status_lbl.setStyleSheet("color: #e8c840; padding: 2px 4px;")

    def _ips_by_id(self) -> dict:
        """Player id -> address for players who share a name, taken from the memory slot
        with the same number - but only on a poll where the slot numbers are PROVED to be
        the admin list's ids: every player with a name of his own sits in the slot of his
        id (the list's # printed by Kong L38948 is a slot dword; on our logs of 13-14 Dec
        65 of 65 matched the slot number, balance helper; engine-side equality is
        unverified, so it is checked live every poll).  Otherwise {} = not acted on."""
        by_slot = {s.slot: s for s in getattr(self, "_slots", ()) if s.name}
        counts: dict = {}
        for p in self._online:
            key = str(p.get("name", "")).lower()
            counts[key] = counts.get(key, 0) + 1
        shared = [p for p in self._online if counts.get(str(p.get("name", "")).lower(), 0) > 1]
        own = [p for p in self._online if counts.get(str(p.get("name", "")).lower(), 0) == 1]
        if not shared or not own:
            return {}

        def slot_of(p):
            try:
                return by_slot.get(int(str(p.get("id", "")).strip()))
            except ValueError:
                return None
        for p in own:
            s = slot_of(p)
            if s is None or s.name.strip().lower() != str(p.get("name", "")).strip().lower():
                return {}
        out = {}
        for p in shared:
            s = slot_of(p)
            if s is not None and s.ip and s.name.strip().lower() == str(p.get("name", "")).strip().lower():
                out[str(p.get("id", ""))] = s.ip
        return out

    def _warn_dodgers(self, unsure: list, now: float) -> None:
        """A banned address hidden behind a name somebody else on the server has (verify
        round 2, 12-bans 3.10): when WolfRAT can't tell which of them it is, it removes
        nobody (the wrong one could be the regular), but the owner is told at once, in
        the log and on the Ban list page, until it is gone."""
        warned = []
        for slot in getattr(self, "_slots", ()):
            if not slot.ip or slot.name not in unsure:
                continue
            entry = self.bans.check(slot.name, slot.ip, now)
            if entry is not None and entry.kind == KIND_IP:
                warned.append((slot.name, slot.ip, entry))
        key = sorted((n, ip) for n, ip, _e in warned)
        if warned and key != getattr(self, "_dodge_said", None):
            for name, ip, entry in warned:
                self.log(f"WARNING: a player on banned address {ip} ({entry.value}) is on the server under the "
                         f"name {name}, which another player here also has. WolfRAT can't tell which one it "
                         f"is, so nobody was removed. Check the Players tab and kick him by hand.")
        self._dodge_said = key
        self._dodge_warning = ("BANNED ADDRESS ON THE SERVER: " + ", ".join(
            f"{ip} under the shared name {n}" for n, ip, _e in warned) + " - kick him by hand") if warned else ""
        self._show_status()

    def on_chat(self, messages: list) -> None:
        """Player history: what each player said, from the NEW chat lines.

        The server manager hands each line over once with its checked speaker
        (review 2026-12-15 patterns 7 and 11): old lines never come back as
        new (12-bans 3.16), and a line is only put under a player who is on the
        server and said it.  A long line's wrapped tail is already joined onto
        the line it belongs to (``said``)."""
        now = self._clock()
        for msg in messages or ():
            who, said = chat_speaker.speaker_and_said(msg, self._online)
            if not who:
                continue                 # WolfRAT's own line, a console line, a wrapped tail
            said = said.strip()
            if said:
                self.history.chat(who, said, now)

    # ---- public actions (mods' !ban, Players tab) -----------------------------
    def ip_of(self, name: str) -> str:
        return self._ips.get(name, "") or (self.history.get(name).last_ip() if self.history.get(name) else "")

    def ban_now(self, name: str, *, reason: str = "", added_by: str = "", kind: str = "both",
                expiry: str = "") -> list:
        """Add name and/or its IP to the list.  Returns the entries added.  The
        next poll removes them; callers wanting an instant punt do it themselves."""
        now = self._clock()
        expires = br.parse_expiry(expiry, now) if expiry else None
        added = []
        ip = self.ip_of(name)
        if kind in ("both", KIND_NAME) and name:
            # A real player's name: matched exactly, a '*' in it is a letter (12-bans 3.11).
            entry = BanEntry(KIND_NAME, name, reason, added_by or self.admin_name, now, expires, linked=ip,
                             exact=True)
            self.bans.add(entry); added.append(entry)
        if kind in ("both", KIND_IP):
            if ip:
                entry = BanEntry(KIND_IP, ip, reason or f"IP of {name}", added_by or self.admin_name, now, expires,
                                 linked=name)
                self.bans.add(entry); added.append(entry)
            elif kind == KIND_IP:
                self.log(f"No IP known for {name} - cannot IP-ban (is the server on this PC?)")
            else:
                self.log(f"No IP known for {name} - banned by name only (is the server on this PC?)")
        for entry in added:
            self.log(f"Banned {entry.kind} {entry.value}" + (f" ({entry.linked})" if entry.linked else "")
                     + (f" - {entry.reason}" if entry.reason else "")
                     + f" (by {entry.added_by}, until {br.format_expiry(entry.expires_at)})")
            self._say_if_whitelisted(entry, now)
        if added and manual_mode.quiet():
            self.log("Manual mode: this WolfRAT is not keeping banned players out. Ask the admin "
                     "of the server's own WolfRAT to add this ban too.")
        self._dirty = True
        self._refresh_ban_table()
        self.save()
        return added

    def unban(self, value: str) -> int:
        """Remove every entry matching this name or address text, and with a
        name the addresses that were banned with it (so the player can join
        again).  Returns how many."""
        gone = self.bans.remove_with_linked(value)
        if gone:
            also = [e.value for e in gone if e.value.lower() != value.strip().lower()]
            self.log(f"Unbanned {value}" + (
                f" (and the address{'es' if len(also) > 1 else ''} {', '.join(also)})" if also else ""))
            self._dirty = True
            self._refresh_ban_table(); self.save()
        for entry in gone:
            if entry.kind == KIND_NAME and self.game_bans.game_banned(entry.value):
                self.log(game_ban.undo_text(entry.value))
        return len(gone)

    # ---- the game's own ban (Dale 2026-12-16; game_ban.py) ----------------------
    def kick_banned(self, server, player, message: str = "", *, expiry: str = ""):
        """The kick after a ban (Players tab, !ban, the phone, the bad-words
        Ban, the Ban buttons here): JO's own ``PLAYER BAN`` too when
        ``game_ban.check`` proves it safe, else the plain ``PLAYER PUNT`` as
        before.  ``player`` is the admin port's PlayerEntry.  Returns the
        admin Future."""
        name = str(getattr(player, "name", "") or "")
        now = self._clock()
        try:
            slots = list(self._reader.read() or ())
            readable = bool(getattr(self._reader, "available", False))
        except Exception:
            slots, readable = [], False
        ip = self.ip_of(name)
        whitelisted = br.find_match(self.bans.whitelist, name, ip, now) is not None
        banlist = None
        if readable:
            try:
                banlist = game_ban.read_banlist(self._reader.exe_path())
            except Exception:
                banlist = None
        verdict = game_ban.check(getattr(player, "server_id", None), name, slots, readable=readable,
                                 record=self.game_bans, banlist=banlist, permanent=not expiry,
                                 whitelisted=whitelisted)
        if verdict.ok:
            self.log(f"{name}: account ID {verdict.pcid} is theirs alone - using the game's own ban too")
        elif self.game_bans.enabled:
            self.log(f"{name}: game's own ban not used - {verdict.why}")
        exe_path = ""
        if verdict.ok:
            try:
                exe_path = self._reader.exe_path()
            except Exception:
                exe_path = ""
        return game_ban.kick(server, player, message, verdict, note=self._game_ban_signal.emit,
                             banned=self._game_banned_signal.emit, exe_path=exe_path)

    def _note_game_banned(self, pcid: str, name: str) -> None:
        self.game_bans.note_banned(pcid, name, self._clock())
        self.save()

    def _game_ban_toggled(self, checked: bool) -> None:
        self.game_bans.enabled = bool(checked)
        self.game_bans.dirty = True
        self.log("The game's own ban is " + ("on: used for bans that never run out, when the account "
                                              "ID is the player's alone" if checked else "off"))
        self.save()

    # ---- button handlers ----------------------------------------------------------
    def _announce_toggled(self, checked: bool) -> None:
        self.checks.announce_removals = bool(checked)
        self._dirty = True
        self.save()

    def _expiry_code(self, combo: QComboBox) -> str:
        return EXPIRY_CHOICES[combo.currentIndex()][1]

    def _selected_online(self) -> Optional[dict]:
        """The picked player, kept by slot + name across refreshes; None when
        nothing is picked or the picked player has left."""
        kept = getattr(self, "_kept_online", None)
        return kept.picked() if kept is not None else None

    def _ban_selected(self, kind):
        # Acts at once, no 'are you sure?' (Dale 2026-12-16: "if I want to kill
        # somebody, I just want it to kill them"), as in 2.10.44.  The picked
        # player is still kept by slot + name across the refresh.
        player = self._selected_online()
        if player is None:
            self.log("Pick a player in the 'On the server now' table first.")
            return
        name = str(player.get("name", ""))
        expiry = self._expiry_code(self.online_expiry)
        added = self.ban_now(name, reason=self.online_reason.text().strip(), kind=kind,
                             expiry=expiry)
        if added:
            self.enforcer.note_punted(name, self.ip_of(name), self._clock())
            why = f"Banned: {self.online_reason.text().strip() or name}"
            try:
                with manual_mode.by_hand():      # the admin's click: works in Manual mode
                    if self._kick_after_ban is not None:
                        self._kick_after_ban(player, why, expiry)
                    else:
                        self._punt(player, why)
            except Exception as exc:
                self.log(f"Punt failed for {name}: {exc}")

    def _say_if_whitelisted(self, entry: BanEntry, now: float) -> None:
        """12-bans 3.22: a ban the whitelist beats does nothing - say so."""
        white = self.bans.covering_whitelist(entry, now)
        if white is not None:
            self.log(f"Note: {entry.value} is covered by the whitelist ({white.kind} {white.value}), so this "
                     f"ban does nothing until that whitelist entry is removed")

    def _wide_range_ok(self, value: str) -> bool:
        """A range wider than a /16 (or 0.0.0.0/0) asks first, naming who it would
        remove now (12-bans 3.17)."""
        size = br.ip_pattern_size(value)
        if size <= br.WIDE_RANGE:
            return True
        now = self._clock()
        hit = [str(p.get("name", "")) for p in self._online
               if br.ip_matches(value, self._ips.get(str(p.get("name", "")), "") or "")
               and br.find_match(self.bans.whitelist, str(p.get("name", "")),
                                 self._ips.get(str(p.get("name", "")), "") or "", now) is None]
        who = (" It would remove " + ", ".join(hit[:8]) + (" and more" if len(hit) > 8 else "") + " now."
               if hit else "")
        return table_selection.confirm(
            self, "Ban a wide range",
            f"{value} covers {size:,} addresses.{who} Ban it anyway?")

    def _add_typed(self):
        value = self.add_value.text().strip()
        if not value:
            return
        # The box holds ONE value: a clan tag like [FMJ]Troll or #1Sniper is a name, not a
        # comment or a section (12-bans 3.12).
        row = br.parse_single(value, self.add_reason.text().strip(), self._expiry_code(self.add_expiry) or "never",
                              now=self._clock(), added_by=self.admin_name, wide_ok=True)
        if row.entry is None:
            self.log(f"Not added: {row.problem}")
            return
        if row.entry.kind == KIND_IP and not self._wide_range_ok(row.entry.value):
            self.log(f"Not added: {row.entry.value} (a wide range, not confirmed)")
            return
        self.bans.add(row.entry)
        e = row.entry
        self.log(f"Banned {e.kind} {e.value}" + (f" - {e.reason}" if e.reason else ""))
        self._say_if_whitelisted(e, self._clock())
        self.add_value.clear(); self.add_reason.clear()
        self._dirty = True
        self._refresh_ban_table(); self.save()

    def _ban_table_menu(self, pos):
        row = self.ban_table.rowAt(pos.y())
        if row < 0:
            return
        self.ban_table.selectRow(row)
        entry = self._selected_entry()
        if entry is None:
            return
        menu = QMenu(self)
        menu.addAction(f"Remove {entry.value} from the ban list", self._remove_selected)
        if entry.kind == KIND_IP:
            menu.addAction("Copy firewall block line", lambda: self._copy_firewall(True))
            menu.addAction("Copy firewall unblock line", lambda: self._copy_firewall(False))
        menu.exec(self.ban_table.viewport().mapToGlobal(pos))

    def _selected_entry(self) -> Optional[BanEntry]:
        """The picked ban, kept by kind + value when the list is redrawn."""
        kept = getattr(self, "_kept_bans", None)
        return kept.picked() if kept is not None else None

    def _remove_selected(self):
        entry = self._selected_entry()
        if entry is None:
            return
        self.bans.remove(entry.kind, entry.value)
        self.log(f"Removed {entry.kind} {entry.value} from the ban list")
        self._dirty = True
        self._refresh_ban_table(); self.save()

    def _copy_firewall(self, block: bool):
        entry = self._selected_entry()
        if entry is None or entry.kind != KIND_IP:
            self.log("Pick an IP entry first - names have no firewall line.")
            return
        text = br.firewall_block_command(entry.value) if block else br.firewall_unblock_command(entry.value)
        QApplication.clipboard().setText(text)
        self.log(f"Copied the firewall {'block' if block else 'unblock'} line for {entry.value} - "
                 "paste it into PowerShell run as administrator on the server PC.")

    def _copy_all_blocks(self):
        ips = [e for e in self.bans.entries if e.kind == KIND_IP and e.is_live(self._clock())]
        if not ips:
            self.log("No IP entries to block.")
            return
        QApplication.clipboard().setText("\n".join(br.firewall_block_command(e.value) for e in ips) + "\n")
        self.log(f"Copied firewall block lines for {len(ips)} address(es).")

    def _import(self):
        dialog = ImportDialog(self._clock(), self.admin_name, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wide = [e.value for e in dialog.entries() if e.kind == KIND_IP and br.ip_pattern_size(e.value) > br.WIDE_RANGE]
        if wide and not table_selection.confirm(
                self, "Import wide ranges",
                f"{len(wide)} line(s) ban a range wider than 65,536 addresses ({', '.join(wide[:4])}"
                f"{' ...' if len(wide) > 4 else ''}). Import them too? (No = import the rest)"):
            self.log("Wide ranges left out of the import: " + ", ".join(wide))
            entries = [e for e in dialog.entries() if e.value not in wide]
        else:
            entries = dialog.entries()
        new = sum(1 for entry in entries if self.bans.add(entry))
        total = len(entries)
        self.log(f"Imported {total} entr{'y' if total == 1 else 'ies'} ({new} new, {total - new} updated).")
        self._dirty = True
        self._refresh_ban_table(); self.save()

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export ban list", "wolfrat_bans.txt", "Text files (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(br.export_lines(self.bans.entries))
            self.log(f"Exported {len(self.bans.entries)} entries to {path}")
        except OSError as exc:
            self.log(f"Export failed: {exc}")

    def _add_white(self):
        value = self.white_value.text().strip()
        if not value:
            return
        row = br.parse_single(value, self.white_note.text().strip(), "never", now=self._clock(),
                              added_by=self.admin_name, wide_ok=True)     # one value (12-bans 3.12)
        if row.entry is None:
            self.log(f"Not added: {row.problem}")
            return
        self.bans.add(row.entry, whitelist=True)
        self.log(f"Whitelisted {row.entry.kind} {row.entry.value}")
        self.white_value.clear(); self.white_note.clear()
        self._dirty = True
        self._refresh_white_table(); self.save()

    def _remove_white(self):
        row = self.white_table.currentRow()
        if 0 <= row < len(self.bans.whitelist):
            entry = self.bans.whitelist[row]
            self.bans.remove(entry.kind, entry.value, whitelist=True)
            self.log(f"Removed {entry.value} from the whitelist")
            self._dirty = True
            self._refresh_white_table(); self.save()

    def _ban_from_history(self, kind):
        rec = self._kept_history.picked()
        if rec is None:
            return
        # Acts at once, no 'are you sure?' (Dale 2026-12-16).
        self.ban_now(rec.name, reason="from player history", kind=kind)

    # ---- tables -------------------------------------------------------------------
    def _sorted_entries(self) -> list:
        return sorted(self.bans.entries, key=lambda e: e.added_at, reverse=True)

    def _refresh_tables(self):
        self._refresh_online(); self._refresh_ban_table(); self._refresh_white_table(); self._refresh_history()

    def _refresh_online(self):
        kept = getattr(self, "_kept_online", None)
        if kept is None:                 # first fill, while the page is being built
            self._fill_online()
        else:
            kept.rebuild(list(self._online), self._fill_online)

    def _fill_online(self):
        rows = []
        for player in self._online:
            name = str(player.get("name", ""))
            ip = self._ips.get(name, "")
            rec = self.history.get(name)
            others = [r.name for r in self.history.by_ip(ip) if r.name.lower() != name.lower()] if ip else []
            verdict_text = self._verdict_text(ip)
            idle = self.idle.idle_seconds(name, self._clock())
            idle_text = "-" if idle is None else (f"{idle // 60}:{idle % 60:02d}" if idle >= 60 else f"{idle}s")
            cells = [name, self._with_country(ip), verdict_text, idle_text, str(rec.visits) if rec else "-",
                     ", ".join(others[:6]) or "-"]
            colours = [None] * len(cells)
            if others:
                colours[5] = "#ff9040"
            if verdict_text not in ("-", "checking...") and not verdict_text.startswith("clear"):
                colours[2] = "#ff6040"
            if idle is not None and self.idle_cfg.enabled and idle >= (self.idle_cfg.minutes - 1) * 60:
                colours[3] = "#ff6040"
            rows.append(list(zip(cells, colours)))
        self._put_rows(self.online_table, rows)

    def _refresh_ban_table(self):
        entries = self._sorted_entries()
        kept = getattr(self, "_kept_bans", None)
        if kept is None:
            self._fill_ban_table(entries)
        else:
            kept.rebuild(entries, lambda: self._fill_ban_table(entries))
        self._sync_buttons()

    def _fill_ban_table(self, entries):
        now = self._clock()
        rows = []
        for e in entries:
            last = "-"
            if e.last_hit_at:
                last = f"{e.last_hit_name} {e.last_hit_ip} {describe_when(e.last_hit_at, now)}".strip()
            cells = [e.kind, self._with_country(e.value) if e.kind == KIND_IP else e.value, e.linked or "-", e.reason, e.added_by,
                     time.strftime("%Y-%m-%d", time.localtime(e.added_at)) if e.added_at else "-",
                     br.format_expiry(e.expires_at), str(e.hits), last]
            colour = None if e.is_live(now) else "#606040"
            rows.append([(text, colour) for text in cells])
        self._put_rows(self.ban_table, rows)

    def _refresh_white_table(self):
        rows = []
        for e in self.bans.whitelist:
            cells = [e.kind, self._with_country(e.value) if e.kind == KIND_IP else e.value, e.reason, e.added_by,
                     time.strftime("%Y-%m-%d", time.localtime(e.added_at)) if e.added_at else "-"]
            rows.append([(text, None) for text in cells])
        self._put_rows(self.white_table, rows)

    def _refresh_history(self):
        records = self.history.search(self.search.text())
        kept = getattr(self, "_kept_history", None)
        if kept is None:
            self._fill_history(records)
        else:
            kept.rebuild(records, lambda: self._fill_history(records))

    def _fill_history(self, records):
        now = self._clock()
        rows = []
        for rec in records:
            cells = [rec.name, self._with_country(rec.last_ip()), str(len(rec.ips)), str(rec.visits),
                     describe_when(rec.first_seen, now), describe_when(rec.last_seen, now)]
            rows.append([(text, None) for text in cells])
        self._put_rows(self.hist_table, rows)

    def _show_history_detail(self):
        row = self.hist_table.currentRow()
        records = self.history.search(self.search.text())
        if not (0 <= row < len(records)):
            self.hist_detail.clear(); return
        rec = records[row]
        now = self._clock()
        lines = [f"{rec.name}", f"visits: {rec.visits}   first: {describe_when(rec.first_seen, now)}   last: {describe_when(rec.last_seen, now)}", ""]
        lines.append("IPs:")
        for ip, (count, seen) in sorted(rec.ips.items(), key=lambda kv: kv[1][1], reverse=True):
            others = [r.name for r in self.history.by_ip(ip) if r.name.lower() != rec.name.lower()]
            lines.append(f"  {self._with_country(ip)}  last {describe_when(seen, now)}" + (f"   also: {', '.join(others[:8])}" if others else ""))
        lines.append("")
        lines.append("Chat:" if rec.chat else "Chat: nothing recorded yet")
        for stamp, text in list(rec.chat):          # every kept line (200), Dale 2026-09-22
            lines.append(f"  [{time.strftime('%d %b %H:%M', time.localtime(stamp))}] {text}")
        self.hist_detail.setPlainText("\n".join(lines))

    def _sync_buttons(self):
        entry = self._selected_entry()
        is_ip = entry is not None and entry.kind == KIND_IP
        self.copy_block_btn.setEnabled(is_ip)
        self.copy_unblock_btn.setEnabled(is_ip)
        self.remove_btn.setEnabled(entry is not None)

    CLOCK_JUMP_SECONDS = 3600
    START_PURGE_HOLD_SECONDS = 1800

    def _clock_jumped(self) -> bool:
        """True while the PC's clock has lately jumped by more than an hour against
        the steady clock: ended bans are then kept, not deleted (12-bans 3.14: a
        clock 400 days ahead for one tick wiped every timed ban)."""
        wall, steady = self._clock(), time.monotonic()
        last = getattr(self, "_clock_seen", None)
        self._clock_seen = (wall, steady)
        if last is not None and abs((wall - last[0]) - (steady - last[1])) > self.CLOCK_JUMP_SECONDS:
            self._purge_paused_until = steady + 86400
            self.log("The PC's clock jumped - ended bans are kept for a day before any is taken off")
        return steady < getattr(self, "_purge_paused_until", 0.0)

    def _housekeeping(self):
        self._retry_locked()
        if self.verdicts.prune(self._clock()):         # 12-bans 3.23: old look-ups go
            self._dirty = True
        gone = 0 if self._clock_jumped() else self.bans.purge_expired(self._clock())
        if gone:
            self.log(f"{gone} expired ban(s) dropped off the list")
            self._dirty = True
            self._refresh_ban_table()
        if self._dirty or self.history.dirty or self.verdicts.dirty:
            self.save()
        if self.pages.currentIndex() == 2:
            self._refresh_history()

    def log(self, text: str) -> None:
        self._log_line(text, self._log_out)

    # Where zone / flag lines go in WolfRAT's own log (app.py sets it: a
    # '[ZONES]' tag, not '[BANS]'; the zone watcher only lives on this tab
    # because it shares the memory reader).  None = the tab's own log.
    zone_log: Optional[Callable[[str], None]] = None

    def _log_zone(self, text: str) -> None:
        self._log_line(text, self.zone_log or self._log_out)

    def _log_line(self, text: str, out) -> None:
        stamp = time.strftime("%H:%M:%S", time.localtime(self._clock()))
        log_text = getattr(self, "log_text", None)
        if log_text is not None:          # not built yet while the pages are being made
            log_text.appendPlainText(f"[{stamp}] {text}")
        out(text)
