"""The "Lag compensation" page on the Server tab (Dale, 2026-10-18).

Switches lag compensation on or off in the RUNNING game server (see
lag_comp) and shows how it is doing, live: hits with it against hits plain
JO would have given, per player, the same bullets at other rewinds (what if),
the knife, and the past sessions.

Works on the Weather tab's server handle like the Live patches page: the
Weather tab calls ``server_tick`` every poll (5 s) and ``no_server`` when there
is none.  The numbers refresh every second on their own while the page shows.
"""

from __future__ import annotations

import dataclasses
import html
import json
import time
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QMenu, QPlainTextEdit, QPushButton, QSizePolicy,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from wolfrat import lag_comp as lc
from wolfrat import player_tune as pt
from wolfrat import safe_store
from wolfrat.weather_wildlife_page import scroll_column

BANNER = (
    "<b>\U0001F3AF LAG COMPENSATION</b> - goes into the game server <b>while it runs</b>."
    "<br>• Works on any JO server, retail or TAC. No onHook, no exe change."
    "<br>• <b>Players need nothing.</b> It is all on the server."
    "<br>• A map change keeps it. A server restart or crash takes it away."
    "<br>• <b>Closing WolfRAT leaves it on</b> (with its send budget and each player's own "
    "Extra) until the server restarts. Untick the box first to go back to normal JO."
)

NO_SERVER = ("Lag compensation needs WolfRAT on the same PC as the game server, connected "
             "to it (Server connection page).")
RESET_TEXT = "Start counting again"
RETRY_SECONDS = 30      # a failed switch-on is tried again this often...
# ...but every 5 s for the first minute of failing.  Twice a server restart left
# lag compensation off for about 150 s ("Could not find kernel32 in the server",
# "cannot find its settings block"): the server was simply not ready for a few
# seconds, and each try was 30 s apart.
FAST_RETRY_SECONDS = 5
FAST_RETRY_FOR = 60
RESET_TIP_ON = "Set every number on this page back to zero and count from now."
RESET_TIP_OFF = "Nothing to count yet - switch lag compensation on first."

_HELP = (
    "<b>The problem.</b> The server decides every hit, against where people are on the "
    "server <i>right now</i>. A player with a high ping sees everyone a little in the past, "
    "so to hit someone running they have to aim ahead of them."
    "<br><br><b>The fix.</b> The server remembers where everyone was for the last second. "
    "When a higher-ping player fires, the bullet is checked against where people were "
    "<i>on that player's screen</i>. Shoot what you see and it counts."
    "<br><br><b>Rewind</b> = the player's ping + <b>Extra</b>. Players under the "
    "<b>Minimum ping</b> are not rewound at all (they play as normal JO). Nobody is ever "
    "rewound more than <b>Maximum rewind</b>."
    "<br><br><b>What it never does</b>"
    "<br>• Slow anyone down or add lag."
    "<br>• Move walls, buildings or vehicles: a wall still stops the bullet."
    "<br>• Rewind someone across a respawn."
    "<br>• Rewind anyone for a claymore: a claymore fires by itself, so plain JO "
    "decides its hits."
    "<br>• Rewind someone riding with the shooter (the same helicopter, boat or truck): "
    "on the shooter's screen they sit still beside them."
    "<br><br><b>The numbers.</b> Every shot from a rewound player is checked both ways. "
    "<i>Hits</i> counted, against <i>Without</i> = what plain JO would have given. "
    "<i>Saved</i> = hits only the rewind gave; <i>Cost</i> = shots that would have hit "
    "before (the target ducked or turned in that split second - their pose is not rewound)."
    "<br><br><b>Checks.</b> A bullet is not judged once when it is fired. The server moves "
    "every bullet a short way each tick (about 60 times a second) and checks that bit of "
    "its path against everyone, until it hits something or runs out. <i>Checks</i> counts "
    "those, so one bullet that flies a second adds about 60 and a full magazine can add "
    "a few thousand. Tens of thousands for a busy player is normal, not a fault."
    "<br><br><b>Knife.</b> A stab is checked the same way: if it reached someone on the "
    "stabber's own screen, it counts. A stab that plain JO gives is never taken away. "
    "<b>Watch</b> only counts what it would change; <b>Off</b> leaves the knife as plain JO."
    "<br><br><b>Auto-tune per player</b> learns each player's own Extra from their own "
    "bullets. Every close shot is also checked with that player's Extra 40 ms lower and "
    "40 ms higher. When one of them keeps hitting where the current Extra misses, the "
    "player's Extra moves 20 ms that way - only on clear evidence: of that player's last "
    f"{pt.PT_WINDOW} such shots, {pt.PT_MIN_SHOTS} or more must be there and the other "
    f"side must have won {pt.PT_MIN_WIN_PCT} % or more of them; and at most once per "
    f"{pt.PT_MIN_BETWEEN} such shots. Limits: down to no rewind at all (that only affects "
    "the shooter); up at "
    "most 40 ms over the Extra above, and never past 250 ms of ping + Extra. <b>Watch</b> "
    "learns and shows it in the <i>Own Extra</i> column without changing a hit; <b>On</b> "
    "uses it - a new value is taken on when the player dies, or after 2 minutes. Players "
    "are remembered by name: one back after two weeks away, or whose ping moved 50 ms, "
    "keeps half the difference. Right-click a player to give them the server value, let "
    "auto-tune learn again, or forget what it learned. Switching the Auto-tune mode does "
    "not restart the session counters."
    "<br><br><b>Watch only</b> counts everything but changes no hits - handy for a first "
    "night."
    "<br><br>Changing a manual setting starts the counting again, so each session row in "
    "<b>Past sessions</b> is one setting."
)

_PLAYER_COLUMNS = ["Player", "Ping", "Rewind", "Own Extra", "Checks", "Hits", "Without", "Gain"]
OWN_COLUMN = _PLAYER_COLUMNS.index("Own Extra")
OWN_EXTRA_TIP = (
    "Own Extra: the Extra auto-tune per player has learned for this player.\n"
    "server = the Extra above; +50 (watch) = learned, shown only; +50 (waiting) = On, taken "
    "on when the player dies (or after 2 minutes); locked = the admin gave them the server "
    "value.\nHover a player for the evidence; right-click to lock, learn again or forget.")
OLDER_HELPER_TIP = ("This server's lag compensation helper is older than version 6: every "
                    "player uses the Extra above. Tick the box again to load the new one.")
# The combo's items: (text, mode).  Auto-tune is per player since 2026-11-23.
TUNE_ITEMS = (
    ("Off - every player uses the Extra above", lc.TUNE_OFF),
    ("Watch - learn each player's best Extra and show it, change nothing", lc.TUNE_WATCH),
    ("On - each player gets their own learned Extra (within limits)", lc.TUNE_APPLY),
)
MENU_LOCK = "Use the server value for {name}"
MENU_LEARN = "Let auto-tune learn {name}"
MENU_FORGET = "Forget {name}'s learned Extra"
# The knife (helper version 7).  The combo's items: (text, mode).
KNIFE_ITEMS = (
    ("Off - a stab is judged as in plain JO", lc.KNIFE_OFF),
    ("Watch - count what it would change, move no stab", lc.KNIFE_WATCH),
    ("On - a stab that reached someone on the stabber's screen counts", lc.KNIFE_ON),
)
KNIFE_HELP = ("A knife stab that reached someone on the stabber's own screen counts. "
              "A stab that plain JO gives is never taken away.")
KNIFE_WORDS = {lc.KNIFE_OFF: "Off", lc.KNIFE_WATCH: "Watch", lc.KNIFE_ON: "On"}
KNIFE_CHANGED = "Knife: {before} -> {now}"            # the events log, one line a change
# The knife line under the totals.  {head} = "Knife" (On) or "Knife (watching)".
KNIFE_LINE = ("{head}: {stabs} - {plain:,} hit anyway, {rewound:,} only with lag comp "
              "({moved:,} moved, {held:,} held back)")
KNIFE_NONE_YET = {lc.KNIFE_WATCH: "Knife: watching, no stabs from rewound players yet.",
                  lc.KNIFE_ON: "Knife: on, no stabs from rewound players yet."}
KNIFE_OFF_LINE = "Knife: off - a stab is judged as in plain JO."
KNIFE_NOT_AVAILABLE = "Knife: not available on this server (stabs stay as plain JO)."
KNIFE_OLDER_HELPER = ("Knife: needs a newer lag compensation helper than this server runs. "
                      "Tick the box again to load the new one.")
# People riding with the shooter are left where they are (helper version 7).
CREW_LINE = ("Riding with the shooter: {steps:,} checks left alone, {saved:,} hits kept off "
             "crew mates")
CREW_NOT_AVAILABLE = ("Riding with the shooter: not available on this server (crew mates "
                      "are still rewound).")
