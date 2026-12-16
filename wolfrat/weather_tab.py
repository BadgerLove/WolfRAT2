"""The Weather tab.  All the game knowledge lives in ``wolfrat.weather``."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QListWidget,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from wolfrat import map_timeline
from wolfrat import safe_store
from wolfrat import weather
from wolfrat import whisper
from wolfrat import server_link
from wolfrat import server_process
from wolfrat import weather_dynamic
from wolfrat.weather_dynamic_page import DynamicPage
from wolfrat import wildlife
from wolfrat.weather_wildlife_page import WildlifePage
from wolfrat.sky_page import SkyPage
from wolfrat import sky
from wolfrat.protocol import wire_log
from wolfrat.runtime import DesktopRuntime
from wolfrat.admin_commands import MAX_CHAT_LEN

# A mod who types no minutes gets the Manual page's "hold for" time; when that
# is "until I clear it", this instead - only the tab itself can hold forever.
MOD_FALLBACK_MINUTES = 10

# Every chat command a mod can use on this tab (Dale 2026-10-09: "add all the
# commands into there").  [minutes] left out = the Manual page's time.
ALL_COMMANDS_HELP = (
    "<b>Weather</b> - add minutes, e.g. !storm 10<br>"
    "!storm &nbsp;!rain &nbsp;!drizzle &nbsp;!overcast &nbsp;!fog &nbsp;!snow &nbsp;!blizzard<br>"
    "!fog 80m &nbsp;- fog that close (20-1500 m) &nbsp; !fog thick 10 &nbsp;- thick (60 m), medium "
    "(150) or light (400), for 10 min. Works on !storm, !rain... too<br>"
    "!clear 30 &nbsp;- dry sky for 30 min, then the map's own<br>"
    "!weather storm 10 &nbsp;- same as !storm 10<br>"
    "<b>Changing weather</b><br>"
    "!weather on &nbsp;/ &nbsp;!weather off<br>"
    "!weather on rare / normal / frequent / always<br>"
    "!weather on custom 5 20 &nbsp;- 5-20 min clear between fronts<br>"
    "<b>Effects</b><br>"
    "!quake 5 &nbsp;- earthquake, 5 s (40 at most)<br>"
    "!lightning &nbsp;- a lightning flash &nbsp; !lightning far &nbsp;- distant<br>"
    "!lightning red &nbsp;- red flash (yellow, green, blue, purple, pink, #ff00ff...;"
    " needs the Sky page set up)<br>"
    "<b>Sky colours</b> - switched on on the Sky page<br>"
    "!sky toxic &nbsp;- until the map changes<br>"
    "!sky toxic 10 &nbsp;- for 10 minutes<br>"
    "!sky off &nbsp; !sky demo &nbsp; !sky list"
)

_PRESET_BUTTONS = (
    ("storm", "⛈️ Storm"), ("rain", "🌧️ Rain"), ("drizzle", "🌦️ Drizzle"),
    ("fog", "🌫️ Fog"), ("blizzard", "🌨️ Blizzard"), ("snow", "❄️ Snow"),
    ("overcast", "☁️ Overcast"),
)

_HELP = (
    "<b>What this does.</b> Joint Ops maps normally decide their own weather, "
    "and it plays the same way every time. This tab changes the sky on the "
    "<b>server</b>, and the server already tells every player what the sky is "
    "doing - so everybody sees the same rain, snow, fog and cloud, with the "
    "normal game. Nobody needs to download anything."
    "<br><br><b>Needs:</b> WolfRAT running on the same PC as the game server "
    "(it changes the numbers inside the running server). Over a remote "
    "connection the tab stays greyed out."
    "<br><br><b>Good to know</b>"
    "<br>• Weather fades in and out over the fade time - it is not instant."
    "<br>• A map change resets the sky; WolfRAT puts your weather back about 20 "
    "seconds after the map has loaded, for as long as it is active."
    "<br>• Fog can only come closer than the map's own view distance, never "
    "further."
    "<br>• <b>Wind</b> is how fast the clouds race across the sky. The game has no wind "
    "direction players can see - the clouds always drift the same way, only faster or slower. "
    "Maps use 15 to about 200. Untick Wind and the map keeps its own."
    "<br>• Earthquake really does nudge players and vehicles about a little."
    "<br>• <b>Lightning and thunder</b> need one tiny script file on the server. Press "
    "<b>Install lightning add-on</b> below (or <b>Link WolfRAT to the server</b> on the Server "
    "tab) and WolfRAT puts it there; it switches on at the next map change. Players still "
    "download nothing."
)


def scroll_column() -> tuple:
    """(scroll area, layout to fill): a column that grows a scroll bar when
    the window is too short for it, and looks like plain layout when not."""
    host = QWidget()
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 6, 0)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(host)
    return area, layout


class WeatherTab(QWidget):
    """Presets, custom dials, timed weather and mod chat commands."""

    POLL_MS = 5000
    SETTLE_SECONDS = 20      # after a (re)connect or map change, before writing
    ADMIN_NAME_WAIT = 90     # longest wait for the admin list to agree with the server's map

    link_changed = pyqtSignal()   # after every poll: the Server tab's link box redraws

    def __init__(
        self,
        runtime: DesktopRuntime | None = None,
        send_chat: Optional[Callable[[str], object]] = None,
        button_cls: type = QPushButton,
        attach: Callable[..., tuple] = weather.attach_local_server,
        context: Optional[Callable[[], dict]] = None,
        map_list: Optional[Callable[[], list]] = None,
        server_pids: Callable[[], list] = weather.find_process_ids,
    ):
        super().__init__()
        self.runtime = runtime or DesktopRuntime.production()
        self._send_chat = send_chat
        self._button_cls = button_cls
        self._attach = attach
        self._server_pids = server_pids
        # context() -> {"connected": bool, "map": str | None, "players": int}
        self._context = context
        self._map_list = map_list
        self._dynamic = weather_dynamic.DynamicWeather(clock=time.monotonic)
        self._settled_key = None
        self._settled_since = 0.0
        self.current_map = None
        self._sky_before = None        # the sky as we found it, before our front
        self._sky_before_map = None

        self._controller: Optional[weather.WeatherController] = None
        self._memory = None
        self._held_end = None          # server_process.server_end() when the handle was opened
        self._writable = False
        # Windows refused the writable handle but a read-only one worked
        # (01-server 34b): the reason, and when the poll may ask again.
        self._write_refused = ""
        self._write_retry_at = 0.0
        self._schedule = weather.WeatherSchedule()
        self._timed = map_timeline.Runner("weather")   # the map's timed steps (Dynamic page)
        self._timed_weather = None                       # what they put in the schedule
        self._map_watch = map_timeline.MapWatch()        # the map the server really has loaded
        self._map_changing = False                       # round over, loading or just loaded
        self._map_end_done = False                       # this map's last-minute clear has run
        self._last_problem = ""
        self._looked = False           # tried to find the server at least once
        self._server_missing = False   # last attempt: no jointops.exe at all
        self._script_answer = None     # the add-on's last answer (None = not asked)
        self._last_reading = None      # the last poll's weather.Reading (the phone page reads it)

        self._settings_file = self.runtime.path("wolfrat_weather.json")
        self._settings = {
            "mods_enabled": False, "announce": True, "minutes": 10,
            "precip": 60, "snow": False, "overcast": 80, "fog_on": False,
            "fog_metres": 300, "fade": 25, "wind_on": False, "wind": 150,
            "dynamic": {}, "seen_maps": {}, "timelines": {},
            "linked": False,
            "wildlife": {},
        }
        self._sharks = wildlife.SharkKeeper()
        # Other pages that work on the same server handle (the Live patches
        # page): wants_write() / server_tick(memory, writable) / no_server(text)
        self._server_tickers = []
        self._load_settings()
        # What WolfRAT had on the server when it last ran (14-weather 8): taken
        # up on the first settled poll, only on the same map load.
        self._now_file = self.runtime.path(weather.NOW_FILE)
        self._now_saved = safe_store.load_data(self._now_file, label=self._NOW_LABEL)
        self._now_written: Optional[dict] = None
        self._resume_pending = bool(self._now_saved.get("map"))
        self._resume_since: Optional[float] = None
        self._weather_unknown = False          # "unknown after a restart" on the Manual page

        self._build_ui()
        for text in getattr(self, "_sub_page_problems", []):
            self.log(text)                       # said on the tab, once
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(self.POLL_MS)
        QTimer.singleShot(0, self._poll)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        outer = QVBoxLayout(self)
        self.status_lbl = QLabel("Looking for a game server on this PC...")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("font-size: 10pt; color: #c8b040; padding: 4px;")
        outer.addWidget(self.status_lbl)

        self.sky_lbl = QLabel("")
        self.sky_lbl.setStyleSheet("font-size: 9pt; color: #a89830; padding: 0 4px 6px 4px;")
        outer.addWidget(self.sky_lbl)

        self.pages = QTabWidget()
        outer.addWidget(self.pages, 1)
        manual_page = QWidget()
        self.pages.addTab(manual_page, "Manual")
        # Each sub-page is built with a fallback (round 2, verify 14 #2): one
        # that can't read its settings starts with its defaults and says so,
        # instead of taking the whole tab - and the chat helper, private
        # welcome, keep stats, lag comp and live patches that run through it -
        # down.  The owner's file is left as it is.
        self.dynamic_page = self._sub_page(
            "Dynamic",
            lambda: DynamicPage(
                weather_dynamic.DynamicConfig.from_json(self._settings.get("dynamic")),
                button_cls=self._button_cls, map_list=self._map_list,
                timelines=self._settings.get("timelines")),
            lambda: DynamicPage(weather_dynamic.DynamicConfig(), button_cls=self._button_cls,
                                map_list=self._map_list, timelines={}))
        self.dynamic_page.load_seen(self._settings.get("seen_maps"))
        self.dynamic_page.changed.connect(self._dynamic_changed)
        self.pages.addTab(self.dynamic_page, "Dynamic")
        self._dynamic_was_on = self.dynamic_page.config().enabled
        # Sky colours (Dale 2026-10-09): after Dynamic, before Wildlife
        def sky(path):
            return SkyPage(
                path,
                log=lambda text: self.log(text),
                send_chat=self._send_chat,
                flash=lambda far=False: self._flash("Sky", far),
                poll_now=self.poll_now,
                map_list=self._map_list,
                server_dir=self._server_dir,
                button_cls=self._button_cls,
            )
        # A Sky page that can't read wolfrat_sky.json works on a separate file of
        # defaults, so the owner's file is never written over.
        self.sky_page = self._sub_page(
            "Sky", lambda: sky(self.runtime.path("wolfrat_sky.json")),
            lambda: sky(self.runtime.path("wolfrat_sky.defaults.json")))
        self.pages.addTab(self.sky_page, "🎨 Sky")
        # timed steps live on the Dynamic page; their sky colours come from the Sky page
        self.dynamic_page.sky_choices = lambda: [(s.key, s.label) for s in self.sky_page.scenes()]
        self.dynamic_page.refresh_sky_choices()
        self.sky_page.timeline_steps = self.dynamic_page.steps_for
        self.sky_page.live_context = self._server_context
        # its automatic steps wait for the restart decision (14-weather 8)
        self.sky_page.waiting_for_restart = self._resume_pending
        self.sky_page.map_loads = lambda: self._map_watch.loads
        self.pages.currentChanged.connect(self._page_shown)
        self.wildlife_page = self._sub_page(
            "Wildlife", lambda: WildlifePage(self._settings.get("wildlife")),
            lambda: WildlifePage({}))
        self.wildlife_page.changed.connect(self._wildlife_changed)
        self._wildlife_last = self.wildlife_page.config()     # what the log compares with
        self.pages.addTab(self.wildlife_page, "🦈 Wildlife")

        # Some servers sit on a 1024x768 desktop: each column scrolls on its
        # own instead of squeezing its buttons and cutting the help text off.
        root = QHBoxLayout(manual_page)
        left_scroll, left = scroll_column()
        right_scroll, right = scroll_column()
        root.addWidget(left_scroll, 3)
        root.addWidget(right_scroll, 2)

        # -- presets
        preset_group = QGroupBox("Weather now")
        preset_box = QVBoxLayout()
        grid = QGridLayout()
        self._action_widgets = []
        for index, (name, label) in enumerate(_PRESET_BUTTONS):
            button = self._button_cls(label)
            button.setToolTip(weather.PRESETS[name].describe())
            button.clicked.connect(lambda _=False, n=name: self._start_preset(n))
            button.setMinimumHeight(button.sizeHint().height())     # never squeezed into its neighbour
            grid.addWidget(button, index // 4, index % 4)
            self._action_widgets.append(button)
        preset_box.addLayout(grid)

        time_row = QHBoxLayout()
        time_row.addWidget(QLabel("Keep it for"))
        self.minutes_spin = QSpinBox()
        self.minutes_spin.setRange(0, weather.MAX_MINUTES)
        self.minutes_spin.setValue(int(self._settings["minutes"]))
        self.minutes_spin.setSpecialValueText("until I clear it")
        self.minutes_spin.setSuffix(" min")
        self.minutes_spin.setMinimumWidth(120)
        self.minutes_spin.valueChanged.connect(self._save)
        time_row.addWidget(self.minutes_spin)
        time_row.addStretch()
        self.clear_btn = self._button_cls("☀️ Clear the weather")
        self.clear_btn.clicked.connect(self._clear)
        time_row.addWidget(self.clear_btn)
        self._action_widgets.append(self.clear_btn)
        preset_box.addLayout(time_row)

        self.active_lbl = QLabel("No weather set by WolfRAT.")
        self.active_lbl.setStyleSheet("font-size: 9pt; color: #a89830;")
        preset_box.addWidget(self.active_lbl)
        preset_group.setLayout(preset_box)
        left.addWidget(preset_group)

        # -- custom
        custom_group = QGroupBox("Make your own")
        custom = QGridLayout()
        self.precip_slider, self.precip_val = self._slider(0, 100, self._settings["precip"], "%")
        self.overcast_slider, self.overcast_val = self._slider(0, 100, self._settings["overcast"], "%")
        self.fog_slider, self.fog_val = self._slider(50, 1500, self._settings["fog_metres"], " m")
        self.fade_slider, self.fade_val = self._slider(1, 120, self._settings["fade"], " s")
        self.wind_slider, self.wind_val = self._slider(0, weather.WIND_MAX, self._settings["wind"], "")
        self.wind_val.setMinimumWidth(96)
        self.wind_slider.valueChanged.connect(lambda v: self.wind_val.setText(weather.wind_text(v)))
        self.wind_val.setText(weather.wind_text(self.wind_slider.value()))
        self.wind_cb = QCheckBox("Wind")
        self.wind_cb.setToolTip("How fast the clouds race across the sky. Unticked = the map's own wind.")
        self.wind_cb.setChecked(bool(self._settings["wind_on"]))
        self.wind_cb.toggled.connect(self.wind_slider.setEnabled)
        self.wind_cb.toggled.connect(self._save)
        self.wind_slider.setEnabled(self.wind_cb.isChecked())
        self.snow_cb = QCheckBox("as snow")
        self.snow_cb.setChecked(bool(self._settings["snow"]))
        self.snow_cb.toggled.connect(self._save)
        self.fog_cb = QCheckBox("Fog at")
        self.fog_cb.setChecked(bool(self._settings["fog_on"]))
        self.fog_cb.toggled.connect(self.fog_slider.setEnabled)
        self.fog_cb.toggled.connect(self._save)
        self.fog_slider.setEnabled(self.fog_cb.isChecked())

        custom.addWidget(QLabel("Rain / snow"), 0, 0)
        custom.addWidget(self.precip_slider, 0, 1)
        custom.addWidget(self.precip_val, 0, 2)
        custom.addWidget(self.snow_cb, 0, 3)
        custom.addWidget(QLabel("Overcast"), 1, 0)
        custom.addWidget(self.overcast_slider, 1, 1)
        custom.addWidget(self.overcast_val, 1, 2)
        custom.addWidget(self.fog_cb, 2, 0)
        custom.addWidget(self.fog_slider, 2, 1)
        custom.addWidget(self.fog_val, 2, 2)
        custom.addWidget(self.wind_cb, 3, 0)
        custom.addWidget(self.wind_slider, 3, 1)
        custom.addWidget(self.wind_val, 3, 2, 1, 2)
        custom.addWidget(QLabel("Fade over"), 4, 0)
        custom.addWidget(self.fade_slider, 4, 1)
        custom.addWidget(self.fade_val, 4, 2)
        self.apply_btn = self._button_cls("Apply")
        self.apply_btn.clicked.connect(self._start_custom)
        custom.addWidget(self.apply_btn, 4, 3)
        self._action_widgets.append(self.apply_btn)
        custom.setColumnStretch(1, 1)
        custom_group.setLayout(custom)
        left.addWidget(custom_group)

        # -- quake
        quake_group = QGroupBox("Earthquake and lightning")
        quake_row = QHBoxLayout()
        self.quake_spin = QSpinBox()
        self.quake_spin.setRange(1, weather.QUAKE_MAX_SECONDS)
        self.quake_spin.setValue(5)
        self.quake_spin.setSuffix(" s")
        quake_row.addWidget(self.quake_spin)
        self.quake_btn = self._button_cls("🌋 Shake")
        self.quake_btn.clicked.connect(lambda: self._quake(self.quake_spin.value(), "WolfRAT"))
        quake_row.addWidget(self.quake_btn)
        self._action_widgets.append(self.quake_btn)
        self.flash_btn = self._button_cls("⚡ Lightning")
        self.flash_btn.setToolTip("One flash and a roll of thunder for everybody.")
        self.flash_btn.clicked.connect(lambda: self._flash("WolfRAT"))
        self.flash_btn.setEnabled(False)
        quake_row.addWidget(self.flash_btn)
        self.far_flash_btn = self._button_cls("🌩️ Distant")
        self.far_flash_btn.setToolTip("Lightning on the horizon, thunder a moment later.")
        self.far_flash_btn.clicked.connect(lambda: self._flash("WolfRAT", far=True))
        self.far_flash_btn.setEnabled(False)
        quake_row.addWidget(self.far_flash_btn)
        self.install_btn = self._button_cls("Install lightning add-on")
        self.install_btn.setToolTip(
            "Lightning is the one thing the game will not do on command without a tiny script "
            "on the server. This puts that script (server.wac) in your server folder for you. "
            "It does nothing unless WolfRAT asks, and players download nothing."
        )
        self.install_btn.clicked.connect(self._install_addon)
        self.install_btn.setVisible(False)
        quake_row.addWidget(self.install_btn)
        quake_row.addStretch()
        quake_box = QVBoxLayout()
        quake_box.addLayout(quake_row)
        self.flash_lbl = QLabel("")
        self.flash_lbl.setWordWrap(True)
        self.flash_lbl.setStyleSheet("font-size: 9pt; color: #a89830;")
        self.flash_lbl.setMinimumWidth(240)
        self.flash_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        quake_box.addWidget(self.flash_lbl)
        quake_group.setLayout(quake_box)
        left.addWidget(quake_group)
        left.addStretch()

        # -- right column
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

        chat_group = QGroupBox("In-game commands")
        chat_box = QVBoxLayout()
        self.mods_cb = QCheckBox("Let mods change the weather from chat")
        self.mods_cb.setChecked(bool(self._settings["mods_enabled"]))
        self.mods_cb.setToolTip(
            "!storm 10   !rain   !snow   !blizzard   !fog   !drizzle   !overcast\n"
            "!clear 30   !quake 5   !weather <name> [minutes]\n"
            "!clear 30 = no rain or cloud for 30 min, then the map's own sky.\n"
            "No minutes typed = the 'Keep it for' time on the Manual page "
            f"({MOD_FALLBACK_MINUTES} min when that says 'until I clear it')."
        )
        self.mods_cb.toggled.connect(self._save)
        chat_box.addWidget(self.mods_cb)
        self.announce_cb = QCheckBox("Announce weather changes in chat")
        self.announce_cb.setChecked(bool(self._settings["announce"]))
        self.announce_cb.toggled.connect(self._save)
        chat_box.addWidget(self.announce_cb)
        cmds = QLabel(ALL_COMMANDS_HELP)
        cmds.setTextFormat(Qt.TextFormat.RichText)
        cmds.setWordWrap(True)
        cmds.setStyleSheet("font-size: 9pt; color: #a89830;")
        cmds.setMinimumWidth(240)
        cmds.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        chat_box.addWidget(cmds)
        chat_group.setLayout(chat_box)
        right.addWidget(chat_group)
        # the switches first, the reading matter under them: on a short
        # window the help is what should need scrolling to, not the tick boxes
        right.addWidget(help_group)

        log_group = QGroupBox("Weather log")
        log_box = QVBoxLayout()
        self.log_list = QListWidget()
        self.log_list.setMinimumHeight(110)
        log_box.addWidget(self.log_list)
        log_group.setLayout(log_box)
        right.addWidget(log_group, 1)

        self._set_available(False)

    def _slider(self, low, high, value, suffix):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setValue(max(low, min(high, int(value))))
        label = QLabel(f"{slider.value()}{suffix}")
        label.setMinimumWidth(56)
        slider.valueChanged.connect(lambda v, l=label, s=suffix: l.setText(f"{v}{s}"))
        slider.sliderReleased.connect(self._save)
        return slider, label

    def _set_available(self, available: bool):
        for widget in self._action_widgets:
            widget.setEnabled(available)
        self.wildlife_page.set_available(available)

    # ------------------------------------------------------------ plumbing
    def _sub_page(self, name, build, fallback):
        try:
            return build()
        except Exception as exc:
            text = (f"The {name} page could not read its settings ({exc.__class__.__name__}: {exc}). "
                    "It starts with its defaults; your settings file is left as it is.")
            self._sub_page_problems = getattr(self, "_sub_page_problems", []) + [text]
            try:
                from wolfrat.protocol import wire_log
                wire_log(f"[WEATHER] {text}")
            except Exception:
                pass
            return fallback()

    def log(self, message: str):
        self.log_list.addItem(f"[{time.strftime('%H:%M:%S')}] {message}")
        self.log_list.scrollToBottom()
        while self.log_list.count() > 200:
            self.log_list.takeItem(0)
        wire_log(f"[WEATHER] {message}")

    _LABEL = "Weather settings, map rules and timed steps (wolfrat_weather.json)"
    _NOW_LABEL = "What WolfRAT had on the server (wolfrat_weather_now.json)"
    RESUME_WAIT = 60.0       # seconds to wait for GameTime before saying 'unknown'

    # --------------------------------------- after a restart (14-weather 8)
    def _restart_tick(self, controller, map_name: Optional[str], settled: bool) -> None:
        """Once, on the first settled poll after WolfRAT starts: was the saved
        weather / sky put on THIS map load?  Yes: hold it again (nothing
        announced, nothing written now).  Can't tell: say 'unknown after a
        restart'.  Another load: nothing (the load put the map's own back)."""
        if not self._resume_pending or not settled or not map_name or self._memory is None:
            return
        now = time.monotonic()
        if self._resume_since is None:
            self._resume_since = now
        try:
            minutes = self.sky_page.time_left()
        except Exception:
            minutes = None
        end_at = weather.map_end_estimate(minutes, time.time())
        saved = self._now_saved
        same = weather.same_load(saved, map_name, getattr(self._memory, "pid", None), end_at)
        if same is None and now - self._resume_since < self.RESUME_WAIT:
            return                              # GameTime may come in a moment
        self._resume_pending = False
        self.sky_page.waiting_for_restart = False
        lines = []
        held = weather.weather_from_json(saved.get("weather"))
        if held is not None and self._schedule.active is None:
            if same is True:
                until = (saved.get("weather") or {}).get("until")
                left = None if not isinstance(until, (int, float)) else until - time.time()
                if left is not None and left <= 0:
                    cleared = False
                    if self._writable:
                        try:
                            self._schedule.clear(controller)
                            cleared = True
                        except Exception as exc:
                            lines.append(f"Weather: could not clear the held weather ({exc}).")
                    if cleared:
                        lines.append("Weather: the held weather ran out while WolfRAT was off - "
                                     "cleared.")
                        self._announce("The weather is clearing.")
                    else:
                        # Reading only (Windows refused the write handle): nothing
                        # was cleared, so nothing is said (round 2, verify #7).
                        lines.append("Weather: the held weather ran out while WolfRAT was off, "
                                     "but WolfRAT can only read the server now - not cleared.")
                else:
                    self._schedule.resume(held, left)
                    lines.append(f"Weather: picked up {held.describe()} after the restart "
                                 "(same map load).")
            elif same is None:
                self._weather_unknown = True
                lines.append("Weather: unknown after the restart - WolfRAT may have had "
                             f"{held.describe()} on; it can't tell if this is the same map load.")
        try:
            line = self.sky_page.take_up(saved, same, map_name)
        except Exception as exc:                       # never takes the weather down
            line = f"Sky: could not take up the sky after the restart ({exc})."
        if line:
            lines.append(line)
        for line in lines:
            self.log(line)
        self._now_written = None                       # write today's record from here on

    def _remember_now(self, map_name: Optional[str]) -> None:
        """Keep wolfrat_weather_now.json up to date: the held weather (not a
        timed step's: that comes due again by itself), the Sky page's state,
        the map, the server process and the map's end.  Written only when it
        changes; never before the restart decision (it would wipe the record
        that decision needs)."""
        if self._resume_pending or self._memory is None or not map_name:
            return
        held = self._schedule.active
        record = {"map": map_name, "pid": getattr(self._memory, "pid", None)}
        if held is not None and held is not self._timed_weather:
            left = self._schedule.seconds_left()
            record["weather"] = dict(weather.weather_to_json(held),
                                     until=None if left is None else time.time() + left)
        try:
            record.update(self.sky_page.restart_state())
        except Exception as exc:                       # pragma: no cover - belt and braces
            wire_log(f"[SKY] restart state: {exc}")
        try:
            minutes = self.sky_page.time_left()
        except Exception:
            minutes = None
        end_at = weather.map_end_estimate(minutes, time.time())
        last = self._now_written or {}
        same_place = last.get("map") == map_name and last.get("pid") == record["pid"]
        old_end = last.get("end_at") if same_place else None
        if end_at is None or (old_end is not None and abs(old_end - end_at) <= weather.END_DRIFT):
            end_at = old_end
        record["end_at"] = end_at
        compare = {k: v for k, v in record.items() if k != "weather"}
        compare["weather"] = {k: v for k, v in (record.get("weather") or {}).items()
                              if k != "until"}
        if "sky" in compare:
            compare["sky"] = {k: v for k, v in record["sky"].items() if k != "until"}
        last_compare = (self._now_written or {}).get("_compare")
        if compare == last_compare:
            return
        if safe_store.save(self._now_file, record, label=self._NOW_LABEL):
            self._now_written = dict(record, _compare=compare)

    def _load_settings(self):
        """safe_store + one check per value (review-1215 14-weather 2,
        17-core pattern 1): a damaged file is kept aside and the owner told
        (never wiped at the first poll); a value of the wrong kind falls back
        to its own default instead of stopping WolfRAT opening."""
        saved = safe_store.load_data(self._settings_file, label=self._LABEL)
        for key, default in list(self._settings.items()):
            if key in saved:
                self._settings[key] = safe_store.pick(saved, key, default, type(default),
                                                      lo=0 if type(default) is int else None,
                                                      label=self._LABEL)
        try:
            weather_dynamic.DynamicConfig.from_json(self._settings.get("dynamic"))
        except Exception:
            safe_store.pick({"dynamic": None}, "dynamic", {}, dict, label=self._LABEL)
            self._settings["dynamic"] = {}

    def _save(self, *_):
        self._settings.update({
            "mods_enabled": self.mods_cb.isChecked(),
            "announce": self.announce_cb.isChecked(),
            "minutes": self.minutes_spin.value(),
            "precip": self.precip_slider.value(),
            "snow": self.snow_cb.isChecked(),
            "overcast": self.overcast_slider.value(),
            "fog_on": self.fog_cb.isChecked(),
            "fog_metres": self.fog_slider.value(),
            "fade": self.fade_slider.value(),
            "wind_on": self.wind_cb.isChecked(),
            "wind": self.wind_slider.value(),
            "dynamic": self.dynamic_page.config().to_json(),
            "seen_maps": self.dynamic_page.seen(),
            "timelines": map_timeline.timelines_to_json(self.dynamic_page.timelines()),
            "wildlife": self.wildlife_page.config(),
        })
        if not safe_store.save(self._settings_file, self._settings, label=self._LABEL):
            wire_log("[WEATHER] could not save settings (see the line above)")

    def _detach(self):
        if self._memory is not None:
            try:
                self._memory.close()
            except Exception:
                pass
        self._controller = self._memory = None
        self._held_end = None
        self._writable = False
        self._script_answer = None
        self._last_reading = None

    _WRITE_RETRY_S = 30.0

    def _ensure(self, writable: bool, polling: bool = False) -> Optional[weather.WeatherController]:
        """Status polling only ever holds a read-only handle; the first real
        action swaps it for one that can write.

        When Windows refuses the writable handle, the read-only one is kept
        (01-server 34b): the memory pages (Weather, Patches, Live patches, the
        link box) keep reading instead of all going dark.  A caller that asked
        for write access then gets None; the poll asks again every 30 s, an
        owner's button straight away."""
        if self._controller is not None and self._switched_server():
            self._detach()
        if self._controller is not None and (self._writable or not writable):
            return self._controller
        if (writable and polling and self._controller is not None and self._write_refused
                and time.monotonic() < self._write_retry_at):
            return None                       # still read-only; the poll reads through it
        self._detach()
        self._looked = True
        try:
            self._controller, self._memory = self._attach(writable=writable)
            self._held_end = server_process.server_end()
            self._writable = writable
            self._last_problem = ""
            self._server_missing = False
            if writable and self._write_refused:
                wire_log("[WEATHER] write access to the server process granted again")
                self._write_refused = ""
        except weather.WeatherError as exc:
            self._server_missing = isinstance(exc, weather.ServerNotRunning)
            if writable and not self._server_missing and self._read_only_fallback(exc):
                return None
            self._problem(str(exc))
        return self._controller

    def _read_only_fallback(self, exc: Exception) -> bool:
        """The writable open failed: try a read-only handle.  True when one is
        held (reading goes on, nothing is written)."""
        try:
            self._controller, self._memory = self._attach(writable=False)
        except weather.WeatherError:
            self._controller = self._memory = None
            return False
        self._held_end = server_process.server_end()
        self._writable = False
        self._last_problem = ""
        self._write_retry_at = time.monotonic() + self._WRITE_RETRY_S
        if str(exc) != self._write_refused:
            wire_log(f"[WEATHER] write access refused, reading only: {exc}")
        self._write_refused = str(exc)
        self.status_lbl.setText(
            f"🟡 Game server found (process {self._memory.pid}), reading only: {exc}")
        return True

    def _switched_server(self) -> bool:
        """True when the held server process must be let go - weather must never
        write into the old one: WolfRAT's connection now leads to a DIFFERENT
        process, or to a server on another PC, or the owner disconnected.  No
        match while the link still points at the same server (a map change,
        reconnecting) keeps it (server_process.held_is_current, pattern 9)."""
        try:
            current = self._server_pids()
        except Exception:                        # pragma: no cover - OS oddities
            return False
        held = getattr(self._memory, "pid", None)
        if held is None:
            return False
        if server_process.held_is_current(held, getattr(self, "_held_end", None), current):
            return False
        if current:
            wire_log(f"[WEATHER] connected server is now process {current[0]} "
                     f"(was {held}) - switching")
        else:
            wire_log(f"[WEATHER] let go of the server process {held}: "
                     f"{server_process.why_not()}")
        return True

    def _problem(self, text: str):
        self._detach()
        self._write_refused = ""
        self._set_available(False)
        self.status_lbl.setText("⚪ " + text)
        self.sky_lbl.setText("")
        self.wildlife_page.set_status("⚪ " + text)
        self.sky_page.no_server(text)
        for ticker in self._server_tickers:
            try:
                ticker.no_server(text)
            except Exception as exc:                  # pragma: no cover - belt and braces
                wire_log(f"[LIVE] {exc}")
        if text != self._last_problem:
            self._last_problem = text
            wire_log(f"[WEATHER] unavailable: {text}")

    def _poll(self):
        try:
            self._poll_once()
        finally:
            self.link_changed.emit()

    def _poll_once(self):
        # A held weather must keep being re-asserted even after the server
        # restarted under us, so it asks for the writable handle back.  Once
        # linked, the add-on check needs it too.
        controller = self._ensure(
            writable=bool(self._writable or self._schedule.active is not None
                          or self.dynamic_page.config().enabled or self._settings.get("linked")
                          or self.wildlife_page.enabled() or self.wildlife_page.ai_ignore()
                          or self.sky_page.wants_write() or bool(self.dynamic_page.timelines())
                          or any(t.wants_write() for t in self._server_tickers)),
            polling=True,
        )
        if controller is None and self._write_refused and not self._writable:
            controller = self._controller            # read-only fallback (34b): keep reading
        if controller is None:
            return
        try:
            # before the schedule re-asserts anything: a new map must drop the
            # old map's timed weather, not write it into the new one
            self._timeline_tick(controller)
            self._map_end_tick(controller)
        except weather.WeatherError as exc:
            self._problem(str(exc))
            return
        try:
            map_now, _players, settled_now = self._server_context()
            self._restart_tick(controller, map_now, settled_now)
        except weather.WeatherError as exc:
            self._problem(str(exc))
            return
        held = self._schedule.active
        try:
            # A manual weather waits out a map load, then goes back on.
            outcome = self._schedule.tick(controller) \
                if self._writable and not self._map_changing else None
            reading = controller.read()
        except weather.WeatherError as exc:
            self._problem(str(exc))
            return
        self._last_reading = reading
        if outcome == "ended" and held is not None and held.dry:
            self.log("Dry spell finished - the map's own weather is back.")
            self._announce("The map's own weather is back.")
        elif outcome == "ended":
            self.log("Timed weather finished - clearing.")
            self._announce("The weather is clearing.")
        self._set_available(True)
        folder = self._server_dir()
        if not self._settings.get("linked") and folder and weather.addon_installed(folder):
            self._settings["linked"] = True       # installed from this tab before linking existed
            self._save()
        if self._settings.get("linked") and self._writable:
            self._ensure_whisper_block(folder)
        if self._writable or not self._write_refused:
            self.status_lbl.setText(f"🟢 Game server found on this PC (process {self._memory.pid}).")
        else:
            self.status_lbl.setText(
                f"🟡 Game server found (process {self._memory.pid}), reading only: "
                f"{self._write_refused}")
        kind = "snow" if reading.snow else "rain"
        self.sky_lbl.setText(
            f"Sky right now:  {kind} {reading.precip_percent}%   ·   overcast "
            f"{reading.overcast_percent}%   ·   you can see {reading.fog_metres} m "
            f"(map allows {reading.map_fog_metres} m)   ·   wind {weather.wind_text(reading.cloud_speed)}"
            f"   ·   game clock {reading.clock}"
        )
        self.fog_slider.setMaximum(max(100, reading.map_fog_metres))
        active = self._schedule.active
        if active is not None or self._map_changed_since_unknown():
            self._weather_unknown = False
        if active is None and self._weather_unknown:
            self.active_lbl.setText("Unknown after a restart: WolfRAT may have set the weather on "
                                    "this map before it was restarted. 'Sky right now' above "
                                    "is what the server has.")
        elif active is None:
            self.active_lbl.setText("No weather set by WolfRAT.")
        else:
            left = self._schedule.seconds_left()
            tail = "until cleared" if left is None else f"{left // 60}:{left % 60:02d} left"
            self.active_lbl.setText(f"Holding: {active.describe()}  -  {tail}")
        self._dynamic_tick(controller, reading)
        self._wildlife_tick(controller)
        try:
            map_name, players, settled = self._server_context()
            self.sky_page.server_tick(self._memory, self._writable, map_name, players, settled)
        except Exception as exc:                      # never takes the weather down
            wire_log(f"[SKY] {exc}")
        for ticker in self._server_tickers:
            try:
                ticker.server_tick(self._memory, self._writable)
            except Exception as exc:                  # never takes the weather down
                wire_log(f"[LIVE] {exc}")
        try:
            self._remember_now(self._map_watch.name)
        except Exception as exc:                      # never takes the weather down
            wire_log(f"[WEATHER] could not note what is on the server: {exc}")

    def _map_changed_since_unknown(self) -> bool:
        """A map load since 'unknown after a restart' was said: the load put
        the map's own weather back, so it is known again."""
        loads = self._map_watch.loads
        if not self._weather_unknown:
            self._unknown_loads = loads
            return False
        return loads != getattr(self, "_unknown_loads", loads)

    # --------------------------------------------------------- timed steps
    def _timeline_tick(self, controller):
        """The map's timed weather steps, counted back from its end (Dynamic
        page).  A step goes in like a Manual-page button held until cleared, so
        it wins over the changing weather; a new map drops it."""
        map_name, _players, settled = self._server_context()
        try:
            minutes_left = self.sky_page.time_left()
        except Exception:
            minutes_left = None
        event = self._timed.tick(map_name=map_name, minutes_left=minutes_left,
                                 steps=self.dynamic_page.steps_for(map_name),
                                 settled=settled and self._writable and not self._map_is_ending(),
                                 load=self._map_watch.loads)
        if event.restarted:
            if self._timed_weather is not None and self._schedule.active is self._timed_weather:
                self._schedule.forget()           # the load put the map's own sky back
            self._timed_weather = None
        step = event.step
        if step is None:
            return
        at = f"{step.minutes_left} min left"
        if step.hands_back:
            self._timed_weather = None
            self._dynamic.end_front_now()
            self._schedule.clear(controller)
            self.log(f"Timed step ({at}): the map's own weather back.")
            self._announce("The weather is clearing.")
            return
        target = step.weather_target()
        self._schedule.start(controller, target, None)
        self._timed_weather = target
        self.log(f"Timed step ({at}): {step.describe_weather()} ({target.describe()}).")
        self._announce(f"Weather: {map_timeline.WEATHER_LABELS[step.weather].lower()} rolling in.")

    def _stop_timed_weather(self):
        """The admin's Clear / a mod's !clear: no more timed weather on this map."""
        self._timed.stop_for_this_map()
        self._timed_weather = None

    def _map_is_ending(self) -> bool:
        """The last minute of the map, or a round that ended early (objectives, kill
        limit, a mod's !next), when the Sky page's last-minute box is ticked."""
        if not self.sky_page.last_minute_cb.isChecked():
            return False
        if self._controller is not None and self._map_watch.round_over:
            return True
        try:
            minutes_left = self.sky_page.time_left()
        except Exception:
            return False
        return minutes_left is not None and minutes_left <= 0

    def _map_end_tick(self, controller):
        """Clear the weather for the end of the map, as the Clear button does, so
        the next map opens on its own weather.  A load only resets the weather's
        targets, not what is showing (Environment_SnapStateToTargets @0x57D1E0),
        so 100 m of fog left on at the end opens the next map in fog (Dale,
        2026-11-02).  A map's own scripted weather is not ours and is left alone."""
        if not self._map_is_ending():
            self._map_end_done = False
            return
        if self._map_end_done or not self._writable:
            return
        self._map_end_done = True
        ours = self._schedule.active is not None or self._dynamic.hands_on
        self._dynamic.end_front_now()
        self._stop_timed_weather()
        self._sky_before = None
        if ours:
            self._schedule.clear(controller)
            self.log("End of the map: weather back to the map's own.")
            self._announce("The weather is clearing.")

    def _page_shown(self, _index=None):
        if self.pages.currentWidget() is self.dynamic_page:
            self.dynamic_page.refresh_sky_choices()   # scenes made on the Sky page since

    def add_server_ticker(self, ticker) -> None:
        """A page that works on the same server handle (see ``_server_tickers``)."""
        self._server_tickers.append(ticker)

    def poll_now(self) -> None:
        self._poll()

    # ------------------------------------------------------------ wildlife
    def _wildlife_tick(self, controller):
        """Keep the sharks hunting.  Never raises: a wildlife problem must not
        take the weather down with it."""
        try:
            map_name, _players, settled = self._server_context()
            status = self._sharks.tick(
                controller._mem,
                enabled=self.wildlife_page.enabled(),
                attack_m=self.wildlife_page.attack_m(),
                writable=self._writable and settled,     # never write into a loading server
                map_name=map_name,
                linked=True,                             # a found server is enough for the sharks
                ai_ignore=self.wildlife_page.ai_ignore(),
            )
        except Exception as exc:                          # pragma: no cover - belt and braces
            self.wildlife_page.set_status(f"⚪ Wildlife check failed: {exc}")
            wire_log(f"[WILDLIFE] {exc}")
            return
        if status.note:
            self.log(status.note)
        if status.reapplied != getattr(self, "_sharks_logged", 0):
            self._sharks_logged = status.reapplied
            self.log(f"Sharks: {len(status.sharks)} set to hunt "
                     f"(hostile, {self.wildlife_page.attack_m()} m) on {map_name or 'this map'}.")
        self.wildlife_page.set_status(status.text)

    def _wildlife_changed(self):
        """The page's switches or its attack distance (sent once the slider is
        let go).  The log says what changed (14-weather 9: a slider move said
        'Hunting sharks switched off' at every metre)."""
        config = self.wildlife_page.config()
        before = self._wildlife_last
        self._wildlife_last = dict(config)
        self._save()
        self._sharks.reset()
        self._sharks_logged = 0
        lines = []
        if bool(before.get("enabled")) != config["enabled"]:
            lines.append("Hunting sharks switched " + ("on" if config["enabled"] else "off")
                         + f" (attack distance {config['attack_m']} m).")
        elif before.get("attack_m") != config["attack_m"]:
            lines.append(f"Shark attack distance now {config['attack_m']} m"
                         + ("." if config["enabled"] else " (hunting is off)."))
        if bool(before.get("ai_ignore")) != config["ai_ignore"]:
            lines.append("AI ignores sharks." if config["ai_ignore"]
                         else "AI may target sharks again.")
        for line in lines or ["Wildlife settings saved."]:
            self.log(line)
        self._poll()

    # ------------------------------------------------------------- dynamic
    def _server_context(self) -> tuple[Optional[str], int, bool]:
        """(map, players, settled).  Settled = connected, and neither the
        connection nor the map has changed for SETTLE_SECONDS - a map load drops
        the admin connection, so this keeps us from writing into a loading server."""
        if self._context is None:
            return self.current_map, 1, True
        try:
            info = self._context() or {}
        except Exception:
            info = {}
        connected = bool(info.get("connected"))
        admin_map = info.get("map")
        watch = self._read_map_watch()
        map_name = (watch.name or admin_map) if watch is not None else admin_map
        round_over = watch is not None and watch.round_over
        key = (connected, map_name, admin_map, self._map_watch.loads, round_over)
        now = time.monotonic()
        if key != self._settled_key:
            self._settled_key, self._settled_since = key, now
        # The admin list names a new map only once the load is over, so the settle
        # time starts from when it agrees; a name it never agrees on can't hold us up.
        lagging = bool(map_name and admin_map) and map_name.lower() != str(admin_map).lower()
        waited = now - self._settled_since
        self._map_changing = round_over or waited < (self.ADMIN_NAME_WAIT if lagging
                                                     else self.SETTLE_SECONDS)
        settled = connected and not self._map_changing
        return map_name, int(info.get("players") or 0), settled

    def loaded_map(self) -> Optional[str]:
        """The map file the server really has loaded (its own memory), or None when
        WolfRAT can't read the server (not on the server's PC).  Map Weapons uses it:
        the admin list only tags <CURRENT MISSION> when the running map is in the
        rotation (2026-11-16: DM-Nuke130 ran outside the rotation, Map Weapons
        had no current map for three minutes)."""
        watch = self._read_map_watch()
        return watch.name if watch is not None else None

    def _read_map_watch(self) -> Optional[map_timeline.MapWatch]:
        """The server's own idea of its map, None without a server to read.  A read
        that fails keeps the last answer, or one bad read would look like a map change."""
        if self._controller is None:
            return None
        before = self._map_watch.name
        try:
            name, round_over = self._controller.loaded_map()
        except weather.WeatherError:
            return self._map_watch
        self._map_watch.update(name, round_over)
        if self._map_watch.name != before:
            wire_log(f"[WEATHER] server has loaded {self._map_watch.name}")
        return self._map_watch

    def _dynamic_tick(self, controller, reading):
        config = self.dynamic_page.config()
        try:
            map_name, players, settled = self._server_context()
            if self._writable and settled:          # never write into a loading server
                controller.probe_addon()
            can_flash = controller.lightning_available()
            self._script_answer = True if can_flash else controller._addon
            for button in (self.flash_btn, self.far_flash_btn):
                button.setEnabled(can_flash)
            text, offer_install = self._lightning_state(
                can_flash, controller._addon is not None, players)
            self.flash_lbl.setText(text)
            self.install_btn.setVisible(offer_install)
            self.dynamic_page.set_lightning_text(text if config.lightning else "")
            info = controller.map_info()
            snow = weather_dynamic.is_snow_map(info.terrain, info.says_snow, config.snow_terrains)
            rule = self.dynamic_page.rule_for(map_name)       # exact map (14 #4)
            if self.dynamic_page.show_current_map(map_name, info, snow, rule):
                self._save()
            decision = self._dynamic.tick(
                config, map_name=map_name, players=players,
                in_game=settled and not self._map_is_ending(),
                manual_active=self._schedule.active is not None,
                sky_is_dry=reading.precip_percent < 2, sky_is_snow=reading.snow,
                map_is_snow=snow if info.terrain else None,
                known_maps=self.dynamic_page.known_maps(),
            )
            status = decision.status
            if self._dynamic.front is None and config.enabled and (
                    reading.precip_percent >= 2 or reading.overcast_percent >= 2):
                kind = "snow" if reading.snow else "rain"
                parts = ([f"{kind} {reading.precip_percent}%"] if reading.precip_percent >= 2 else []) \
                    + ([f"overcast {reading.overcast_percent}%"] if reading.overcast_percent >= 2 else [])
                status += "  -  the map's own sky right now: " + ", ".join(parts) + "."
            self.dynamic_page.set_status(status)
            if not self._writable:
                return
            if self._sky_before is not None and self._sky_before_map != map_name:
                self._sky_before = None                     # new map: its load reset the sky
            if decision.sky is not None:
                handing_back = decision.sky.describe() == "clear"
                if not handing_back and self._sky_before is None:
                    self._sky_before, self._sky_before_map = controller.snapshot(), map_name
                if handing_back and self._sky_before is not None:
                    controller.restore(self._sky_before, decision.sky.fade_seconds)
                else:
                    controller.apply(decision.sky)
                if handing_back:
                    self._sky_before = None
            if settled:                              # a fade waits out a map load
                controller.step_wind()
            if decision.quake_seconds:
                used = controller.quake(decision.quake_seconds)
                self.log(f"Dynamic weather: {used} s earthquake.")
                if config.announce and self._send_chat:
                    self._send_chat("Earthquake!")
            if decision.lightning:
                controller.flash(far=decision.lightning_far)
        except weather.WeatherError as exc:
            self._problem(str(exc))
            return
        if decision.announce:
            self.log(f"Dynamic weather: {decision.announce}")
            if self._send_chat:
                try:
                    self._send_chat(decision.announce)
                except Exception as exc:
                    wire_log(f"[WEATHER] announce failed: {exc}")

    def _dynamic_changed(self):
        self._save()
        enabled = self.dynamic_page.config().enabled
        if enabled != self._dynamic_was_on:
            self._dynamic_was_on = enabled
            self.log("Dynamic weather switched " + ("on." if enabled else "off."))
            if not enabled and self._dynamic.front is not None and self._schedule.active is None:
                controller = self._ensure(writable=True)
                if controller is not None:
                    try:
                        controller.apply(weather.CLEAR)
                    except weather.WeatherError as exc:
                        self._problem(str(exc))
            if not enabled:
                self._dynamic.reset()
        self._poll()

    def _announce(self, message: str):
        if self._send_chat and self.announce_cb.isChecked():
            try:
                self._send_chat(message)
            except Exception as exc:
                wire_log(f"[WEATHER] announce failed: {exc}")

    # ------------------------------------------------------------- actions
    def _start(self, sky: weather.Weather, label: str, minutes: Optional[int], who: str) -> bool:
        controller = self._ensure(writable=True)
        if controller is None:
            return False
        self._weather_unknown = False             # the owner / a mod has set it now
        try:
            if sky == weather.CLEAR:
                self._schedule.clear(controller)
            else:
                self._schedule.start(controller, sky, minutes)
        except weather.WeatherError as exc:
            self._problem(str(exc))
            return False
        if sky == weather.CLEAR:
            self.log(f"{who} cleared the weather.")
            self._announce("The weather is clearing.")
        elif sky.dry:
            span = f" for {minutes} min" if minutes else ""
            self.log(f"{who} cleared the sky{span} (no rain or cloud).")
            self._announce(f"Clear skies{span}.")
        else:
            span = f" for {minutes} min" if minutes else ""
            self.log(f"{who} set {label}{span} ({sky.describe()}).")
            self._announce(f"Weather: {label} rolling in{span}.")
        self._poll()
        return True

    def _start_preset(self, name: str):
        self._start(weather.PRESETS[name], name, self.minutes_spin.value() or None, "WolfRAT")

    def _start_custom(self):
        self._save()
        sky = weather.Weather(
            precip_percent=self.precip_slider.value(),
            snow=self.snow_cb.isChecked(),
            overcast_percent=self.overcast_slider.value(),
            fog_metres=self.fog_slider.value() if self.fog_cb.isChecked() else None,
            cloud_speed=self.wind_slider.value() if self.wind_cb.isChecked() else None,
            fade_seconds=self.fade_slider.value(),
        )
        self._start(sky, "custom weather", self.minutes_spin.value() or None, "WolfRAT")

    def _clear(self):
        self._dynamic.end_front_now()
        self._stop_timed_weather()
        self._start(weather.CLEAR, "clear", None, "WolfRAT")

    def refresh_maps(self, *_):
        self.dynamic_page.refresh_maps()
        self.sky_page.refresh_maps()

    def on_missions_updated(self, missions):
        """Same <CURRENT MISSION> parse the Sprees tab uses."""
        for line in missions or ():
            if '<CURRENT MISSION>' in line:
                current = line.split(' - ')[0].strip()
                if ':' in current[:5]:
                    current = current.split(':', 1)[1].strip()
                current = re.sub(r'<[^>]*>', '', current).strip()
                if current and current != self.current_map:
                    self.current_map = current
                    wire_log(f"[WEATHER] map is now {current}")
                return

    def server_exe(self) -> str:
        """Full path of the running server's exe, "" if WolfRAT has none."""
        try:
            return self._memory.exe_path() if self._memory is not None else ""
        except Exception:
            return ""

    def read_server(self, address: int, size: int) -> Optional[bytes]:
        """Read-only peek at the running server, None if WolfRAT has none."""
        try:
            return self._memory.read(address, size) if self._memory is not None else None
        except Exception:
            return None

    def _server_dir(self) -> str:
        path = self.server_exe()
        return os.path.dirname(path) if path else ""

    def _lightning_state(self, can_flash: bool, answered: bool = True,
                         players: Optional[int] = None) -> tuple[str, bool]:
        """(what to tell the admin, whether to offer the Install button).
        ``players``: how many are on the server, None when not known."""
        if can_flash:
            return "Lightning is ready on this map.", False
        folder = self._server_dir()
        if not folder:
            return "Lightning: could not find the server's folder.", False
        if not weather.addon_installed(folder):
            return ("Lightning needs a tiny add-on in your server folder. Press "
                    "'Install lightning add-on' - WolfRAT does it for you."), True
        if players is not None and players <= 0:
            # The game does not run its scripts with nobody on: the add-on
            # cannot answer, and that is not a fault.
            return ("Lightning add-on is installed. It works once a player is on the server: "
                    "the game pauses its scripts while the server is empty."), False
        if not self._writable:
            return ("Lightning add-on is installed. WolfRAT checks it the first time you use "
                    "the weather."), False
        if not answered:
            return "Lightning add-on is installed - checking that it is running...", False
        return ("Lightning add-on is installed, but this map loaded before it was - it switches "
                "on at the next map change. Nothing else to do."), False

    def lightning_problem(self) -> str:
        """Why a strike did not fire, in one short line (a mod's chat reply,
        the phone, the mod log).  Asked right after ``_flash`` said no."""
        if self._controller is None:
            return "No lightning: WolfRAT must run on the server PC."
        folder = self._server_dir()
        if not folder or not weather.addon_installed(folder):
            return "Lightning is not set up on this server."
        _map_name, players, _settled = self._server_context()
        if players <= 0:
            # An empty server does not run its scripts, so the add-on is silent.
            return "Lightning needs at least one player on the server."
        # Players on and no answer: WolfRAT has not asked yet (it asks on its
        # next two polls), or this map loaded before the add-on was installed.
        return "Lightning is not ready on this map yet: try again in a moment."

    def _install_addon(self):
        folder = self._server_dir()
        if not folder:
            self.log("Could not find the server's folder to install the lightning add-on.")
            return
        try:
            result = weather.install_addon(folder)
        except weather.WeatherError as exc:
            self.flash_lbl.setText(str(exc))
            self.log(str(exc))
            return
        self.log("Lightning add-on already installed." if result == "already"
                 else f"Lightning add-on installed in {folder}. It switches on at the next map change.")
        self._settings["linked"] = True
        self._save()
        self._poll()

    # ------------------------------------------------------ server link
    def writable_memory(self):
        """The writable handle to the server, if this tab holds one (the
        private replies borrow it - one owner, see whisper.py)."""
        return self._memory if (self._writable and self._controller is not None) else None

    def _ensure_whisper_block(self, folder: str) -> None:
        """Private replies need their few lines in server.wac; put them in once
        per session for a linked server (they switch on at the next map)."""
        if not folder or getattr(self, "_whisper_checked", None) == folder:
            return
        self._whisper_checked = folder
        try:
            result = whisper.install(folder)
        except Exception as exc:                       # server_wac.ServerWacError, OSError
            wire_log(f"[WHISPER] could not add the private-reply lines to server.wac: {exc}")
            return
        if result != "unchanged":
            wire_log(f"[WHISPER] private replies {result} in "
                     f"{os.path.join(folder, 'server.wac')} - live from the next map")

    def link_state(self) -> server_link.LinkState:
        """What the Server tab's 'Link WolfRAT to the server' box shows."""
        folder = self._server_dir()
        connected = True
        if self._context is not None:
            try:
                connected = bool((self._context() or {}).get("connected"))
            except Exception:
                connected = False
        attached = self._controller is not None
        return server_link.LinkState(
            looked=self._looked,
            found=attached or (self._looked and not self._server_missing),
            reachable=attached,
            problem="" if attached else self._last_problem,
            pid=getattr(self._memory, "pid", None),
            folder=folder,
            script_installed=bool(folder) and weather.addon_installed(folder),
            writable=self._writable,
            script_running=self._script_answer if self._writable else None,
            connected=connected,
            another_pc=server_process.on_another_pc(),
        )

    def server_problem(self) -> str:
        """Why there is no server handle, in the owner's words (the Patches
        page shows it instead of a flat 'no game server', Server 16)."""
        if self._controller is not None:
            return ""
        return self._last_problem or server_process.why_not()

    def link_to_server(self) -> tuple[bool, str]:
        """The one-click set-up: a handle that can talk to the server, the
        script in its folder, and the link remembered for next time."""
        try:
            controller = self._ensure(writable=True)
            if controller is None:
                return False, self._last_problem or "WolfRAT could not open the game server."
            folder = self._server_dir()
            if not folder:
                return False, ("WolfRAT found the server but could not work out which folder "
                               "it runs from.")
            try:
                result = weather.install_addon(folder)
            except weather.WeatherError as exc:
                self.log(str(exc))
                return False, str(exc)
            self._settings["linked"] = True
            self._save()
            self._ensure_whisper_block(folder)
            if result == "installed":
                self.log(f"Linked to the server - script added to server.wac in {folder}.")
                return True, (f"Linked. The server script is in {folder} and switches on at "
                              "the next map change.")
            self.log("Linked to the server - its script was already in place.")
            return True, "Linked. The server script was already in place."
        finally:
            self._poll()

    def _flash(self, who: str, far: bool = False) -> bool:
        controller = self._ensure(writable=True)
        if controller is None:
            return False
        try:
            fired = controller.flash(far=far)
        except weather.WeatherError as exc:
            self._problem(str(exc))
            return False
        if fired:
            self.log(f"{who} called down {'distant ' if far else ''}lightning.")
        return fired

    def _quake(self, seconds: int, who: str) -> bool:
        controller = self._ensure(writable=True)
        if controller is None:
            return False
        try:
            used = controller.quake(seconds)
        except weather.WeatherError as exc:
            self._problem(str(exc))
            return False
        self.log(f"{who} started a {used} s earthquake.")
        self._announce("Earthquake!")
        return True

    # ----------------------------------------------------------- mod chat
    def _dynamic_from_chat(self, sender: str, request) -> str:
        """!weather on [how often] / off / status - the same switch and 'How
        often' box as the Dynamic page, so the page, the saved settings and
        the hand-back of the sky all behave exactly as if the admin clicked."""
        page = self.dynamic_page
        if request.switch == "status":
            if not page.enabled_cb.isChecked():
                return "Weather is off. Mods can type !weather on"
            return f"Weather is on ({page.frequency_combo.currentText().lower()}). {self._dynamic_status_for_chat()}"[:MAX_CHAT_LEN]
        if request.switch == "off":
            if not page.enabled_cb.isChecked():
                return "Weather is already off."
            page.enabled_cb.setChecked(False)
            self.log(f"{sender} switched the changing weather off from chat.")
            return "Weather OFF - the sky goes back to the map's own."
        if request.custom_range is not None:
            page.clear_min.setValue(request.custom_range[0])
            page.clear_max.setValue(request.custom_range[1])
        if request.frequency:
            index = page.frequency_combo.findData(request.frequency)
            if index >= 0:
                page.frequency_combo.setCurrentIndex(index)
        was_on = page.enabled_cb.isChecked()
        page.enabled_cb.setChecked(True)
        how = page.frequency_combo.currentText().lower()
        config = page.config()
        clear_min, clear_max, _hold_min, _hold_max = config.spans()
        self.log(f"{sender} set the changing weather to {how} from chat.")
        lead = "Weather is now" if was_on else "Weather ON:"
        return f"{lead} {how} - a front every {clear_min}-{clear_max} min"

    def _dynamic_status_for_chat(self) -> str:
        text = self.dynamic_page.status_lbl.text().split("  -  ")[0].strip()
        return text

    def on_mod_command(self, sender: str, cmd: str, args: list[str]) -> Optional[str]:
        """Called by the Mods tab for an authorised mod.  Returns a chat reply
        for the mod, or None when the public announcement already says it."""
        return self.mod_command(sender, cmd, args)[0]

    def mod_command(self, sender: str, cmd: str, args: list[str]) -> tuple:
        """``on_mod_command`` as (reply, refused).  ``refused`` is True when
        nothing was changed and the reply says why: a usage line, a switch
        that is off, no server on this PC.  ``args``: the words typed after
        the command, one word each."""
        if cmd.lower() == "!sky":
            refused = self._sky_refused(args)
            return self.sky_page.on_chat(sender, args), refused     # its own switch, on the Sky page
        if not self.mods_cb.isChecked():
            return "Weather commands are switched off in WolfRAT.", True
        request = weather.parse_chat_command(cmd, args)
        if request.kind == "usage":
            return request.message, True
        if request.kind == "sky":
            # "!weather sky ...": the sky colours have their own command
            return sky.CHAT_USAGE, True
        if request.kind == "dynamic":
            already_off = request.switch == "off" and not self.dynamic_page.enabled_cb.isChecked()
            return self._dynamic_from_chat(sender, request), already_off
        if request.kind == "lightning":
            strike = sky.parse_lightning(request.name.split())
            if strike.message:
                return strike.message, True
            if strike.colour is None:
                if self._flash(sender, strike.far):
                    return None, False
                return self.lightning_problem(), True
            controller = self._ensure(writable=True)
            try:
                can_flash = controller is not None and controller.lightning_available()
            except weather.WeatherError:
                can_flash = False
            if not can_flash:
                return self.lightning_problem(), True
            problem = self.sky_page.coloured_strike(sender, strike.colour, strike.far)
            return problem, problem is not None
        if request.kind == "quake":
            ok = self._quake(request.seconds, sender)
        else:
            if request.name == "clear":
                self._dynamic.end_front_now()
                self._stop_timed_weather()
            minutes = request.minutes or self.minutes_spin.value() or MOD_FALLBACK_MINUTES
            ok = self._start(request.weather, request.name, minutes, sender)
        if not ok:
            return "No weather: WolfRAT must run on the server PC.", True
        return (None if self.announce_cb.isChecked() else "Weather changed."), False

    def _sky_refused(self, args: list) -> bool:
        """Will the Sky page answer this "!sky ..." with why it cannot do it?
        The same checks, in the same order, as its on_chat."""
        page = self.sky_page
        if not page.mods_cb.isChecked():
            return True
        request = sky.parse_chat(args, page.scenes())
        if request.kind == "usage":
            return True
        if request.kind in ("list", "off"):
            return False
        return page.chat_problem() is not None
