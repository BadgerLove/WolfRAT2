"""The "Sky" page of the Weather tab (Dale, 2026-10-09): scenes, a make-your-own
editor, map-by-map skies, a demo and the !sky chat command.  The work is in
``sky``; this page draws it and sends the commands.

Works on the Weather tab's server handle: the Weather tab calls
``server_tick`` every poll (5 s) with the map, the players and whether the
server has settled, and ``no_server`` when there is none.  The page's own
half-second timer sends one command at a time and runs the demo.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPushButton, QSizePolicy, QSpinBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from wolfrat import map_timeline
from wolfrat import safe_store
from wolfrat import sky
from wolfrat import weather_dynamic as dyn
from wolfrat.weather_wildlife_page import scroll_column

BANNER = (
    "<b>🎨 SKY COLOURS - TAC mod / client patch required.</b> Players see the colours only "
    "with the sky-colour patch in their game; everyone else sees the map's normal sky (it does "
    "them no harm). The server needs the sky-colour exe and WolfRAT's lines in server.wac "
    "(the button below)."
)

NO_SERVER = "The Sky page needs WolfRAT on the same PC as the game server, connected to it."

# The sky dome rows (TAC #121), in plain words
DOME_UNKNOWN = ("Sky dome (the sky itself, the glow round the sun, the clouds): only shows "
                "with the TAC DLL with sky colours (#121) on the server and players' PCs.")
DOME_MISSING = "Sky dome: not available on this server - it " + sky.DOME_NEEDS + "."
DOME_NOT_INSTALLED = ("Sky dome: this server's DLL has the sky colours (#121), but its lines "
                      "are not in server.wac yet. Press Update above; they start working at "
                      "the next map load.")
DOME_READY = ("Sky dome: available - this server's DLL has the sky colours (#121). Players "
              "see them with the same DLL on their PC.")
DOME_PHONE_MISSING = "Sky, sun glow and clouds: not available - " + sky.DOME_NEEDS + "."
DOME_PHONE_NOT_INSTALLED = ("Sky, sun glow and clouds: press Update on WolfRAT's Sky page "
                            "(the server has #121).")

HELP = (
    "<b>Scenes</b> change fog, horizon, sunlight, sky light, ground light, lightning and the "
    "light inside buildings together, with a fade. <b>Keep it for</b> 0 = until the map "
    "changes.<br><br>"
    "<b>Make your own:</b> tick what to change and pick its colour. Unticked = the map's own "
    "colour. <b>Try it</b> shows it on the server; <b>Save as a scene</b> keeps it with a "
    "name, and mods can then use that name in chat too.<br><br>"
    "<b>Indoors: ceiling / floor</b> light the inside of buildings (stock maps keep them a "
    "dim grey). <b>Lightning colour</b> only shows when the scene is dark. WolfRAT remembers "
    "the map's own lightning and indoor colours and puts them back.<br><br>"
    "<b>Sky dome</b> (sky away from the sun, sky on the sun side, the glow round the sun, "
    "clouds, clouds near the sun, cloud edges) is the sky itself. It "
    + sky.DOME_NEEDS + "; elsewhere those six stay the map's own and the rest of the "
    "scene still shows.<br><br>"
    "<b>Good to know</b><br>"
    "• A map change puts the map's own sky back. A map rule (right) then puts its scene on.<br>"
    "• Players who join later get the sky sent again (when someone joins, and every 30 s).<br>"
    "• Back to the map's own sky is instant (the game cannot fade that way)."
)

COMMANDS_HELP = (
    "!sky toxic &nbsp; - until the map changes<br>"
    "!sky toxic 10 &nbsp; - for 10 minutes<br>"
    "!sky off &nbsp; - the map's own sky<br>"
    "!sky demo &nbsp; - every sky, 8 s each<br>"
    "!sky list &nbsp; - the names in chat<br>"
    "!lightning red &nbsp; - a red flash (yellow, green, blue, purple, pink, orange, "
    "cyan, white, blood or #ff00ff), then the colour goes back. Add far for a distant one"
)


def _note(text=""):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setMinimumWidth(120)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setStyleSheet("font-size: 9pt; color: #a89830;")
    return label


def _swatch_style(rgb) -> str:
    r, g, b = rgb
    text = "#000000" if (r * 299 + g * 587 + b * 114) / 1000 > 140 else "#ffffff"
    return (f"background: rgb({r},{g},{b}); color: {text}; border: 1px solid #806020; "
            "border-radius: 3px; padding: 3px 8px;")


class SkyPage(QWidget):
    """``log(text)``: the Weather tab's log.  ``send_chat(text)``: public chat.
    ``flash()``: lightning from the weather add-on, False when it cannot.
    ``poll_now()``: ask the Weather tab to look at the server straight away.
    ``time_left()``: whole minutes left on the map, None when unknown."""

    PUMP_MS = 500

    def __init__(self, settings_file: Path, *, log: Callable[[str], None] = lambda _t: None,
                 send_chat: Optional[Callable[[str], object]] = None,
                 flash: Optional[Callable[[], bool]] = None,
                 poll_now: Optional[Callable[[], None]] = None,
                 map_list: Optional[Callable[[], list]] = None,
                 server_dir: Optional[Callable[[], str]] = None,
                 button_cls: type = QPushButton,
                 clock: Callable[[], float] = time.monotonic, parent=None):
        super().__init__(parent)
        self._file = Path(settings_file)
        self._log = log
        self._send_chat = send_chat
        self._flash = flash
        self._poll_now = poll_now
        self._map_list = map_list
        self._server_dir = server_dir or (lambda: "")
        self._button_cls = button_cls
        self._clock = clock
        self.time_left: Callable[[], Optional[int]] = lambda: None
        # the server's map right now, not as of the last 5 s poll (see _pump)
        self.live_context: Optional[Callable[[], tuple]] = None
        self.map_loads: Callable[[], int] = lambda: 0
        # the map's timed steps (map_timeline), kept on the Dynamic page
        self.timeline_steps: Callable[[Optional[str]], list] = lambda _map: []
        self._timed = map_timeline.Runner("sky")
        self.keeper = sky.SkyKeeper(clock=clock)
        self.sender = sky.Sender(clock=clock)

        settings = self._load()
        self._own: dict = {}
        for key, data in (settings.get("own") or {}).items():
            if isinstance(data, dict) and sky.scene_key(key):
                self._own[sky.scene_key(key)] = sky.Scene(
                    sky.scene_key(key), str(data.get("label") or key)[:24],
                    sky.Look.from_json(data), builtin=False)
        self._map_rules = {str(k): sky.scene_key(v) for k, v in (settings.get("maps") or {}).items()
                           if isinstance(v, str)}
        self._maps: list = []

        # what the server can do, refreshed by server_tick
        self._memory = None
        self._writable = False
        self._capable = False
        self._installed = False
        self._current = False              # the block in server.wac is this WolfRAT's
        self._old_block = False
        self._dome = False                 # the server's DLL has TAC #121 (sky dome)
        self._dome_block = False           # our block in server.wac has the sky dome lines
        self._dome_missing_ticks = 0       # polls in a row: dome lines in, no #121
        self._script = "unknown"           # unknown | asked | yes | no
        self._ping_sent_at: Optional[float] = None
        self._ping_map: Optional[str] = None
        self._context = (None, 0, False)  # map, players, settled
        self._strike = None                # a coloured lightning strike in progress
        # True while the Weather tab decides whether a sky from before a WolfRAT
        # restart is still on (14-weather 8): no automatic step until then
        self.waiting_for_restart = False

        self._build(settings)
        self.no_server(NO_SERVER)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._pump)
        self._timer.start(self.PUMP_MS)

    # ---------------------------------------------------------------- scenes
    def scenes(self) -> list:
        return list(sky.BUILTIN_SCENES) + sorted(self._own.values(), key=lambda s: s.label.lower())

    def scene(self, key: str) -> Optional[sky.Scene]:
        key = sky.scene_key(key)
        for scene in self.scenes():
            if scene.key == key:
                return scene
        return None

    # -------------------------------------------------------------------- UI
    def _build(self, settings: dict):
        root = QHBoxLayout(self)
        left_scroll, left = scroll_column()
        right_scroll, right = scroll_column()
        root.addWidget(left_scroll, 3)
        root.addWidget(right_scroll, 2)

        banner = QLabel(BANNER)
        banner.setWordWrap(True)
        banner.setTextFormat(Qt.TextFormat.RichText)
        banner.setMinimumWidth(200)
        banner.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        banner.setStyleSheet(
            "font-size: 10pt; color: #ffd700; background: #1a1430; border: 2px solid #8060c0; "
            "border-radius: 4px; padding: 8px;")
        left.addWidget(banner)

        self.server_lbl = QLabel()
        self.server_lbl.setWordWrap(True)
        self.server_lbl.setMinimumWidth(200)
        self.server_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.server_lbl.setStyleSheet("font-size: 10pt; color: #c8b040; padding: 4px;")
        left.addWidget(self.server_lbl)
        self.install_btn = self._button_cls("Install the sky lines in server.wac")
        self.install_btn.clicked.connect(self._install)
        self.install_btn.setVisible(False)
        left.addWidget(self.install_btn)

        self.now_lbl = QLabel("Now: the map's own sky.")
        self.now_lbl.setWordWrap(True)
        self.now_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.now_lbl.setStyleSheet("font-size: 10pt; color: #e0d060; padding: 2px 4px;")
        left.addWidget(self.now_lbl)

        # -- scenes
        scenes_group = QGroupBox("Scenes")
        scenes_box = QVBoxLayout()
        self.scene_grid = QGridLayout()
        scenes_box.addLayout(self.scene_grid)
        row = QHBoxLayout()
        row.addWidget(QLabel("Keep it for"))
        self.minutes_spin = QSpinBox()
        self.minutes_spin.setRange(0, sky.MAX_MINUTES)
        self.minutes_spin.setSuffix(" min")
        self.minutes_spin.setSpecialValueText("until the map changes")
        self.minutes_spin.setValue(int(settings.get("minutes", 0) or 0))
        self.minutes_spin.valueChanged.connect(self._save)     # 14-weather 11
        row.addWidget(self.minutes_spin, 1)
        scenes_box.addLayout(row)
        row = QHBoxLayout()
        self.off_btn = self._button_cls("☀️ Map's own sky")
        self.off_btn.clicked.connect(self._off_clicked)
        row.addWidget(self.off_btn)
        self.demo_btn = self._button_cls("▶ Run the demo")
        self.demo_btn.clicked.connect(self._demo_clicked)
        row.addWidget(self.demo_btn)
        scenes_box.addLayout(row)
        scenes_group.setLayout(scenes_box)
        left.addWidget(scenes_group)

        # -- make your own
        own_group = QGroupBox("Make your own")
        own = QGridLayout()
        start_row = QHBoxLayout()
        start_row.addWidget(QLabel("Start from"))
        self.start_combo = QComboBox()
        start_row.addWidget(self.start_combo, 1)
        load_btn = self._button_cls("Load")
        load_btn.clicked.connect(self._load_into_editor)
        start_row.addWidget(load_btn)
        own.addLayout(start_row, 0, 0, 1, 4)
        self._use: dict = {}
        self._swatch: dict = {}
        self._hex: dict = {}
        self._colour: dict = {}
        editor = sky.Look.from_json(settings.get("editor"))
        self.dome_lbl = _note(DOME_UNKNOWN)
        index = 0
        for element in sky.ELEMENTS:
            index += 1
            if element.dome and element.key == sky.DOME_KEYS[0]:
                own.addWidget(self.dome_lbl, index, 0, 1, 4)     # above the six rows
                index += 1
            use = QCheckBox(element.label)
            use.setToolTip(element.help)
            swatch = QPushButton("pick")
            swatch.setToolTip(element.help)
            swatch.clicked.connect(lambda _=False, k=element.key: self._pick(k))
            hex_edit = QLineEdit()
            hex_edit.setMaximumWidth(80)
            hex_edit.setPlaceholderText("#rrggbb")
            hex_edit.editingFinished.connect(lambda k=element.key: self._hex_typed(k))
            own.addWidget(use, index, 0)
            own.addWidget(swatch, index, 1)
            own.addWidget(hex_edit, index, 2)
            self._use[element.key], self._swatch[element.key], self._hex[element.key] = use, swatch, hex_edit
            rgb = editor.colours.get(element.key)
            self._colour[element.key] = rgb or (128, 128, 128)
            use.setChecked(rgb is not None)
            use.toggled.connect(self._editor_changed)
            self._show_colour(element.key)
        n = index + 1
        fade_row = QHBoxLayout()
        fade_row.addWidget(QLabel("Fade"))
        self.fade_spin = QSpinBox()
        self.fade_spin.setRange(0, 60)
        self.fade_spin.setSuffix(" s")
        self.fade_spin.setValue(editor.fade)
        self.fade_spin.valueChanged.connect(self._editor_changed)
        fade_row.addWidget(self.fade_spin)
        fade_row.addStretch()
        self.try_btn = self._button_cls("👁 Try it on the server")
        self.try_btn.clicked.connect(self._try_clicked)
        fade_row.addWidget(self.try_btn)
        own.addLayout(fade_row, n, 0, 1, 4)
        save_row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Name, e.g. Swamp Gas")
        self.name_edit.setMaxLength(24)
        save_row.addWidget(self.name_edit, 1)
        save_btn = self._button_cls("💾 Save as a scene")
        save_btn.clicked.connect(self._save_scene)
        save_row.addWidget(save_btn)
        self.delete_btn = self._button_cls("🗑 Delete")
        self.delete_btn.setToolTip("Delete the scene named on the left (your own scenes only).")
        self.delete_btn.clicked.connect(self._delete_scene)
        save_row.addWidget(self.delete_btn)
        own.addLayout(save_row, n + 1, 0, 1, 4)
        self.editor_lbl = _note()
        own.addWidget(self.editor_lbl, n + 2, 0, 1, 4)
        own.setColumnStretch(1, 1)
        own_group.setLayout(own)
        left.addWidget(own_group)

        # -- options
        options_group = QGroupBox("Chat and timing")
        options = QVBoxLayout()
        self.mods_cb = QCheckBox("Let mods use !sky from chat (their rank needs 'Sky' ticked)")
        self.mods_cb.setChecked(bool(settings.get("mods", False)))
        self.announce_cb = QCheckBox("Tell players in chat when the sky changes")
        self.announce_cb.setChecked(bool(settings.get("announce", True)))
        self.last_minute_cb = QCheckBox("Give the map its own sky and weather back for the last "
                                        "minute (maps with a timer)")
        self.last_minute_cb.setChecked(bool(settings.get("last_minute", False)))
        for box in (self.mods_cb, self.announce_cb, self.last_minute_cb):
            box.toggled.connect(self._save)
            options.addWidget(box)
        options_group.setLayout(options)
        left.addWidget(options_group)
        left.addStretch()

        # -- right: maps
        maps_group = QGroupBox("Map by map: this map always gets this sky")
        maps = QVBoxLayout()
        self.map_search = QLineEdit()
        self.map_search.setPlaceholderText("Find a map, or type a name")
        self.map_search.setClearButtonEnabled(True)
        self.map_search.textChanged.connect(self._fill_maps)
        maps.addWidget(self.map_search)
        self.map_table = QTableWidget(0, 2)
        self.map_table.setHorizontalHeaderLabels(["Map", "Sky"])
        self.map_table.verticalHeader().setVisible(False)
        self.map_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.map_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.map_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.map_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.map_table.setMinimumHeight(200)
        maps.addWidget(self.map_table, 1)
        rule_row = QHBoxLayout()
        self.rule_combo = QComboBox()
        rule_row.addWidget(self.rule_combo, 1)
        set_btn = self._button_cls("Give it this sky")
        set_btn.clicked.connect(self._set_rule)
        rule_row.addWidget(set_btn)
        clear_btn = self._button_cls("Normal sky")
        clear_btn.clicked.connect(lambda: self._set_rule(clear=True))
        rule_row.addWidget(clear_btn)
        maps.addLayout(rule_row)
        self.map_hint = _note()
        maps.addWidget(self.map_hint)
        maps_group.setLayout(maps)
        right.addWidget(maps_group, 1)

        cmds_group = QGroupBox("In-game commands")
        cmds_box = QVBoxLayout()
        cmds = QLabel(COMMANDS_HELP)
        cmds.setTextFormat(Qt.TextFormat.RichText)
        cmds.setWordWrap(True)
        cmds.setStyleSheet("font-size: 9pt; color: #c8b040;")
        cmds.setMinimumWidth(200)
        cmds.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        cmds_box.addWidget(cmds)
        cmds_group.setLayout(cmds_box)
        right.addWidget(cmds_group)

        help_group = QGroupBox("How it works")
        help_box = QVBoxLayout()
        help_lbl = QLabel(HELP)
        help_lbl.setWordWrap(True)
        help_lbl.setTextFormat(Qt.TextFormat.RichText)
        help_lbl.setStyleSheet("font-size: 9pt; color: #c8b040;")
        help_lbl.setMinimumWidth(240)
        help_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        help_box.addWidget(help_lbl)
        help_group.setLayout(help_box)
        right.addWidget(help_group)
        right.addStretch()

        self._fill_scene_lists()
        self._fill_maps()

    def _fill_scene_lists(self):
        while self.scene_grid.count():
            item = self.scene_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.scene_buttons = {}
        for index, scene in enumerate(self.scenes()):
            button = self._button_cls(scene.label if scene.builtin else f"★ {scene.label}")
            button.setToolTip(f"!sky {scene.key}")
            button.clicked.connect(lambda _=False, k=scene.key: self._scene_clicked(k))
            self.scene_grid.addWidget(button, index // 3, index % 3)
            self.scene_buttons[scene.key] = button
        for combo in (self.start_combo, self.rule_combo):
            keep = combo.currentData()
            combo.clear()
            for scene in self.scenes():
                combo.addItem(scene.label + ("" if scene.builtin else "  (yours)"), scene.key)
            if keep is not None and combo.findData(keep) >= 0:
                combo.setCurrentIndex(combo.findData(keep))

    # ---------------------------------------------------------- the editor
    def _show_colour(self, key):
        rgb = self._colour[key]
        on = self._use[key].isChecked()
        self._swatch[key].setStyleSheet(_swatch_style(rgb) if on else "")
        self._swatch[key].setText(sky.to_hex(rgb) if on else "map's own")
        self._hex[key].setText(sky.to_hex(rgb))

    def set_colour(self, key: str, rgb) -> None:
        self._colour[key] = tuple(int(c) for c in rgb)
        self._use[key].setChecked(True)
        self._show_colour(key)
        self._editor_changed()

    def _pick(self, key):
        r, g, b = self._colour[key]
        label = next(e.label for e in sky.ELEMENTS if e.key == key)
        chosen = QColorDialog.getColor(QColor(r, g, b), self, f"{label} colour")
        if chosen.isValid():
            self.set_colour(key, (chosen.red(), chosen.green(), chosen.blue()))

    def _hex_typed(self, key):
        rgb = sky.parse_colour(self._hex[key].text())
        if rgb is None:
            self._show_colour(key)
            self.editor_lbl.setText("Colours are typed as #rrggbb, e.g. #ff2200.")
            return
        self.set_colour(key, rgb)

    def editor_look(self) -> sky.Look:
        return sky.Look({k: self._colour[k] for k in sky.ELEMENT_KEYS if self._use[k].isChecked()},
                        self.fade_spin.value())

    def _editor_changed(self, *_):
        for key in sky.ELEMENT_KEYS:
            self._show_colour(key)
        self._save()

    def _load_into_editor(self):
        scene = self.scene(self.start_combo.currentData() or "")
        if scene is None:
            return
        for key in sky.ELEMENT_KEYS:
            rgb = scene.look.colours.get(key)
            self._use[key].blockSignals(True)
            self._use[key].setChecked(rgb is not None)
            self._use[key].blockSignals(False)
            if rgb is not None:
                self._colour[key] = rgb
        self.fade_spin.setValue(scene.look.fade)
        self.name_edit.setText("" if scene.builtin else scene.label)
        self._editor_changed()
        self.editor_lbl.setText(f"Loaded {scene.label}. Change it, try it, and save it under "
                                "a new name.")

    def _save_scene(self):
        name = self.name_edit.text().strip()
        key = sky.scene_key(name)
        if not key:
            self.editor_lbl.setText("Give your scene a name first.")
            return
        if key in sky.RESERVED_WORDS or any(s.key == key for s in sky.BUILTIN_SCENES):
            self.editor_lbl.setText(f"'{name}' is taken by a built-in scene or a command word - "
                                    "pick another name.")
            return
        look = self.editor_look()
        if look.is_empty():
            self.editor_lbl.setText("Tick at least one colour first.")
            return
        replaced = key in self._own
        self._own[key] = sky.Scene(key, name, look, builtin=False)
        self._fill_scene_lists()
        self._fill_maps()
        self._save()
        self.editor_lbl.setText(f"{'Updated' if replaced else 'Saved'} {name}. Mods can type "
                                f"!sky {key}")
        self._log(f"Sky: scene {name} {'updated' if replaced else 'saved'}.")

    def _delete_scene(self):
        key = sky.scene_key(self.name_edit.text())
        if key not in self._own:
            self.editor_lbl.setText("Type the name of one of your own scenes to delete it "
                                    "(built-in scenes stay).")
            return
        label = self._own.pop(key).label
        self._map_rules = {m: s for m, s in self._map_rules.items() if s != key}
        self._fill_scene_lists()
        self._fill_maps()
        self._save()
        self.editor_lbl.setText(f"Deleted {label}.")

    # -------------------------------------------------------------- clicks
    def _ready_text(self) -> Optional[str]:
        """Why nothing can be sent right now, or None."""
        if self._memory is None:
            return NO_SERVER
        if not self._capable:
            return "This server's exe cannot send sky colours (it needs the sky-colour patch)."
        if not self._installed:
            return "Install the sky lines in server.wac first (button above)."
        if self._script == "no":
            # the same refusal as !sky (chat_problem): nothing would show (14-weather 7)
            return ("The sky lines are in server.wac but the server has not loaded them yet: "
                    "they start working at the next map load.")
        return None

    def can_show(self) -> bool:
        """True when a look sent now really reaches the players: a server this
        WolfRAT can write to, an exe that can do sky colours, the lines in
        server.wac, and the script has answered WolfRAT's ping on this map.
        The keeper's automatic steps (map skies, timed steps, the last-minute
        hand-back) and their chat lines wait for this: a retail or other-mod
        server, or one without the lines, never hears "Sky: Blood Moon." for a
        sky nobody sees (review-1215 14-weather 7)."""
        return (self._memory is not None and self._writable and self._ready_text() is None
                and self._script == "yes")

    def _do(self, step: sky.Step, who: str = "WolfRAT"):
        if step.command is not None:
            self.sender.push(step.command)
        if step.log:
            self._log(step.log)
        if step.announce and self.announce_cb.isChecked() and self._send_chat:
            try:
                self._send_chat(step.announce)
            except Exception:
                pass
        if step.flash and self._flash:
            try:
                self._flash(False)
            except Exception:
                pass
        self._show_now()
        if self._poll_now:
            self._poll_now()

    def _scene_clicked(self, key):
        scene = self.scene(key)
        problem = self._ready_text()
        if problem:
            self.now_lbl.setText("⚠️ " + problem)
            return
        if scene is not None:
            self._do(self.keeper.show(scene, "page", self.minutes_spin.value() or None, "WolfRAT"))
            self._save()

    def _off_clicked(self):
        self._do(self.keeper.off("WolfRAT"))

    def _demo_clicked(self):
        if self.keeper.demo_running():
            self._do(self.keeper.stop_demo())
            return
        problem = self._ready_text()
        if problem:
            self.now_lbl.setText("⚠️ " + problem)
            return
        self._do(self.keeper.start_demo(self.scenes(), "WolfRAT"))

    def _try_clicked(self):
        problem = self._ready_text()
        if problem:
            self.editor_lbl.setText("⚠️ " + problem)
            return
        look = self.editor_look()
        if look.is_empty():
            self.editor_lbl.setText("Tick at least one colour first.")
            return
        name = self.name_edit.text().strip() or "Custom sky"
        self._do(self.keeper.preview(look, name))
        self.editor_lbl.setText("On the server until the map changes (or ☀️ Map's own sky).")

    def _install(self):
        folder = self._server_dir()
        if not folder:
            self.server_lbl.setText("⚠️ WolfRAT does not know where the server's folder is yet.")
            return
        try:
            result = sky.install_block(folder, dome=self._dome)
        except sky.SkyError as exc:
            self.server_lbl.setText("⚠️ " + str(exc))
            return
        self._installed = True
        self._current = True
        self._dome_block = self._dome
        self._script = "unknown"
        dome = (" with the sky dome lines (#121)" if self._dome
                else " without the sky dome lines (this server has no #121)")
        self._log(f"Sky: server.wac {result}{dome} ({os.path.join(folder, sky.FILENAME)}). "
                  "It starts working at the next map load.")
        self._show_server()

    # ------------------------------------------------------------- map rules
    def refresh_maps(self):
        if self._map_list is None:
            return
        try:
            self._maps = [(str(f), str(n or "")) for f, n in self._map_list() if f]
        except Exception:
            self._maps = []
        self._fill_maps()

    def map_scene(self, map_name: Optional[str]) -> Optional[sky.Scene]:
        """This map's sky: the rule saved under its exact name, or under a
        typed name that fits only this map (weather_dynamic.rule_key).  A sky
        set for MegaCity never shows on MegaCity2 (review-1215 14-weather 4)."""
        if not map_name or not self._map_rules:
            return None
        key = dyn.rule_key(map_name, list(self._map_rules), [f for f, _ in self._maps])
        return self.scene(self._map_rules[key]) if key is not None else None

    def _fill_maps(self, *_):
        needle = self.map_search.text().strip()
        key = dyn.map_key(needle)
        real = {dyn.exact_name(f) for f, _ in self._maps}
        rows = [(typed, f"{typed}   (typed name)") for typed in sorted(self._map_rules)
                if dyn.exact_name(typed) not in real]
        rows += [(f, f if not t or t == f else f"{f}   -   {t}") for f, t in self._maps]
        shown = []
        for name, label in rows:
            if key and key not in dyn.map_key(label) and not dyn.loose_match(needle, name):
                continue
            scene = self.map_scene(name)
            shown.append((name, label, scene.label if scene else ""))
        shown.sort(key=lambda r: (r[2] == "", r[1].lower()))
        self.map_table.setRowCount(len(shown))
        for row, (name, label, sky_label) in enumerate(shown):
            item = QTableWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.map_table.setItem(row, 0, item)
            self.map_table.setItem(row, 1, QTableWidgetItem(sky_label or "normal"))
        if needle and not shown:
            self.map_hint.setText(f"No map matches. Press a button to keep a rule for \"{needle}\".")
        elif not self._maps:
            self.map_hint.setText("The map list fills in once WolfRAT has it from the server. "
                                  "Until then, type a map name and press a button.")
        else:
            self.map_hint.setText(f"{len(self._map_rules)} map(s) with their own sky. A mod's "
                                  "!sky beats the map's sky; !sky off keeps it off for that map.")

    def _set_rule(self, clear: bool = False):
        names = [self.map_table.item(i.row(), 0).data(Qt.ItemDataRole.UserRole)
                 for i in self.map_table.selectionModel().selectedRows()]
        typed = self.map_search.text().strip()
        if not names and typed and self.map_table.rowCount() == 0:
            names = [typed]
        if not names:
            self.map_hint.setText("Select one or more maps first (or type a name that is not in "
                                  "the list).")
            return
        key = self.rule_combo.currentData()
        still = []
        for name in names:
            # only this map's own rule (exact name): a look-alike keeps its sky
            for existing in dyn.same_map_keys(name, self._map_rules):
                del self._map_rules[existing]
            if not clear and key:
                self._map_rules[name] = key
            elif self.map_scene(name) is not None:
                still.append(name)
        self._fill_maps()
        if still:
            typed = dyn.rule_key(still[0], list(self._map_rules), [f for f, _ in self._maps])
            self.map_hint.setText(f"{still[0]} still follows the typed name \"{typed}\". "
                                  "Select that row and press Normal sky to stop it.")
        self._save()

    # ----------------------------------------------------------------- chat
    def on_chat(self, sender: str, args: list) -> Optional[str]:
        """``!sky ...`` from an authorised mod.  Returns a reply for the mod, or
        None when the public announcement says it already."""
        if not self.mods_cb.isChecked():
            return "Sky commands are switched off in WolfRAT."
        request = sky.parse_chat(args, self.scenes())
        if request.kind == "usage":
            return request.message
        if request.kind == "list":
            for line in sky.chat_lines("Skies:", [s.key for s in self.scenes()]):
                if self._send_chat:
                    self._send_chat(line)
            return None
        if request.kind == "off":
            self._do(self.keeper.off(sender))
            return None if self.announce_cb.isChecked() else "Sky back to normal."
        problem = self.chat_problem()
        if problem:
            return problem
        if request.kind == "demo":
            self._do(self.keeper.start_demo(self.scenes(), sender))
            return None if self.announce_cb.isChecked() else "Sky demo started."
        self._do(self.keeper.show(request.scene, "mod", request.minutes, sender))
        return None if self.announce_cb.isChecked() else f"Sky: {request.scene.label}."

    def chat_problem(self) -> Optional[str]:
        """Why a sky command cannot work, short enough for chat (59), or None."""
        if self._memory is None:
            return "Sky: WolfRAT is not running on the server PC."
        if not self._capable:
            return "Sky: this server exe has no sky-colour patch."
        if not self._installed:
            return "Sky: press Install on WolfRAT's Sky page first."
        if self._script == "no":
            return "Sky: ready after the next map change."
        return None

    # ------------------------------------------- the phone page (Web Admin)
    def phone_scenes(self) -> list:
        """Every scene on this page, in its order, with the colours players see."""
        return [{"id": scene.key, "label": scene.label, "own": not scene.builtin,
                 "colours": scene.look.to_json()["colours"]} for scene in self.scenes()]

    def phone_state(self) -> Optional[dict]:
        """The sky showing now, for the phone; None when this server cannot do
        sky colours at all (no server on this PC, or an exe without the patch)."""
        if self._memory is None or not self._capable:
            return None
        active = self.keeper.active
        key = active.scene.key if active is not None else None
        if key is not None and all(scene.key != key for scene in self.scenes()):
            key = None                      # a "Try it" look: not one of the scenes
        problem = self.chat_problem()
        return {"summary": self.keeper.describe(), "scene": key,
                "problem": problem[:80] if problem else None,
                "dome_problem": self.dome_problem(phone=True)}

    # ------------------------------------------------ the sky dome (TAC #121)
    def dome_ready(self) -> bool:
        """True when the six sky dome colours of a look really go out: the
        server's DLL has #121 and our server.wac block has their lines."""
        return self._memory is not None and self._dome and self._dome_block

    def dome_problem(self, phone: bool = False) -> Optional[str]:
        """Why the six sky dome colours cannot show, in plain words; None when
        they can (or when there is no server to ask)."""
        if self._memory is None:
            return None
        if not self._dome:
            return DOME_PHONE_MISSING if phone else DOME_MISSING
        if not self._dome_block:
            return DOME_PHONE_NOT_INSTALLED if phone else DOME_NOT_INSTALLED
        return None

    def _show_dome(self):
        """The six rows of the editor: greyed out, with the reason above them,
        while this server cannot show them (never silently).  With no server
        they stay editable: a scene can still be made and saved."""
        problem = self.dome_problem()
        if self._memory is None:
            text, usable = DOME_UNKNOWN, True
        elif problem:
            text, usable = "⚠️ " + problem, False
        else:
            text, usable = "🟢 " + DOME_READY, True
        self.dome_lbl.setText(text)
        for key in sky.DOME_KEYS:
            for widget in (self._use[key], self._swatch[key], self._hex[key]):
                widget.setEnabled(usable)
                widget.setToolTip(next(e.help for e in sky.ELEMENTS if e.key == key)
                                  if usable else problem)

    def phone_show(self, key: str, minutes: Optional[int], who: str) -> tuple:
        """A scene picked on the phone: what the scene button does, with the
        phone's own minutes (None = until the map changes) and ``who`` in the
        log.  The admin pressed it, so the mods' !sky box does not matter.
        Returns (done, text for the phone)."""
        problem = self.chat_problem()
        if problem:
            return False, problem
        scene = self.scene(key)
        if scene is None:
            return False, "Sky: no scene with that name."
        minutes = int(minutes) if minutes else None
        self._do(self.keeper.show(scene, "page", minutes, who))
        span = f"for {minutes} min" if minutes else "until the map changes"
        return True, f"Sky: {scene.label} {span}."

    def phone_off(self, who: str) -> tuple:
        """The map's own sky from the phone: what the "Map's own sky" button does."""
        problem = self.chat_problem()
        if problem:
            return False, problem
        self._do(self.keeper.off(who))
        return True, "Sky: back to the map's own."

    def coloured_strike(self, sender: str, rgb, far: bool = False) -> Optional[str]:
        """``!lightning red``: colour, strike, colour back (Dale's spec 2026-10-05:
        "check lightning's white, request is red, slap red down, return to white")."""
        problem = self.chat_problem()
        if problem:
            return problem
        if self._strike is not None:
            return "Lightning: wait for the last strike to finish."
        memory = self._memory
        try:
            home = self.keeper.home_lightning(memory)
        except Exception:
            return "Sky: could not read the server."
        active = self.keeper.active
        showing = active.scene.look.colours.get("lightning") if active else None
        back = tuple(showing) if showing is not None else home
        command = sky.lightning_command(rgb, label="strike")
        self.sender.push(command, replace_looks=False)
        # the keeper names the map from its first tick; before that, the server's
        map_now = self.keeper.map_name if self.keeper.map_name is not None else self._context[0]
        self._strike = {"stage": "colour", "command": command, "back": back, "far": far,
                        "map": map_now, "at": None, "asked": self._clock()}
        self._log(f"{sender} called down {sky.to_hex(rgb)} lightning"
                  f"{' (distant)' if far else ''}.")
        if self._poll_now:
            self._poll_now()
        return None

    STRIKE_WAIT = 15.0          # seconds a coloured strike may wait for the script

    def _expire_strike(self, memory=None) -> None:
        """A coloured strike still waiting for its colour to go out is dropped
        when the script check fails or after STRIKE_WAIT seconds, so the next
        !lightning red is not told 'wait for the last strike' until the map
        changes (review-1215 14-weather 12)."""
        strike = self._strike
        if strike is None or strike["stage"] != "colour":
            return
        asked = strike.get("asked")
        waited = self._clock() - (asked if asked is not None else self._clock())
        failed = self._script == "no" or self._memory is None
        if not failed and waited < self.STRIKE_WAIT:
            return
        if self.sender.last_sent is strike["command"] and memory is not None:
            if not self.sender.take_back(memory, sky.CMD_LIGHTNING):
                return                  # the script took it this moment: let it finish
        self.sender.discard(strike["command"])
        self._strike = None
        why = "the server's script did not answer" if failed or self._script != "yes" \
            else f"it waited {int(self.STRIKE_WAIT)} s"
        self._log(f"Sky: coloured lightning strike dropped ({why}).")

    def _strike_tick(self, memory):
        strike = self._strike
        if strike is None:
            return
        if strike["map"] != self.keeper.map_name:
            # the map load put the lightning back by itself; a colour not sent
            # yet must not reach the new map either
            self.sender.discard(strike["command"])
            self._strike = None
            return
        now = self._clock()
        if strike["stage"] == "colour":
            if self.sender.last_sent is strike["command"] and self.sender.answered(memory):
                fired = False
                if self._flash:
                    try:
                        fired = bool(self._flash(strike["far"]))
                    except Exception:
                        fired = False
                strike["stage"], strike["at"] = "back", now + (sky.STRIKE_HOLD if fired else 0)
        elif strike["stage"] == "back" and now >= strike["at"]:
            self.sender.push(sky.lightning_command(strike["back"], label="strike back"),
                             replace_looks=False)
            self._strike = None

    # ------------------------------- after a WolfRAT restart (14-weather 8)
    def restart_state(self) -> dict:
        """What the Weather tab saves beside the settings: the sky WolfRAT
        shows (a page / mod / map-rule scene, with its time left) and the map's
        own lightning colour as read before WolfRAT first changed it.  Timed
        steps and the demo are left out: the timed step comes due again by
        itself after a restart, and a demo is over in minutes."""
        state: dict = {}
        active = self.keeper.active
        if active is not None and active.source in ("page", "mod", "map") \
                and self.keeper.map_name:
            left = None if active.until is None else max(0.0, active.until - self._clock())
            state["sky"] = {"scene": active.scene.key, "label": active.scene.label,
                            "look": active.scene.look.to_json(), "source": active.source,
                            "until": None if left is None else time.time() + left,
                            "who": active.who}
        home = self.keeper.homes.get("lightning")
        if home is not None and self.keeper.map_name:
            state["lightning_home"] = list(home)
        if self.keeper.map_own and self.keeper.map_name:
            state["map_own"] = {k: list(v) for k, v in self.keeper.map_own.items()}
        return state

    def take_up(self, saved: dict, same: Optional[bool], map_name: Optional[str]) -> str:
        """After a restart: ``same`` True = this very map load (show what was
        on), None = this map, but WolfRAT cannot tell whether it is the same
        load (say 'unknown'), False = another load (nothing to do: the load put
        the map's own sky back).  Returns a line for the log, or "".

        The lightning colour WolfRAT read before it first changed it is kept
        in both the True and None cases, so the colour WolfRAT itself put on is
        never taken for the map's own (Off would leave it coloured)."""
        if same is False or not isinstance(saved, dict):
            return ""
        if self.keeper.map_name not in (None, map_name):
            return ""
        self.keeper.map_name = map_name
        home = saved.get("lightning_home")
        if isinstance(home, list) and len(home) == 3 and "lightning" not in self.keeper.homes:
            try:
                self.keeper.homes["lightning"] = tuple(sky.clamp(int(c), 0, 255) for c in home)
            except (TypeError, ValueError):
                pass
        own = saved.get("map_own")
        if isinstance(own, dict) and not self.keeper.map_own:
            # the map's own script colours as noted before the restart: if our
            # look is still on, they can't be read again until it comes off
            kept = {}
            for key, rgb in own.items():
                try:
                    if key in sky.MAP_OWN_BLOCKS and isinstance(rgb, list) and len(rgb) == 3:
                        kept[key] = tuple(sky.clamp(int(c), 0, 255) for c in rgb)
                except (TypeError, ValueError):
                    pass
            self.keeper.map_own = kept
        shown = saved.get("sky")
        if not isinstance(shown, dict) or self.keeper.active is not None:
            return ""
        if same is None:
            self.keeper.unknown = True
            self._show_now()
            return ("Sky: unknown after the restart - WolfRAT may have had "
                    f"{shown.get('label') or 'a sky'} on; it can't tell if this is the same "
                    "map load.")
        scene = self.scene(str(shown.get("scene") or ""))
        if scene is None:
            look = sky.Look.from_json(shown.get("look"))
            if look.is_empty():
                self.keeper.unknown = True
                self._show_now()
                return "Sky: the sky WolfRAT had on before the restart is no longer on the page."
            scene = sky.Scene("custom", str(shown.get("label") or "Custom sky")[:24], look,
                              builtin=False)
        until = shown.get("until")
        left = None if not isinstance(until, (int, float)) else float(until) - time.time()
        source = shown.get("source") if shown.get("source") in ("page", "mod", "map") else "page"
        self.keeper.resume(map_name, scene, source, left, str(shown.get("who") or ""))
        self._show_now()
        return f"Sky: picked up {scene.label} after the restart (same map load)."

    # --------------------------------------------- called by the Weather tab
    def wants_write(self) -> bool:
        return (self.sender.busy() or self.keeper.active is not None or self.keeper.demo_running()
                or bool(self._map_rules) or self._strike is not None)

    def no_server(self, text: str):
        self._memory = None
        self._capable = False
        self._dome = False
        self._dome_missing_ticks = 0
        self.server_lbl.setText("⚪ " + text)
        self.install_btn.setVisible(False)
        self._show_dome()

    def server_tick(self, memory, writable: bool, map_name: Optional[str] = None,
                    players: int = 0, settled: bool = False):
        if memory is None:
            self.no_server(NO_SERVER)
            return
        if memory is not self._memory:
            self._script = "unknown"
        self._memory, self._writable = memory, writable
        self._context = (map_name, int(players or 0), bool(settled))
        self._capable = sky.server_can_do_sky(memory)
        self._dome = self._capable and sky.server_has_sky_dome(memory)
        folder = self._server_dir()
        self._installed = bool(folder) and sky.block_installed(folder)
        self._dome_block = self._installed and sky.block_has_dome(folder)
        self._take_out_dome_lines(folder)
        self._current = self._installed and sky.block_current(folder, dome=self._dome)
        self._old_block = bool(folder) and sky.old_test_block(folder)
        if self._ping_map != map_name:
            self._ping_map = map_name
            if self._script != "yes":
                self._script = "unknown"        # a new map compiled server.wac again
        self._show_server()

    DOME_GONE_TICKS = 2         # polls in a row before WolfRAT takes the dome lines out

    def _take_out_dome_lines(self, folder) -> None:
        """The server.wac block has the sky dome lines but the server's DLL has
        no #121 (a TAC update without it, or the DLL taken out): an action the
        game does not know can stop the whole script compiling, lightning and
        private replies with it.  WolfRAT puts its block back to the one
        without them by itself, after two polls in a row (one bad read is not
        enough), keeps a copy of server.wac first and says so in the log.
        Adding them is the admin's Update button, never automatic."""
        if not (folder and self._dome_block and not self._dome):
            self._dome_missing_ticks = 0
            return
        self._dome_missing_ticks += 1
        if self._dome_missing_ticks < self.DOME_GONE_TICKS:
            return
        try:
            sky.install_block(folder, dome=False)
        except sky.SkyError as exc:
            self._log(f"Sky: the sky dome lines in server.wac need taking out (this server's "
                      f"DLL has no #121) but WolfRAT could not: {exc}")
            return
        self._dome_missing_ticks = 0
        self._dome_block = False
        self._script = "unknown"
        self._log("Sky: this server's DLL has no sky colours (#121) any more, so WolfRAT took "
                  "the sky dome lines out of server.wac (a copy was kept). The other sky "
                  "colours carry on from the next map load.")

    def _show_server(self):
        pid = getattr(self._memory, "pid", "?")
        if self._memory is None:
            return
        if not self._capable:
            text = (f"⚠️ Game server found (process {pid}), but its exe cannot send sky colours. "
                    "It needs the sky-colour patch.")
        elif not self._installed:
            text = ("🟡 The server exe can do sky colours. WolfRAT's lines are not in server.wac "
                    "yet" + (" (an old sky TEST block is - Install replaces it)" if self._old_block
                             else "") + ".")
        elif not self._current and self._dome_block and not self._dome:
            text = ("⚠️ server.wac has the sky dome lines, but this server's DLL has no sky "
                    "colours (#121): the script may not load at all. WolfRAT is taking them "
                    "out (or press Update).")
        elif not self._current and self._dome and not self._dome_block \
                and sky.block_current(self._server_dir(), dome=False):
            text = ("🟡 This server's DLL has the sky colours (#121). Press Update to add the "
                    "sky dome lines (sky, sun glow, clouds) to server.wac - they start "
                    "working at the next map load. Everything else works now.")
        elif not self._current:
            text = ("🟡 The sky lines in server.wac are from an older WolfRAT: indoor colours "
                    "(ceiling / floor) will not show. Press Update - it starts working at the "
                    "next map load.")
        elif self._script == "yes":
            text = f"🟢 Sky colours ready (server process {pid})."
        elif self._script == "no":
            text = ("🟡 The lines are in server.wac but the server has not loaded them yet: they "
                    "start working at the next map load.")
        else:
            text = "🟡 Checking the server's script... (it only runs while someone is on the server)"
        self.server_lbl.setText(text)
        self.install_btn.setText("Update the sky lines in server.wac" if self._installed
                                 else "Install the sky lines in server.wac")
        self.install_btn.setVisible(self._capable and not (self._installed and self._current))
        self._show_dome()
        self._show_now()

    def _show_now(self):
        self.now_lbl.setText("Now: " + self.keeper.describe())
        self.demo_btn.setText("■ Stop the demo" if self.keeper.demo_running() else "▶ Run the demo")

    # ------------------------------------------------------------ the pump
    def _pump(self):
        """Every half second: run the keeper and send one command if the script is free."""
        memory = self._memory
        # Read fresh: the clock is live, so a map name up to 5 s old made a new
        # map's clock look like the old map starting again (Dale, 2026-11-02).
        try:
            map_name, players, settled = (self.live_context or (lambda: self._context))()
        except Exception:
            map_name, players, settled = self._context
        try:
            minutes_left = self.time_left()
        except Exception:
            minutes_left = None
        # The keeper's own steps (and their chat lines) only when a look would
        # really show (14-weather 7); before that it only follows map changes.
        ready = settled and self.can_show() and not self.waiting_for_restart
        timed = self._timed_step(map_name, minutes_left, ready)
        steps = self.keeper.tick(
            map_name=map_name, players=players, settled=ready,
            map_scene=self.map_scene(map_name), minutes_left=minutes_left,
            end_last_minute=self.last_minute_cb.isChecked(), timed=timed)
        for step in steps:
            self._do_step_in_poll(step)
        try:
            self._expire_strike(memory if self._writable else None)
        except Exception as exc:
            self._strike = None
            self._log(f"Sky: lightning strike stopped ({exc}).")
        if memory is None or not self._writable or not self._capable or not self._installed:
            return
        if not settled:
            return
        if not self.waiting_for_restart and map_name == self.keeper.map_name:
            # the map's own script colours, while nothing of ours is showing
            # (read only; a failed read is logged once and 'off' stays as before)
            line = self.keeper.record_map_own(memory,
                                              waiting=self.sender.waiting_since is not None)
            if line:
                self._log(line)
        try:
            self._script_check(memory, players)
            sent = self.sender.pump(memory, lambda key: self.keeper.home_colour(memory, key),
                                    only_ping=self._script != "yes",
                                    map_own=self.keeper.map_own_colour)
        except Exception as exc:
            self.server_lbl.setText(f"⚠️ Sky: {exc}")
            return
        self.keeper.note_sent(sent)
        if sent is not None and sent.code == sky.CMD_PING:
            self._script, self._ping_sent_at = "asked", self._clock()
        try:
            self._strike_tick(memory)
        except Exception as exc:
            self._strike = None
            self._log(f"Sky: lightning strike stopped ({exc}).")
        self._show_now()

    def _timed_step(self, map_name, minutes_left, settled) -> Optional[tuple]:
        """(scene or None, minutes) when one of the map's timed sky steps has
        just come due, for keeper.tick."""
        try:
            timeline = self.timeline_steps(map_name)
        except Exception:
            timeline = []
        ready = settled and not self.keeper.demo_running() and not self.keeper.timed_blocked
        event = self._timed.tick(map_name=map_name, minutes_left=minutes_left,
                                 steps=timeline, settled=ready, load=self.map_loads())
        if event.restarted:
            self._drop_old_map_looks()
            if map_name == self.keeper.map_name:
                self.keeper.new_round()
        if event.step is None:
            return None
        if event.step.sky == map_timeline.SKY_OFF:
            return None, event.step.minutes_left
        scene = self.scene(event.step.sky)
        if scene is None:
            self._log(f"Timed step ({event.step.minutes_left} min left): no sky called "
                      f"'{event.step.sky}' any more - skipped.")
            return None
        return scene, event.step.minutes_left

    def _drop_old_map_looks(self):
        try:
            self.sender.drop_looks(self._memory if self._writable else None)
        except Exception as exc:
            self._log(f"Sky: could not take back the old map's colours ({exc}).")

    def _do_step_in_poll(self, step: sky.Step):
        """Keeper steps from the tick (no poll_now: we are inside one).  Not a
        Manual mode check (it was called _do_quiet; 06-settings M8)."""
        if step.command is not None:
            self.sender.push(step.command)
        if step.log:
            self._log(step.log)
        if step.announce and self.announce_cb.isChecked() and self._send_chat:
            try:
                self._send_chat(step.announce)
            except Exception:
                pass
        if step.flash and self._flash:
            try:
                self._flash(False)
            except Exception:
                pass

    def _script_check(self, memory, players: int):
        slot = self.sender.slot(memory)
        if self._script == "asked":
            if slot == sky.CMD_PONG:
                self._script = "yes"
                self._show_server()
            elif players > 0 and self._ping_sent_at is not None \
                    and self._clock() - self._ping_sent_at > sky.PING_TIMEOUT:
                self.sender.take_back(memory, sky.CMD_PING)
                self._script = "no"
                self._show_server()
        elif self._script == "unknown" and not any(c.code == sky.CMD_PING
                                                   for c in self.sender.queued()):
            self.sender.push(sky.Command(sky.CMD_PING, label="ping"), replace_looks=False)
        elif self._script == "yes" and slot not in sky.CMD_FREE and self.sender.waiting_since \
                and players > 0 and self._clock() - self.sender.waiting_since > 10:
            # our command has sat unread for 10 s with players on: the script is gone
            self._script = "unknown"
        elif self._script == "no" and players > 0 and self._ping_sent_at is not None \
                and self._clock() - self._ping_sent_at > 60:
            self._script = "unknown"            # ask again now and then

    # ------------------------------------------------------------- settings
    _LABEL = "Sky colours and map rules (wolfrat_sky.json)"

    def _load(self) -> dict:
        """safe_store + one check per value (review-1215 14-weather 2,
        17-core pattern 1): a damaged file is kept aside and the owner told; a
        value of the wrong kind falls back to its own default, one unusable
        sky is left out, and WolfRAT still opens."""
        data = safe_store.load_data(self._file, label=self._LABEL)
        pick = safe_store.pick
        for key, default in (("mods", False), ("announce", True), ("last_minute", False)):
            if key in data:
                data[key] = pick(data, key, default, bool, label=self._LABEL)
        if "minutes" in data:
            value = pick(data, "minutes", None, int, lo=0, label=self._LABEL)
            if value is None:
                del data["minutes"]
            else:
                data["minutes"] = value
        for key in ("editor", "own", "maps"):
            if key in data and not isinstance(data[key], dict):
                pick(data, key, {}, dict, label=self._LABEL)          # one log line
                del data[key]
        if "editor" in data:
            try:
                sky.Look.from_json(data["editor"])
            except Exception:
                pick({"editor": None}, "editor", {}, dict, label=self._LABEL)
                del data["editor"]
        own = {}
        for key, look in (data.get("own") or {}).items():
            try:
                if isinstance(look, dict):
                    sky.Look.from_json(look)
                    own[key] = look
            except Exception:
                pick({key: None}, key, {}, dict, label=self._LABEL)
        if "own" in data:
            data["own"] = own
        return data

    def _save(self, *_):
        if not hasattr(self, "fade_spin"):
            return
        data = {
            "mods": self.mods_cb.isChecked(),
            "announce": self.announce_cb.isChecked(),
            "last_minute": self.last_minute_cb.isChecked(),
            "minutes": self.minutes_spin.value(),
            "editor": self.editor_look().to_json(),
            "own": {k: {"label": s.label, **s.look.to_json()} for k, s in self._own.items()},
            "maps": dict(self._map_rules),
        }
        if not safe_store.save(self._file, data, label=self._LABEL):
            self._log("Sky: could not save settings (the log says why).")