# Server send budget + hit fixes (helper version 8).
BUDGET_ITEMS = (
    ("High (1,150 B) - 2x players & gunfire per packet (recommended)", lc.SEND_BUDGET_HIGH),
    ("Normal JO (600 B) - the game's own; WolfRAT leaves it alone", lc.SEND_BUDGET_OFF),
)
# Any other value from the settings file (it takes 600 to 1,600) is shown as
# itself instead of as "High", and kept (review 2026-12-15, Server 53).
BUDGET_CUSTOM = "Custom ({value:,} B) - from the settings file"
BUDGET_HELP = ("Stock JO stops filling each update at 600 bytes (~13 players while firing) "
               "and resets on every map change. 1,150 bytes doubles capacity while staying "
               "inside a single UDP packet on retail and TAC clients alike.")
BUDGET_WORDS = {lc.SEND_BUDGET_OFF: "Normal JO (600 B)", lc.SEND_BUDGET_HIGH: "High (1,150 B)"}
BUDGET_CHANGED = "Send budget: {before} -> {now}"
BUDGET_LINE_ON = "Send budget: {live:,} B per update (held across map changes)"
BUDGET_LINE_OFF = "Send budget: stock JO ({live:,} B per update)"
BUDGET_NOT_AVAILABLE = "Send budget: not available on this server exe"
HITFIX_LINE = ("Hit fixes: {corpse:,} dead-body blocks skipped · {order:,} close-target "
               "order saves · {bone:,} live-bone alignments")
# Being shot at (helper version 2).  "Low" = shooters under the minimum ping
# (never rewound), "Lag" = rewound shooters; % = hits / close shots.
_BAND_COLUMNS = ["Target ping", "On", "Low shots", "Low hit %", "Lag shots", "Lag hit %",
                 "Plain JO %", "Saved", "Cost"]
_TARGET_COLUMNS = ["Target", "Ping", "Low shots", "Low hit %", "Lag shots", "Lag hit %",
                   "Plain JO %", "Saved", "Cost"]
TARGETS_HELP = (
    "<b>Who is hard to hit?</b> A <i>close shot</i> = a bullet the game itself checked "
    "against that player's body (it came close enough for the game's own hit test), or "
    "one that hit them; <i>hit %</i> is how many of those hit. Dead bodies and claymore "
    "shrapnel don't count. "
    "<b>Low</b> = shooters under the minimum ping (plain JO, never rewound). "
    "<b>Lag</b> = rewound shooters, against where the target was on their screen; "
    "<b>Plain JO %</b> = the same shots as plain JO would have judged them. "
    "If high-ping players really are harder to hit, their row shows a lower hit %.")


# What if (helper version 4): the same bullets judged at other rewinds.
WHATIF_TITLE = "What if - hits at other rewinds"
WHATIF_HELP = ("How many hits the same bullets would have scored at each rewind, by the "
               "shooter's ping - counted only, no hit is changed.")


# The last column counts bullet checks near a live person (about 60 a second
# per bullet in flight), not bullets (review 2026-12-15, Server 52).
WHATIF_CHECKS = "Close checks"


def _whatif_columns(offsets) -> list:
    return ["Shooter ping"] + [lc.what_if_column_label(o) for o in offsets] + [WHATIF_CHECKS]


def _pct(hits: int, close: int) -> str:
    return "-" if not close else "%.0f%%" % (hits * 100.0 / close)
_HISTORY_COLUMNS = ["Started", "Min", "Setting", "Hits", "Without", "Gain"]
HISTORY_MIN_TIP = ("Minutes since counting began, by the clock: time with nobody on the "
                   "server counts too.")


def _gain_text(hits: int, plain: int) -> str:
    if not plain:
        return "-" if not hits else "new"
    return "%+d%%" % round((hits - plain) * 100.0 / plain)


# Claymore shrapnel (helper version 5): a claymore fires by itself, nobody aimed
# it, so plain JO decides and it is counted apart from the hits above it.
CLAYMORE_NOTE = ("Claymore shrapnel: {steps:,} checks, {hits:,} hits - plain JO, never "
                 "rewound (a claymore fires by itself)")
CLAYMORE_RULE_OFF = "On this server exe claymores cannot be told apart and are still rewound."


def _claymore_notes(st: lc.State, s: lc.Stats) -> list:
    """The lines under the totals about claymores (none for an older helper).

    The second one is for a server exe the helper fits (``st.ready``) but whose
    code it does not recognise where a round's ammo is read: there a claymore's
    rounds look like a player's and are rewound as before."""
    notes = []
    if s.has_v5 and s.device_steps:
        notes.append(CLAYMORE_NOTE.format(steps=s.device_steps, hits=s.device_hits))
    if s.has_v5 and not s.device_rule and st.ready:
        notes.append(CLAYMORE_RULE_OFF)
    return notes


def _running(st: lc.State) -> bool:
    """Lag compensation is running in the server (this WolfRAT's helper or another's)."""
    return st.on or st.kind in (lc.OLD, lc.PARTIAL)


def knife_line(st: lc.State, s: lc.Stats) -> str:
    """The knife line under the totals ('' = no line).

    It says what the helper in the server does (its own mode), not what the
    page's selector asks for: the two differ for a moment after a click, and
    for good on an older helper, which never does the knife.  While lag
    compensation is not running it only shows numbers already counted."""
    running = _running(st)
    if not s.has_v7:
        return KNIFE_OLDER_HELPER if running else ""
    if not s.knife_ready:
        # The helper fits this exe but did not find what the knife needs in it.
        return KNIFE_NOT_AVAILABLE if running and st.ready else ""
    if running and s.knife_mode == lc.KNIFE_OFF:
        return KNIFE_OFF_LINE
    if not s.knife_stabs:
        return KNIFE_NONE_YET.get(s.knife_mode, KNIFE_OFF_LINE) if running else ""
    stabs = "1 stab" if s.knife_stabs == 1 else f"{s.knife_stabs:,} stabs"
    head = "Knife (watching)" if s.knife_mode == lc.KNIFE_WATCH else "Knife"
    return KNIFE_LINE.format(head=head, stabs=stabs, plain=s.knife_plain,
                             rewound=s.knife_rewound, moved=s.knife_moved, held=s.knife_held)


def crew_line(st: lc.State, s: lc.Stats) -> str:
    """The 'Riding with the shooter' line ('' = no line: an older helper, or
    nothing counted yet)."""
    if not s.has_v7:
        return ""
    if not s.crew_ready:
        return CREW_NOT_AVAILABLE if _running(st) and st.ready else ""
    if not s.crew_steps and not s.crew_saved:
        return ""
    return CREW_LINE.format(steps=s.crew_steps, saved=s.crew_saved)


def budget_line(st: lc.State, s: lc.Stats) -> str:
    """The server send-budget line under the totals (helper version 8)."""
    if not s.has_v8 or not _running(st):
        return ""
    if not s.send_budget_ready:
        return BUDGET_NOT_AVAILABLE if st.ready else ""
    live = s.send_budget_live or lc.SEND_BUDGET_STOCK
    if s.send_budget_bytes >= lc.SEND_BUDGET_STOCK and not st.observe:
        return BUDGET_LINE_ON.format(live=live)
    return BUDGET_LINE_OFF.format(live=live)


def hitfix_line(st: lc.State, s: lc.Stats) -> str:
    """The hit-fixes counter line under the totals (helper version 8)."""
    if not s.has_v8:
        return ""
    if not (s.corpse_passed or s.order_saved or s.live_bone_aligned):
        return ""
    return HITFIX_LINE.format(corpse=s.corpse_passed, order=s.order_saved,
                              bone=s.live_bone_aligned)


class LagCompPanel(QWidget):
    def __init__(self, settings_file: Path, history_file: Path, data_dir: Path,
                 log: Callable[[str], None], poll_now: Optional[Callable[[], None]] = None,
                 parent=None):
        super().__init__(parent)
        self._file = Path(settings_file)
        self._data_dir = str(data_dir)
        self._log = log
        self._poll_now = poll_now
        self._history = lc.HistoryBook(str(history_file))
        self._events = lc.EventLogger(str(Path(history_file).parent), log=log)
        # The shot log (helper v10, a diagnostic test build): what the helper
        # recorded per shot, taken on each poll into wolfrat_lag_comp_shots.jsonl.
        self._shots = lc.ShotLogger(str(Path(history_file).parent), log=log)
        self._shot_problem = ""         # said once
        self._shot_pid_said = None      # "recording" said once per server process
        # Auto-tune per player (2026-11-23): WolfRAT learns each player's own
        # Extra from the helper's tune rows and writes it back (player_tune.py).
        # (The log callback must not hold the page: a cycle would keep a closed
        # page's wrapper alive after Qt has deleted it.)
        self._tuner = pt.PlayerTuner(Path(self._data_dir) / pt.FILE_NAME,
                                     log=lambda text, out=log: out("Lag compensation: " + text))
        if self._tuner.problem:
            self._events.note("Auto-tune per player: " + self._tuner.problem, kind="player_tune")
        for text in self._tuner.notes:  # what loading an older file changed (once per install)
            self._events.note(text, kind="player_tune")
        self._tune_pending = False      # the server's per-player values wait for a write
        self._tune_error = ""           # a failed write, logged once
        # The helper file in WolfRAT's folder.  When Windows refuses it (an
        # antivirus, a folder WolfRAT may not write to) the page still opens:
        # it says why and lag compensation stays off (review 2026-12-15,
        # Server 1).  Every switch-on tries the file again.
        self._helper_name = lc.loaded_name(self._data_dir)
        self._helper_problem = ""
        if self._helper_name is None:
            self._helper_problem = lc.prepare_helper(self._data_dir)[1]
            if self._helper_problem:
                self._log("Lag compensation: " + self._helper_problem)
        # A new install has no settings file yet (Dale 2026-12-16: lag comp
        # starts OFF there; an existing owner keeps what his file says).
        new_install = not self._file.exists()
        on_file = self._load()
        # Recommended settings (lc.SETTINGS_STEPS): an install below the current
        # level gets each later step once; what the admin chose is left alone.
        saved, self._level_moved = lc.apply_settings_steps(on_file)
        self._defaults_level = int(saved["defaults_level"])
        level_changed = self._defaults_level != on_file.get("defaults_level")
        # The running server still holds the old values: write them once it is seen on.
        self._push_level = bool(self._level_moved)
        self._auto_enabled_once = True
        migrated = bool(saved.get("auto_enabled_once", False))
        if not migrated and new_install:
            # A new install starts with lag compensation OFF (Dale 2026-12-16,
            # 'Off at the start is fine'; it was on since 2.10.13).  Said once
            # so the owner knows where to switch it on.
            self._wish_on = False
            self._reapply = True
            tune_mode = lc.DEFAULT_TUNE_MODE
            extra_ms = lc.DEFAULT_EXTRA_MS
            self._log("Lag compensation: off for a new install. Switch it on on the Lag "
                      "compensation page (Server tab) if you want it.")
        elif not migrated:
            # A file from before 2026-10 (no 'auto_enabled_once' yet): the old
            # Extra / auto-tune defaults move once as before, but On / Off and
            # 'Put it back on' stay as the owner saved them (Dale 2026-12-16:
            # existing owners keep their setting; no longer switched on here).
            self._wish_on = bool(saved.get("on", True))
            self._reapply = bool(saved.get("reapply", True))
            tune_mode = lc.DEFAULT_TUNE_MODE
            extra_ms = int(saved.get("extra_ms", lc.DEFAULT_EXTRA_MS))
            if extra_ms == 40:
                extra_ms = lc.DEFAULT_EXTRA_MS
        else:
            self._wish_on = bool(saved.get("on", True))
            self._reapply = bool(saved.get("reapply", True))
            tune_mode = int(saved.get("tune_mode", lc.DEFAULT_TUNE_MODE))
            extra_ms = int(saved.get("extra_ms", lc.DEFAULT_EXTRA_MS))
        # The knife (version 7): a file from before it, or one with something
        # else written there, gets the default (On).
        try:
            knife_mode = int(saved.get("knife_mode", lc.DEFAULT_KNIFE_MODE))
        except (TypeError, ValueError):
            knife_mode = lc.DEFAULT_KNIFE_MODE
        try:
            send_budget = int(saved.get("send_budget", lc.DEFAULT_SEND_BUDGET))
        except (TypeError, ValueError):
            send_budget = lc.DEFAULT_SEND_BUDGET
        self._settings = lc.Settings(bool(saved.get("observe", False)),
                                     extra_ms,
                                     int(saved.get("max_ms", lc.DEFAULT_MAX_MS)),
                                     int(saved.get("min_ping_ms", lc.DEFAULT_MIN_PING_MS)),
                                     tune_mode, knife_mode, send_budget).clamp()
        self._dirty = False             # a click waits to be written into the server
        self._retry_at = 0.0            # a failed switch-on tries again from then (0 = none)
        self._fail_since = 0.0          # when this run of failures began (0 = none)
        self._last_error = ""           # logged once, not every retry
        self._failed_text = ""          # shown while a ticked box is not running
        # Two WolfRATs on one server (review P1): never take the calls BY ITSELF
        # from a helper another WolfRAT is running right now.
        self._takeover = False          # the admin ticked the box: take it over even then
        self._elsewhere = False         # another running WolfRAT runs the helper that is on
        self._held_logged = False       # "leaves it alone" is logged once, not every poll
        self._outside_off = ""          # "switched off by another WolfRAT ..." (01-10)
        self._partial_logged = False    # so is "a switch did not finish"
        self._pid: Optional[int] = None
        self._state: Optional[lc.State] = None
        self._last_record = 0.0
        self._reset_note = ""           # "counting started again" line, shown for a few seconds
        self._reset_note_until = 0.0
        self._updating = False
        self._build()
        self._show_wish()
        if not migrated or level_changed:
            self._save()
        if self._level_moved:
            text = "Recommended settings applied once: " + "; ".join(self._level_moved)
            self._log("Lag compensation: " + text + ". Change them back on this page if you prefer.")
            self._events.note(text, kind="settings")
        self._show_history()
        self._show_event_log()
        self.no_server(NO_SERVER)
        if self._helper_problem:
            self.state_lbl.setText(self._helper_text())
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(1000)
        self._stats_timer.timeout.connect(self._refresh_stats)
        self._stats_timer.start()
        self._settings_timer = QTimer(self)
        self._settings_timer.setSingleShot(True)
        self._settings_timer.setInterval(900)
        self._settings_timer.timeout.connect(self._settings_settled)
        # The Weather tab polls every 5 s, so a 5 s retry would just miss the
        # next poll: ask for one when the retry is due.
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._retry_poke)

    # ------------------------------------------------------------------ UI
    def _build(self):
        root = QHBoxLayout(self)
        left_scroll, left = scroll_column()
        right_scroll, right = scroll_column()
        root.addWidget(left_scroll, 3)
        root.addWidget(right_scroll, 3)

        banner = QLabel(BANNER)
        banner.setWordWrap(True)
        banner.setTextFormat(Qt.TextFormat.RichText)
        banner.setStyleSheet(
            "font-size: 10pt; color: #ffd700; background: #2a1a00; border: 2px solid #c08020; "
            "border-radius: 4px; padding: 8px;")
        left.addWidget(banner)

        self.server_lbl = QLabel()
        self.server_lbl.setWordWrap(True)
        self.server_lbl.setStyleSheet("font-size: 10pt; color: #c8b040; padding: 4px;")
        left.addWidget(self.server_lbl)

        group = QGroupBox("\U0001F3AF Lag compensation")
        box = QVBoxLayout()
        self.on_cb = QCheckBox("On - check higher-ping players' shots against what they saw")
        box.addWidget(self.on_cb)
        self.observe_cb = QCheckBox("Watch only (count everything, change no hits)")
        box.addWidget(self.observe_cb)
        form = QFormLayout()
        self.extra_spin = QSpinBox()
        self.extra_spin.setRange(-200, 300)
        self.extra_spin.setSingleStep(10)
        self.extra_spin.setSuffix(" ms")
        form.addRow("Extra (added to each player's ping):", self.extra_spin)
        self.tune_combo = QComboBox()
        for text, mode in TUNE_ITEMS:
            self.tune_combo.addItem(text, mode)
            self.tune_combo.setItemData(self.tune_combo.count() - 1, text,
                                        Qt.ItemDataRole.ToolTipRole)
        self.tune_combo.setToolTip("Auto-tune per player: each player's own Extra, learned "
                                   "from their own bullets (see How it works).")
        # Sized by a short text, not by its longest item: the combo was the widest
        # thing in the left column, and longer words would widen the whole page
        # past a 1024x768 screen.  It grows with the window; the list shows every
        # item in full.
        self.tune_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.tune_combo.setMinimumContentsLength(24)
        metrics = self.tune_combo.fontMetrics()
        self.tune_combo.view().setMinimumWidth(
            max(metrics.horizontalAdvance(text) for text, _ in TUNE_ITEMS) + 32)
        form.addRow("Auto-tune per player:", self.tune_combo)
        self.min_spin = QSpinBox()
        self.min_spin.setRange(0, 500)
        self.min_spin.setSingleStep(10)
        self.min_spin.setSuffix(" ms")
        form.addRow("Minimum ping (below it: no rewind):", self.min_spin)
        self.max_spin = QSpinBox()
        self.max_spin.setRange(50, 900)
        self.max_spin.setSingleStep(50)
        self.max_spin.setSuffix(" ms")
        form.addRow("Maximum rewind:", self.max_spin)
        self.knife_combo = QComboBox()
        for text, mode in KNIFE_ITEMS:
            self.knife_combo.addItem(text, mode)
            self.knife_combo.setItemData(self.knife_combo.count() - 1, text,
                                         Qt.ItemDataRole.ToolTipRole)
        self.knife_combo.setToolTip(KNIFE_HELP)
        # Sized like the Auto-tune combo: never the widest thing in the column.
        self.knife_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.knife_combo.setMinimumContentsLength(24)
        self.knife_combo.view().setMinimumWidth(
            max(metrics.horizontalAdvance(text) for text, _ in KNIFE_ITEMS) + 32)
        form.addRow("Knife:", self.knife_combo)
        self.knife_note = QLabel(KNIFE_HELP)
        self.knife_note.setWordWrap(True)
        self.knife_note.setStyleSheet("font-size: 9pt; color: #c8b040;")
        self.knife_note.setMinimumWidth(240)
        self.knife_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        form.addRow(self.knife_note)
        self.budget_combo = QComboBox()
        for text, val in BUDGET_ITEMS:
            self.budget_combo.addItem(text, val)
            self.budget_combo.setItemData(self.budget_combo.count() - 1, text,
                                          Qt.ItemDataRole.ToolTipRole)
        self.budget_combo.setToolTip(BUDGET_HELP)
        self.budget_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.budget_combo.setMinimumContentsLength(24)
        self.budget_combo.view().setMinimumWidth(
            max(metrics.horizontalAdvance(text) for text, _ in BUDGET_ITEMS) + 32)
        form.addRow("Send budget:", self.budget_combo)
        box.addLayout(form)
        self.reapply_cb = QCheckBox("Put it back on by itself after a server restart")
        box.addWidget(self.reapply_cb)
        self.state_lbl = QLabel()
        self.state_lbl.setWordWrap(True)
        self.state_lbl.setStyleSheet("font-size: 10pt; color: #c8b040; padding: 4px 0;")
        box.addWidget(self.state_lbl)
        group.setLayout(box)
        left.addWidget(group)

        stats_group = QGroupBox("\U0001F4CA This session")
        stats_box = QVBoxLayout()
        self.totals_lbl = QLabel()
        self.totals_lbl.setWordWrap(True)
        self.totals_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.totals_lbl.setStyleSheet("font-size: 11pt; color: #e0d070; padding: 4px;")
        stats_box.addWidget(self.totals_lbl)
        # The knife and the crew rule (helper version 7), one line each; a line
        # with nothing to say is hidden.
        self.knife_lbl = QLabel()
        self.crew_lbl = QLabel()
        self.budget_lbl = QLabel()
        self.hitfix_lbl = QLabel()
        for lbl in (self.knife_lbl, self.crew_lbl, self.budget_lbl, self.hitfix_lbl):
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.TextFormat.PlainText)
            lbl.setStyleSheet("font-size: 10pt; color: #c8b040; padding: 4px;")
            lbl.setVisible(False)
            stats_box.addWidget(lbl)
        self.autotune_lbl = QLabel()
        self.autotune_lbl.setWordWrap(True)
        self.autotune_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.autotune_lbl.setStyleSheet("font-size: 10pt; color: #90e090; padding: 4px;")
        stats_box.addWidget(self.autotune_lbl)
        buttons = QHBoxLayout()
        self.reset_btn = QPushButton(RESET_TEXT)
        self.reset_btn.setEnabled(False)
        self.reset_btn.setToolTip(RESET_TIP_OFF)
        buttons.addWidget(self.reset_btn)
        buttons.addStretch()
        stats_box.addLayout(buttons)
        stats_group.setLayout(stats_box)
        left.addWidget(stats_group)

        # Shown only when the helper in the server is version 4 or later.
        self.whatif_group = QGroupBox(WHATIF_TITLE)
        whatif_box = QVBoxLayout()
        whatif_note = QLabel(WHATIF_HELP)
        whatif_note.setWordWrap(True)
        whatif_note.setStyleSheet("font-size: 9pt; color: #c8b040;")
        whatif_note.setMinimumWidth(240)
        whatif_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        whatif_box.addWidget(whatif_note)
        self._whatif_labels = _whatif_columns(lc.WHATIF_OFFSETS)
        self.whatif_table = self._table(self._whatif_labels)
        whatif_box.addWidget(self.whatif_table)
        self.whatif_best_lbl = QLabel()
        self.whatif_best_lbl.setWordWrap(True)
        self.whatif_best_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.whatif_best_lbl.setStyleSheet("font-size: 10pt; color: #e0d070; padding: 2px 4px;")
        whatif_box.addWidget(self.whatif_best_lbl)
        self.whatif_group.setLayout(whatif_box)
        self.whatif_group.setVisible(False)
        left.addWidget(self.whatif_group)

        log_group = QGroupBox("\U0001F4CB Live activity & auto-tune log")
        log_box = QVBoxLayout()
        log_note = QLabel(
            "Timestamped log of every auto-tune move and setting change, and a snapshot "
            "every 30 s while something is being counted "
            "(also saved to <code>wolfrat_lag_comp_events.log</code> &amp; <code>.jsonl</code>)."
        )
        log_note.setWordWrap(True)
        log_note.setTextFormat(Qt.TextFormat.RichText)
        log_note.setStyleSheet("font-size: 9pt; color: #c8b040;")
        log_box.addWidget(log_note)
        self.event_log_edit = QPlainTextEdit()
        self.event_log_edit.setReadOnly(True)
        self.event_log_edit.setMinimumHeight(180)
        self.event_log_edit.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 9pt; color: #e8dca0; "
            "background: #141414; border: 1px solid #554420;"
        )
        log_box.addWidget(self.event_log_edit)
        log_btns = QHBoxLayout()
        self.copy_log_btn = QPushButton("Copy log")
        log_btns.addWidget(self.copy_log_btn)
        log_btns.addStretch()
        log_box.addLayout(log_btns)
        log_group.setLayout(log_box)
        left.addWidget(log_group)
        left.addStretch()

        players_group = QGroupBox("\U0001F465 Players")
        players_box = QVBoxLayout()
        self.players_table = self._table(_PLAYER_COLUMNS)
        self.players_table.horizontalHeaderItem(OWN_COLUMN).setToolTip(OWN_EXTRA_TIP)
        self.players_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.players_table.customContextMenuRequested.connect(self._players_menu_requested)
        players_box.addWidget(self.players_table)
        players_group.setLayout(players_box)
        right.addWidget(players_group)

        targets_group = QGroupBox("\U0001F3AF Being shot at - by the target's ping")
        targets_box = QVBoxLayout()
        self.targets_note = QLabel(TARGETS_HELP)
        self.targets_note.setWordWrap(True)
        self.targets_note.setTextFormat(Qt.TextFormat.RichText)
        self.targets_note.setStyleSheet("font-size: 9pt; color: #c8b040;")
        self.targets_note.setMinimumWidth(240)
        self.targets_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        targets_box.addWidget(self.targets_note)
        self.bands_table = self._table(_BAND_COLUMNS)
        self.bands_table.setMinimumHeight(110)
        targets_box.addWidget(self.bands_table)
        self.targets_table = self._table(_TARGET_COLUMNS)
        targets_box.addWidget(self.targets_table)
        targets_group.setLayout(targets_box)
        right.addWidget(targets_group)

        history_group = QGroupBox("\U0001F4C5 Past sessions")
        history_box = QVBoxLayout()
        self.history_table = self._table(_HISTORY_COLUMNS, stretch=2)
        self.history_table.horizontalHeaderItem(
            _HISTORY_COLUMNS.index("Min")).setToolTip(HISTORY_MIN_TIP)
        history_box.addWidget(self.history_table)
        history_group.setLayout(history_box)
        right.addWidget(history_group)

        help_group = QGroupBox("How it works")
        help_box = QVBoxLayout()
        help_lbl = QLabel(_HELP)
        help_lbl.setWordWrap(True)
        help_lbl.setTextFormat(Qt.TextFormat.RichText)
        help_lbl.setStyleSheet("font-size: 9pt; color: #c8b040;")
        help_lbl.setMinimumWidth(240)
        help_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        help_box.addWidget(help_lbl)
        help_group.setLayout(help_box)
        right.addWidget(help_group)
        right.addStretch()

        self.on_cb.toggled.connect(self._on_clicked)
        self.observe_cb.toggled.connect(self._setting_changed)
        self.extra_spin.valueChanged.connect(self._setting_changed)
        self.tune_combo.currentIndexChanged.connect(self._setting_changed)
        self.min_spin.valueChanged.connect(self._setting_changed)
        self.max_spin.valueChanged.connect(self._setting_changed)
        self.knife_combo.currentIndexChanged.connect(self._setting_changed)
        self.budget_combo.currentIndexChanged.connect(self._setting_changed)
        self.reapply_cb.toggled.connect(self._reapply_clicked)
        self.reset_btn.clicked.connect(self._reset_clicked)
        self.copy_log_btn.clicked.connect(self._copy_log)

    @staticmethod
    def _table(columns, stretch: int = 0) -> QTableWidget:
        table = QTableWidget(0, len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(24)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(230)
        return table

    def _show_wish(self):
        self._updating = True
        try:
            self.on_cb.setChecked(self._wish_on)
            self.observe_cb.setChecked(self._settings.observe)
            self.extra_spin.setValue(self._settings.extra_ms)
            idx = self.tune_combo.findData(self._settings.tune_mode)
            self.tune_combo.setCurrentIndex(max(0, idx))
            self.min_spin.setValue(self._settings.min_ping_ms)
            self.max_spin.setValue(self._settings.max_ms)
            self.knife_combo.setCurrentIndex(
                max(0, self.knife_combo.findData(self._settings.knife_mode)))
            self._show_budget(self._settings.send_budget)
            self.reapply_cb.setChecked(self._reapply)
        finally:
            self._updating = False

    def _show_budget(self, value: int) -> None:
        """Select the send budget in the list; a value that is neither item gets
        its own "Custom" item (it used to show as High and became 1,150 at the
        next change of anything; review 2026-12-15, Server 53)."""
        standard = len(BUDGET_ITEMS)
        while self.budget_combo.count() > standard:
            self.budget_combo.removeItem(standard)
        idx = self.budget_combo.findData(value)
        if idx < 0:
            text = BUDGET_CUSTOM.format(value=value)
            self.budget_combo.addItem(text, value)
            self.budget_combo.setItemData(standard, text, Qt.ItemDataRole.ToolTipRole)
            idx = standard
        self.budget_combo.setCurrentIndex(idx)

    def _set_available(self, available: bool):
        self.on_cb.setEnabled(available)

    # ------------------------------------------------------------ clicks
    def _on_clicked(self, on: bool):
        if self._updating:
            return
        self._wish_on = bool(on)
        self._outside_off = ""
        self._takeover = bool(on)       # a deliberate click, not WolfRAT acting by itself
        self._dirty = True
        self._retry_at = 0.0
        self._fail_since = 0.0
        self._last_error = ""
        self._failed_text = ""
        self._save()
        self.state_lbl.setText("Writing to the server...")
        if self._poll_now:
            self._poll_now()

    def _setting_changed(self, *_):
        if self._updating:
            return
        self._settings_timer.start()        # write once the spin box settles

    def _settings_settled(self):
        mode_val = self.tune_combo.currentData()
        knife_val = self.knife_combo.currentData()
        budget_val = self.budget_combo.currentData()
        new = lc.Settings(self.observe_cb.isChecked(), self.extra_spin.value(),
                          self.max_spin.value(), self.min_spin.value(),
                          lc.TUNE_OFF if mode_val is None else int(mode_val),
                          lc.DEFAULT_KNIFE_MODE if knife_val is None else int(knife_val),
                          lc.DEFAULT_SEND_BUDGET if budget_val is None else int(budget_val)).clamp()
        if new == self._settings:
            return
        before = self._settings
        self._settings = new
        self._save()
        if dataclasses.replace(new, knife_mode=before.knife_mode,
                               send_budget=before.send_budget) != before:
            desc = lc.describe_setting(new)
            self._log("Lag compensation: " + desc + ".")
            self._events.note("Settings updated: " + desc, kind="settings")
        if new.knife_mode != before.knife_mode:
            # The knife has its own line: the settings line does not carry it.
            text = KNIFE_CHANGED.format(before=KNIFE_WORDS[before.knife_mode],
                                        now=KNIFE_WORDS[new.knife_mode])
            self._log("Lag compensation: " + text + ".")
            self._events.note(text, kind="settings",
                              knife_mode=lc.KNIFE_MODE_NAMES[new.knife_mode])
        if new.send_budget != before.send_budget:
            b_before = BUDGET_WORDS.get(before.send_budget, f"{before.send_budget} B")
            b_now = BUDGET_WORDS.get(new.send_budget, f"{new.send_budget} B")
            text = BUDGET_CHANGED.format(before=b_before, now=b_now)
            self._log("Lag compensation: " + text + ".")
            self._events.note(text, kind="settings", send_budget=new.send_budget)
        self._show_event_log()
        if self._wish_on:
            self._dirty = True
            if self._poll_now:
                self._poll_now()

    def _reapply_clicked(self, on: bool):
        if self._updating:
            return
        self._reapply = bool(on)
        self._save()

    def _reset_clicked(self):
        if not self._pid:
            return
        try:
            cleared = lc.reset_stats(self._pid, self._helper_name)
        except lc.LagCompError as exc:
            self._log("Lag compensation: " + str(exc))
            self.totals_lbl.setText("⚠ Could not start counting again: " + str(exc))
            return
        if not cleared:
            self.totals_lbl.setText("Nothing to clear - lag compensation is not in this "
                                    "server yet. Switch it on first.")
            self._show_reset_button(False)
            return
        self._log("Lag compensation: counting started again.")
        self._events.note("Counting started again (stats reset).", kind="reset")
        self._show_event_log()
        self._reset_note = "✔ Counting started again at " + time.strftime("%H:%M:%S") + "."
        if self._state is not None and not self._state.alive:
            self._reset_note += " Nobody is on yet: it counts from the first player."
        self._reset_note_until = time.monotonic() + 8.0
        self.reset_btn.setText("✔ Started again")
        QTimer.singleShot(2500, lambda: self.reset_btn.setText(RESET_TEXT))
        self._refresh_stats(force=True)

    def _show_reset_button(self, loaded: bool):
        self.reset_btn.setEnabled(loaded)
        self.reset_btn.setToolTip(RESET_TIP_ON if loaded else RESET_TIP_OFF)

    def _with_reset_note(self, text: str) -> str:
        if self._reset_note and time.monotonic() < self._reset_note_until:
            return "<b>" + self._reset_note + "</b><br>" + text
        return text

    # ---------------------------------------------- called by the Weather tab
    def _retry_due(self) -> bool:
        return bool(self._wish_on and self._retry_at and time.monotonic() >= self._retry_at)

    def _retry_poke(self):
        if self._poll_now and self._retry_due():
            self._poll_now()

    def wants_write(self) -> bool:
        return self._dirty or self._retry_due() or (
            self._wish_on and self._reapply and self._state is not None and not self._state.on
        ) or (self._state is not None and self._state.kind == lc.PARTIAL) or self._tune_pending

    def no_server(self, text: str):
        self._pid = None
        self._state = None
        self._set_available(False)
        self._show_reset_button(False)
        self.server_lbl.setText("⚠ " + text)
        self.state_lbl.setText("")

    def server_tick(self, memory, writable: bool):
        if memory is None:
            self.no_server(NO_SERVER)
            return
        pid = getattr(memory, "pid", None)
        if pid is None:
            self.no_server(NO_SERVER)
            return
        new_server = pid != self._pid
        self._pid = pid
        if new_server:
            self._fail_since = 0.0      # a new server gets the quick first tries again
        self.server_lbl.setText(f"\U0001F5A5 Game server on this PC (process {pid}).")
        self._set_available(True)
        try:
            state = lc.server_state(pid, self._helper_name)
        except lc.LagCompError as exc:
            self.state_lbl.setText("⚠ " + str(exc))
            return
        was = None if new_server else self._state
        was_elsewhere = self._elsewhere
        self._elsewhere = self._run_elsewhere(state)
        if new_server or _running(state):
            self._outside_off = ""
        if (was is not None and _running(was) and not _running(state)
                and state.kind != lc.FOREIGN and self._wish_on and not self._dirty):
            # Switched off from outside while the box here was ticked (review
            # 01-10): another WolfRAT that ran it unticked, or an admin tool took
            # it out. The box used to stay ticked over 'Off', with no line.
            who = ("another WolfRAT" if was_elsewhere
                   else "something outside this WolfRAT (another WolfRAT or an admin tool)")
            self._wish_on = False
            self._takeover = False
            self._retry_at = 0.0
            self._failed_text = ""
            self._save()
            self._show_wish()
            self._outside_off = ("⚪ Off - switched off by " + who + " at "
                                 + time.strftime("%H:%M") + ". Tick the box to put it back on.")
            self._log("Lag compensation: switched off by " + who
                      + " - the box here is unticked. Tick it to put it back on.")
        if new_server and self._wish_on and not state.on and not self._dirty:
            if state.kind == lc.OLD:
                # On already, from another WolfRAT version's helper: the server
                # did not restart, WolfRAT did (an update).  Carry it on here -
                # unless that WolfRAT is still running it (see 'held' below).
                self._dirty = True
                if not self._elsewhere:
                    self._log("Lag compensation: it is on from another WolfRAT version - "
                              "moving it to this one.")
            elif self._reapply:
                self._dirty = True
                self._log("Lag compensation: new server - putting it back on.")
            else:
                # Restarted server, back to normal JO: say so and untick.
                self._wish_on = False
                self._save()
                self._show_wish()
                self._log("Lag compensation: the server restarted and it is off. "
                          "Tick it to put it back.")
        if self._retry_due() and not state.on:
            self._dirty = True
        if self._push_level:
            # The one-time recommended settings also go into a server that is
            # already running it with the old ones (WolfRAT restarted, not the server).
            # Auto-tune is WolfRAT's own now (per player), so only the rest counts.
            self._push_level = False
            if (self._wish_on and state.on and state.settings is not None
                    and not self._settings.same_core(state.settings)):
                self._dirty = True
        if (writable and self._wish_on and state.on and state.stats is not None
                and state.stats.has_tuner and state.stats.tune_mode != lc.TUNE_OFF):
            # The helper's own server-wide auto-tune is retired (2026-11-23): one
            # still running it (started by an older WolfRAT, the server did not
            # restart) gets it switched off.  The counters carry on.
            self._dirty = True
        if state.kind != lc.PARTIAL:
            self._partial_logged = False
        elif not self._dirty and time.monotonic() >= self._retry_at:
            # A switch that did not finish (review P2) is always wrong: finish it
            # (box ticked) or undo it (unticked) without waiting for a click.
            self._dirty = True
            if not self._partial_logged:
                self._partial_logged = True
                self._log("Lag compensation: a switch did not finish - putting it right.")
        held = bool(self._dirty and self._wish_on and self._elsewhere and not self._takeover)
        if held:
            # It stays wanted: once that WolfRAT has gone, this one takes over.
            if not self._held_logged:
                self._held_logged = True
                self._log("Lag compensation: another WolfRAT that is open now is running "
                          "it - this one leaves it alone.")
        else:
            self._held_logged = False
        if self._dirty and not held:
            if not writable:
                self.state_lbl.setText("Waiting for write access to the server "
                                       "(run WolfRAT as administrator if this does not clear)...")
                return
            state = self._write(pid, memory, state)
            self._elsewhere = self._run_elsewhere(state)
        self._state = state
        self._show_state(state)
        if self._failed_text and not state.on:
            self.state_lbl.setText(self._failed_text)
        elif self._helper_name is None and not _running(state):
            self.state_lbl.setText(self._helper_text())
        self._show_reset_button(bool(state.shared))
        if writable and self._wish_on and not self._elsewhere:
            # Tell other WolfRATs this one is running it (version 4 helpers).
            # Never over another WolfRAT that runs it: two stamps in turn were
            # two owners (Server 10).
            lc.stamp_owner(memory, state)
            self._drain_shots(memory, state)
        self._tune_tick(state, memory if writable else None)
        self._record_background(state)

    def _drain_shots(self, memory, state: lc.State) -> None:
        """The helper's shot log (helper v10) into wolfrat_lag_comp_shots.jsonl: only
        this build's own helper while it is on and has the log (block version 9). An
        older helper has none: nothing is read or written. Never stops anything else."""
        if not (state.on and state.stats is not None and state.stats.has_v9):
            return
        try:
            drain = lc.drain_shot_log(self._pid, state, memory)
            written = self._shots.write(drain, self._pid, offsets=state.stats.what_if_offsets or None)
            if drain.ack_pending and written == len(drain.records):
                # The same single owner and poll as the read. No acknowledgement on disk error.
                import struct
                memory.write(state.shared + lc._OFF["shot_log_read"], struct.pack("<I", drain.read_after))
        except Exception as exc:
            why = f"{exc.__class__.__name__}: {exc}"
            if why != self._shot_problem:
                self._log("Lag compensation: could not read the shot log - " + why)
            self._shot_problem = why
            return
        if drain.problem and drain.problem != self._shot_problem:
            self._log("Lag compensation: shot log: " + drain.problem)
        self._shot_problem = drain.problem
        if drain.mode and not drain.problem and not self._shots.problem and self._shot_pid_said != self._pid:
            self._shot_pid_said = self._pid
            self._log("Lag compensation: recording the shot log (test build) to "
                      + self._shots.path)

    def _helper_text(self) -> str:
        return ("⚪ Off - " + (self._helper_problem or lc.HELPER_NOT_AVAILABLE + ".")
                + " Lag compensation stays off until it is.")

    def _run_elsewhere(self, state: lc.State) -> bool:
        """Another WolfRAT that is open now runs the helper that is on: another
        version's (OLD), or this version's own helper by its owner stamp
        (review 2026-12-15, Server 10: two WolfRATs of the same version both
        ran it and overwrote each other's per-player values)."""
        return (state.kind in (lc.OLD, lc.ON)
                and lc.managed_elsewhere(state, own_dir=self._data_dir))

    def _owner_words(self, st: lc.State) -> str:
        """' (process N)' for the WolfRAT that runs it, when its block says."""
        return f" (process {st.owner_pid})" if st.has_v4 and st.owner_pid else ""

    def _write(self, pid: int, memory, state: lc.State) -> lc.State:
        self._dirty = False
        if self._helper_name is None:
            # Not available at start (Server 1): try the helper file again.
            self._helper_name = lc.loaded_name(self._data_dir)
            if self._helper_name is not None:
                self._helper_problem = ""
        try:
            if self._wish_on:
                was_on = state.on
                before = state.settings
                state = lc.turn_on(pid, memory, self._data_dir, self._settings)
                if not was_on:
                    lc.reset_stats(pid, self._helper_name)
                    desc = lc.describe_setting(self._settings)
                    self._log("Lag compensation ON: " + desc + ".")
                    self._events.note(f"Lag compensation ON (pid {pid}): {desc}", kind="on", pid=pid)
                    self._show_event_log()
                elif not self._settings.same_core(before):
                    lc.reset_stats(pid, self._helper_name)
            elif state.on or state.kind in (lc.OLD, lc.PARTIAL):
                state = lc.turn_off(pid, memory)
                self._log("Lag compensation OFF: the server is back to normal JO hits.")
                self._events.note(f"Lag compensation OFF (pid {pid}).", kind="off", pid=pid)
                self._show_event_log()
        except lc.LagCompError as exc:
            return self._write_failed(str(exc), state)
        except Exception as exc:
            # Anything else (PermissionError writing the helper file, a path
            # Windows cannot take, ...) is a failed switch like any other:
            # shown, logged once, retried.  It used to escape, leave the box
            # ticked, the page saying "Off" and no retry (review 2026-12-15,
            # Server 9).
            return self._write_failed(
                f"Switching it {'on' if self._wish_on else 'off'} failed "
                f"({exc.__class__.__name__}: {exc}).", state)
        self._retry_at = 0.0
        self._fail_since = 0.0
        self._last_error = ""
        self._failed_text = ""
        took_over = self._takeover and self._wish_on
        self._takeover = False
        try:
            after = lc.server_state(pid, self._helper_name)
        except Exception:
            return state
        if took_over:
            # The admin ticked it to run it from here: say so in the block at
            # once, so a WolfRAT of the same version that ran it until now
            # sees this one as the owner and lets go (Server 10).
            lc.stamp_owner(memory, after)
        return after

    def _write_failed(self, text: str, state: lc.State) -> lc.State:
        """A switch that did not work.  Never untick on a failure: the admin
        asked for it on, so it stays ticked (and saved) and WolfRAT keeps
        trying.  Unticking here once left a server without lag compensation
        for four days."""
        now = time.monotonic()
        if not self._fail_since:
            self._fail_since = now
        delay = (FAST_RETRY_SECONDS if now - self._fail_since < FAST_RETRY_FOR
                 else RETRY_SECONDS)
        if text != self._last_error:
            self._last_error = text
            self._log("Lag compensation: " + text
                      + (" Still ticked - WolfRAT tries again every "
                         f"{FAST_RETRY_SECONDS} s for a minute, then every "
                         f"{RETRY_SECONDS} s." if self._wish_on else ""))
        if self._wish_on:
            self._retry_at = now + delay
            self._failed_text = ("⚠ NOT running: " + text + " The box stays "
                                 f"ticked; WolfRAT tries again every {delay} s.")
            if self._poll_now and delay < RETRY_SECONDS:
                self._retry_timer.start(delay * 1000 + 50)
        else:
            self._failed_text = "⚠ " + text
            # Not a retry of the click; only paces the repair of a half-done switch.
            self._retry_at = time.monotonic() + RETRY_SECONDS
        return state

    def _show_state(self, st: lc.State):
        if st.kind == lc.FOREIGN:
            text = ("⚠ Something else already changes the game's hit code in this server "
                    "(onHook's own lag compensation?). WolfRAT leaves it alone.")
            self._set_available(False)
        elif st.kind == lc.PARTIAL:
            text = ("⚠ Half switched: a change to the game's hit code did not finish. "
                    "WolfRAT is putting it right.")
        elif st.on and self._elsewhere:
            # This version's own helper, run by another WolfRAT (Server 10).
            text = ("\U0001F7E1 On, run by another WolfRAT that is open now"
                    + self._owner_words(st) + ", so this one leaves it alone. "
                    + ("Untick the box to switch it off, then tick it to run it from here."
                       if self._wish_on else "Tick the box to run it from here."))
        elif st.on:
            mode = "WATCH ONLY - counting, no hits changed" if st.observe else "ON"
            text = ("\U0001F7E2 " + mode + " (" + lc.describe_setting(
                self._shown_settings(st), self._server_wide_extra(st)) + ").")
            if not st.alive:
                text += " Waiting for players - an empty server does not run it."
        elif st.kind == lc.OLD:
            # Another WolfRAT version's helper has the game's calls (older or newer).
            if self._elsewhere:
                text = ("\U0001F7E1 On, run by another WolfRAT that is open now"
                        + self._owner_words(st) + ", so this one leaves it alone. "
                        + ("Untick the box to switch it off, then tick it to run it from here."
                           if self._wish_on else "Tick the box to run it from here."))
            elif self._wish_on:
                text = ("\U0001F7E1 On, from another WolfRAT version. Untick the box to "
                        "switch it off.")
            else:
                text = ("\U0001F7E1 On, from another WolfRAT version. Tick the box to run "
                        "it from this one (the numbers start again).")
        else:
            text = self._outside_off or "⚪ Off - normal JO hits."
        self.state_lbl.setText(text)

    # ------------------------------------------------------------- !mycomp
    def mycomp_line(self, name: str, limit: int) -> str:
        """The chat line for a player's !mycomp, read fresh from the server."""
        state = self._state
        if self._pid:
            try:
                state = lc.server_state(self._pid, self._helper_name)
            except lc.LagCompError:
                pass
        return lc.mycomp_line(state, name, limit)

    # ------------------------------------------------------------- numbers
    def _refresh_stats(self, force: bool = False):
        if not self._pid or not (force or self.isVisible()):
            return
        try:
            st = lc.server_state(self._pid, self._helper_name)
        except lc.LagCompError:
            return
        self._state = st
        self._show_reset_button(bool(st.shared))
        if not st.stats:
            self.totals_lbl.setText("No numbers yet - switch it on.")
            self._show_knife(None, None)
            self.autotune_lbl.setText("")
            self.players_table.setRowCount(0)
            self.bands_table.setRowCount(0)
            self.targets_table.setRowCount(0)
            self.whatif_group.setVisible(False)
            return
        s = st.stats
        self._tune_tick(st)                 # learn from this read; written on the next poll
        self._show_totals(st, s)
        self._show_players(s, st)
        self._show_targets(s)
        self._show_what_if(st, s)
        self._record_background(st)

    def _record_background(self, st: lc.State) -> None:
        if not self._pid or not st.stats or not st.settings:
            return
        s = st.stats
        now = time.time()
        snap_due = (now - self._last_record >= 30)
        settings = self._shown_settings(st)
        # Nothing counted since the last snapshot, and the one that says so is
        # written: neither the events log nor the history file is written again
        # until something is (an empty server wrote both every 30 s for hours).
        quiet = bool(snap_due and s.tests and not self._events.snapshot_wanted(self._pid, s))
        added_lines = self._events.record_poll(
            self._pid, s, settings, include_snapshot=snap_due, now=now)
        if added_lines:
            for ln in added_lines:
                if "Auto-tune min #" in ln and "->" in ln:
                    self._log("Lag compensation: " + ln.split("] ", 1)[-1])
            self._show_event_log()
        tuned = (self._tuner.summary(self._settings.tune_mode, lc.server_extra(st),
                                     since=now - s.seconds) if s.has_v6 and st.on else None)
        if quiet:
            self._last_record = now         # look again in 30 s
        elif snap_due and self._history.record(self._pid, s, settings, now, player_tune=tuned):
            self._last_record = now
            try:
                self._history.save()
            except Exception:
                pass
            self._show_history()

    # ------------------------------------------------ auto-tune per player
    def _shown_settings(self, st: lc.State) -> lc.Settings:
        """The settings to show and log for a helper: the block's own, with this
        WolfRAT's auto-tune per player when it runs that helper (the helper's
        own tune_mode is the retired server-wide one, always written Off)."""
        if st.settings is None:
            return self._settings
        if st.on:
            return dataclasses.replace(st.settings, tune_mode=self._settings.tune_mode)
        return st.settings

    @staticmethod
    def _server_wide_extra(st: lc.State) -> Optional[int]:
        """The Extra the retired server-wide auto-tune of an older WolfRAT still
        applies in this helper (None: it does not)."""
        s = st.stats
        if s is not None and s.has_tuner and s.tune_mode == lc.TUNE_APPLY:
            return s.tune_value_ms
        return None

    def _tune_tick(self, st: Optional[lc.State], memory=None) -> None:
        """Feed one read of the helper's tune rows to the tuner, log its moves,
        and with a write handle (``memory``) bring the server's per-player values
        to what it wants.  Only this WolfRAT's own helper, version 6, while on."""
        if (st is None or not st.on or st.stats is None or not st.stats.has_v6
                or self._elsewhere):
            # (Another WolfRAT runs this helper: its tuner learns and writes,
            # this one does neither; Server 10.)
            self._tune_pending = False
            return
        s = st.stats
        mode = self._settings.tune_mode
        g = lc.server_extra(st)
        now = time.time()
        moves = self._tuner.observe(s.player_tune, g, mode, now)
        for move in moves:
            self._log("Lag compensation: " + move["message"])
            evidence = {k: v for k, v in move.items() if k not in ("message", "time")}
            self._events.note(move["message"], kind="player_tune", now=now, pid=self._pid,
                              **evidence)
        if moves:
            self._show_event_log()
        wants = self._tuner.wants(s.player_tune, g, mode)
        apply = mode == lc.TUNE_APPLY
        if memory is not None:
            try:
                lc.sync_player_tune(memory, st, wants, apply)
                self._tune_pending = False
                self._tune_error = ""
            except Exception as exc:          # never takes the page down; tried next poll
                self._tune_pending = True
                if str(exc) != self._tune_error:
                    self._tune_error = str(exc)
                    self._log(f"Lag compensation: could not write auto-tune per player ({exc}).")
        else:
            apply_differs, changes = lc.tune_changes(s, wants, apply)
            self._tune_pending = bool(apply_differs or changes)
        self._tuner.save_if_due(now)

    def _players_menu_requested(self, pos) -> None:
        item = self.players_table.itemAt(pos)
        name_item = self.players_table.item(item.row(), 0) if item is not None else None
        if name_item is None:
            return
        name = name_item.data(Qt.ItemDataRole.UserRole) or name_item.text()
        menu = self.player_menu(name)
        menu.exec(self.players_table.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def player_menu(self, name: str) -> QMenu:
        """The right-click menu for one player of the table."""
        menu = QMenu(self)
        entry = self._tuner.entry(name)
        locked = bool(entry is not None and entry.locked)
        shown = name.replace("&", "&&")            # '&' would mark a shortcut key
        for text, action, enabled in (
                (MENU_LOCK, "lock", not locked),
                (MENU_LEARN, "learn", locked),
                (MENU_FORGET, "forget", entry is not None)):
            act = menu.addAction(text.format(name=shown))
            act.setEnabled(enabled)
            act.triggered.connect(lambda _checked=False, a=action: self._tune_admin(a, name))
        return menu

    def _tune_admin(self, action: str, name: str) -> None:
        """Lock a player to the server value, let them learn again, or forget
        what was learned.  Saved at once, and written into the server on the
        next poll (asked for now)."""
        if action == "lock":
            text = self._tuner.lock(name)
        elif action == "learn":
            text = self._tuner.unlock(name)
        else:
            text = self._tuner.forget(name)
        self._tuner.save()
        self._log("Lag compensation: " + text + ".")
        self._events.note(text, kind="player_tune", name=name, action=action)
        self._show_event_log()
        st = self._state
        if st is not None and st.stats is not None:
            self._show_totals(st, st.stats)
            self._show_players(st.stats, st)
            self._tune_pending = bool(st.on and st.stats.has_v6)
        if self._poll_now:
            self._poll_now()

    def shutdown(self) -> None:
        """WolfRAT is closing: keep what auto-tune per player has learned."""
        if self._tuner.dirty:
            self._tuner.save()

    def _show_totals(self, st: lc.State, s: lc.Stats):
        minutes = s.seconds // 60
        # Version 5: claymore shrapnel is not in the numbers below; it has its own line.
        notes = "".join(f"<br><span style='font-size:9pt'>{note}</span>"
                        for note in _claymore_notes(st, s))
        if not s.tests:
            self.totals_lbl.setText(self._with_reset_note(
                f"Counting for {minutes} min. No bullet checks from rewound players yet "
                f"(server tick {s.tick_us / 1000:.1f} ms).{notes}"))
        else:
            gain = s.gain_percent
            word = "would have" if st.observe else "counted"
            # Version 4: hits are live people only; dead bodies are counted apart.
            who = " on live players and bots" if s.has_v4 else ""
            dead = (f" · Dead bodies hit: {s.dead_hits:,} (not counted)"
                    if s.has_v4 and s.dead_hits > 0 else "")
            self.totals_lbl.setText(self._with_reset_note(
                f"<b>{s.hits:,}</b> hits{who} {word} with it, <b>{s.plain_hits:,}</b> without "
                f"(<b>{'-' if gain is None else '%+.0f%%' % gain}</b>)"
                f"<br>Saved <b>{s.gained:,}</b> · cost <b>{s.lost:,}</b>{dead}"
                f"<br><span style='font-size:9pt'>{minutes} min · {s.tests:,} bullet "
                f"checks · server tick {s.tick_us / 1000:.1f} ms</span>{notes}"))
        self._show_knife(st, s)
        self.autotune_lbl.setText(self._tune_status_html(st, s))

    def _show_knife(self, st: Optional[lc.State], s: Optional[lc.Stats]) -> None:
        """The knife, crew, send-budget and hit-fix lines; a line with nothing to
        say is hidden."""
        for lbl, text in ((self.knife_lbl, knife_line(st, s) if s is not None else ""),
                          (self.crew_lbl, crew_line(st, s) if s is not None else ""),
                          (self.budget_lbl, budget_line(st, s) if s is not None and st is not None else ""),
                          (self.hitfix_lbl, hitfix_line(st, s) if s is not None and st is not None else "")):
            lbl.setText(text)
            lbl.setVisible(bool(text))

    def _tune_status_html(self, st: lc.State, s: lc.Stats) -> str:
        """Auto-tune per player: who differs from the server value, who sits at
        the top limit, who is locked.  (The retired server-wide auto-tune has no
        line here any more; while an older WolfRAT's helper still applies its
        value, the state line above says which Extra is in use.)"""
        if (st.on and not self._elsewhere) or st.kind == lc.STOCK:
            lines = self._tuner.status_lines(lc.server_extra(st), self._settings.tune_mode,
                                             has_v6=s.has_v6, on_now=[p.name for p in s.players])
            parts = [html.escape(line) for line in lines]
        else:
            parts = []                      # another WolfRAT's helper: not this tuner's
        return "<br>".join(parts)

    def _show_players(self, s: lc.Stats, st: Optional[lc.State] = None):
        rows = sorted(s.players, key=lambda p: -p.ping)
        tune = {r.slot: r for r in s.player_tune} if s.has_v6 else {}
        mode = self._settings.tune_mode
        g = lc.server_extra(st) if st is not None else self._settings.extra_ms
        mine = st is None or (st.on and not self._elsewhere)   # this WolfRAT runs it
        self.players_table.setRowCount(len(rows))
        for r, p in enumerate(rows):
            rewind = f"{p.rewind_ms} ms" if p.rewind_ms else "none"
            row = tune.get(p.slot)
            if row is not None and row.name == p.name and mine:
                own, tip = self._tuner.own_text(row, g, mode), self._tuner.tooltip(row, g, mode)
            elif s.has_v6 or not mine:
                own, tip = "-", ""
            else:
                own, tip = "server", OLDER_HELPER_TIP
            cells = [p.name, str(p.ping), rewind, own, f"{p.tests:,}", f"{p.hits:,}",
                     f"{p.plain_hits:,}", _gain_text(p.hits, p.plain_hits)]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                else:
                    item.setData(Qt.ItemDataRole.UserRole, p.name)
                if c == OWN_COLUMN and tip:
                    item.setToolTip(tip)
                self.players_table.setItem(r, c, item)

    def _fill(self, table: QTableWidget, rows: list):
        table.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(r, c, item)

    def _show_targets(self, s: lc.Stats):
        if not s.has_targets:
            self.bands_table.setRowCount(0)
            self.targets_table.setRowCount(0)
            self.targets_note.setText(TARGETS_HELP + "<br><b>This server runs an older helper "
                                      "- tick the box again to load the new one.</b>")
            return
        self.targets_note.setText(TARGETS_HELP)
        # Version 4 adds one row for the AI soldiers ("On" = bots on the map now).
        bands = list(s.bands) + ([s.bot_totals] if s.has_v4 and s.bot_totals else [])
        self.bands_table.setMinimumHeight(110 + 24 * max(0, len(bands) - lc.BANDS))
        self._fill(self.bands_table, [
            [b.label, str(b.players), f"{b.close_low:,}", _pct(b.hits_low, b.close_low),
             f"{b.close_lag:,}", _pct(b.hits_lag, b.close_lag),
             _pct(b.plain_lag, b.close_lag_plain), f"{b.gained:,}", f"{b.lost:,}"]
            for b in bands])
        rows = sorted(s.targets, key=lambda t: -t.ping)
        self._fill(self.targets_table, [
            [t.name, str(t.ping), f"{t.close_low:,}", _pct(t.hits_low, t.close_low),
             f"{t.close_lag:,}", _pct(t.hits_lag, t.close_lag),
             _pct(t.plain_lag, t.close_lag_plain), f"{t.gained:,}", f"{t.lost:,}"]
            for t in rows])

    def _show_what_if(self, st: lc.State, s: lc.Stats):
        """One row per shooter ping band that has bullets; the best rewind of
        each row in bold; under it the rewind with the most hits overall."""
        self.whatif_group.setVisible(s.has_v4)
        if not s.has_v4:
            return
        labels = _whatif_columns(s.what_if_offsets)
        if labels != self._whatif_labels:
            self._whatif_labels = labels
            self.whatif_table.setHorizontalHeaderLabels(labels)
        rows = [r for r in s.what_if if r.steps]
        table = self.whatif_table
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            best = max(row.hits) if row.hits else 0
            cells = [row.label] + [f"{n:,}" for n in row.hits] + [f"{row.steps:,}"]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if best and 1 <= c <= len(row.hits) and row.hits[c - 1] == best:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                table.setItem(r, c, item)
        # Just tall enough for its rows (and a scroll bar on a narrow window).
        table.setFixedHeight(table.horizontalHeader().sizeHint().height() + 24 * max(1, len(rows))
                             + table.horizontalScrollBar().sizeHint().height()
                             + 2 * table.frameWidth() + 2)
        bullets, best_cols = s.what_if_best(st.settings.min_ping_ms if st.settings else 0)
        if best_cols:
            names = " and ".join(labels[1 + c] for c in best_cols)
            self.whatif_best_lbl.setText(f"Most hits overall: <b>{names}</b>")
        else:
            self.whatif_best_lbl.setText(
                f"Most hits overall: not enough yet ({bullets:,} of "
                f"{lc.WHATIF_MIN_BULLETS} close checks)")

    def _show_history(self):
        # A row value of the wrong kind (a hand-edited file: "hits": null) is
        # shown as 0 / blank instead of stopping WolfRAT opening (review
        # 2026-12-15, Server 3; the file itself is read by safe_store).
        def num(value) -> int:
            return value if isinstance(value, int) and not isinstance(value, bool) else 0

        def words(value) -> str:
            return value if isinstance(value, str) else ("" if value is None else str(value))

        rows = [h for h in reversed(self._history.rows) if isinstance(h, dict)]
        self.history_table.setRowCount(len(rows))
        for r, h in enumerate(rows):
            hits, plain = num(h.get("hits")), num(h.get("plain_hits"))
            cells = [words(h.get("started")), words(h.get("minutes")), words(h.get("setting")),
                     f"{hits:,}", f"{plain:,}", _gain_text(hits, plain)]
            for c, text in enumerate(cells):
                self.history_table.setItem(r, c, QTableWidgetItem(text))

    # ------------------------------------------------------------ settings
    _LABEL = "Lag compensation settings (wolfrat_lag_comp.json)"
    _NUMBERS = ("extra_ms", "max_ms", "min_ping_ms", "tune_mode", "knife_mode", "send_budget",
                "defaults_level")
    _FLAGS = ("on", "observe", "reapply", "auto_enabled_once")

    def _load(self) -> dict:
        # safe_store + one check per value (review-1215 01-server 3,
        # 17-core pattern 1): a value of the wrong kind is dropped (its own
        # default is used, one log line) instead of stopping WolfRAT opening.
        data = safe_store.load_data(self._file, label=self._LABEL)
        for keys, kind in ((self._NUMBERS, int), (self._FLAGS, bool)):
            for key in keys:
                if key in data:
                    value = safe_store.pick(data, key, None, kind, label=self._LABEL)
                    if value is None:
                        del data[key]
                    else:
                        data[key] = value
        return data

    def _show_event_log(self):
        text = "\n".join(self._events.lines[-80:]) if self._events.lines else "No events logged yet."
        if self.event_log_edit.toPlainText() != text:
            self.event_log_edit.setPlainText(text)
            sb = self.event_log_edit.verticalScrollBar()
            if sb:
                sb.setValue(sb.maximum())

    def _copy_log(self):
        cb = QApplication.clipboard()
        if cb:
            cb.setText("\n".join(self._events.lines))

    def _save(self):
        s = self._settings
        data = {"on": self._wish_on, "observe": s.observe, "extra_ms": s.extra_ms,
                "max_ms": s.max_ms, "min_ping_ms": s.min_ping_ms,
                "tune_mode": s.tune_mode, "knife_mode": s.knife_mode,
                "send_budget": s.send_budget,
                "reapply": self._reapply,
                "auto_enabled_once": self._auto_enabled_once,
                "defaults_level": self._defaults_level}
        if not safe_store.save(self._file, data, label=self._LABEL):
            self._log("Lag compensation: could not save settings (the log says why).")
