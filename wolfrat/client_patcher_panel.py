"""The Client patcher page on the Server tab: a player picks their game exe
(any name) and WolfRAT writes a patched copy beside it (see client_patcher)."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from wolfrat import client_patcher as C
from wolfrat import safe_store
from wolfrat import server_patches as sp
from wolfrat.protocol import wire_log
from wolfrat.server_patcher import PatchError
from wolfrat.server_patcher_panel import (_NOTE, _TEXT, _WARN, CANNOT_TELL_TIP, STEAM_NOTE, UNPROVEN,
                                          UNPROVEN_TIP, _doc, _note)

INTRO = ("For players: pick your game's exe (whatever it is called). WolfRAT writes a patched "
         "copy beside it and never changes the one you picked.")
NO_EXE = "No exe chosen yet. Press Choose exe... and pick your game's jointops.exe."
NOT_KNOWN = "WolfRAT does not recognise this exe, so it will not patch it."

TICKS = (   # key, label, doc page, what it does
    ("laa", "4 GB fix (Large Address Aware)", "05-large-address-aware.md",
     "Lets the game use up to 4 GB of memory on 64-bit Windows."),
    # version 2 (the single player fix) is checked in an emulator, not yet in a game
    # (public note 02 status line; review 2026-12-15, 01-server 25)
    ("vehicle", "Vehicle weapon fix" + UNPROVEN, "02-vehicle-weapon-restore.md",
     "Getting out of a vehicle gives you back the weapon you were holding, not the one you "
     "last died with. This version is checked against the game's code, not yet in a real game."),
    ("spectator", "Spectator mode 2", "13-spectator-hud-client.md",
     "When spectating: chat, blue/red name tags and a health bar over every player, and T/Y "
     "chat works. Your chat only reaches players on servers with the spectator chat patch. "
     "The free camera flies faster: standing is fast, crouch is medium, prone is the old slow "
     "speed."),
    ("grass", "Longer grass (128 m)", "10-grass-128m.md",
     "Extends grass out to 128 m. If other players do not have it, it can put you at a "
     "disadvantage: they see past grass that you cannot."),
)


class ClientPatcherPanel(QWidget):
    """``settings_file`` remembers the last exe picked (None = do not remember)."""

    def __init__(self, settings_file: Optional[Path] = None, parent=None):
        super().__init__(parent)
        self._settings_file = settings_file
        self.path = self._load_path()
        self.state: Optional[C.State] = None
        self.result: Optional[C.Result] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        page = QVBoxLayout(body)

        page.addWidget(_note(INTRO))
        top = QHBoxLayout()
        self.path_lbl = QLabel()
        self.path_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.path_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.path_lbl.setStyleSheet(f"color: {_TEXT};")
        top.addWidget(self.path_lbl, 1)
        self.choose_btn = QPushButton("Choose exe...")
        self.choose_btn.clicked.connect(self._choose)
        top.addWidget(self.choose_btn)
        page.addLayout(top)
        self.status_lbl = _note()
        page.addWidget(self.status_lbl)

        group = QGroupBox("Client patches")
        box = QVBoxLayout(group)
        self.boxes, self.notes = {}, {}
        for key, label, doc, what in TICKS:
            row = QHBoxLayout()
            check = QCheckBox(label)
            row.addWidget(check)
            row.addStretch(1)
            row.addWidget(_doc(doc))
            box.addLayout(row)
            note = _note(what)
            box.addWidget(note)
            self.boxes[key], self.notes[key] = check, note
        if "vehicle" in self.boxes:
            self.boxes["vehicle"].setToolTip(UNPROVEN_TIP)
        # the withdrawn '2 GB' patch (public note 04): only on an exe that carries it
        row = QHBoxLayout()
        self.old_2gb_box = QCheckBox("Put back the old '2 GB' patch's values")
        self.old_2gb_box.setToolTip(sp.OLD_2GB_WORDS + " On a player's game the camera angle "
                                    "limit is the one that can be noticed.")
        row.addWidget(self.old_2gb_box)
        row.addStretch(1)
        row.addWidget(_doc("04-memory-2gb.md"))
        self.old_2gb_row = QWidget()
        self.old_2gb_row.setLayout(row)
        self.old_2gb_row.setVisible(False)
        box.addWidget(self.old_2gb_row)
        page.addWidget(group)

        bottom = QHBoxLayout()
        self.build_btn = QPushButton("Build patched copy")
        self.build_btn.setStyleSheet("font-weight: bold; padding: 4px 14px;")
        self.build_btn.clicked.connect(self.build)
        bottom.addWidget(self.build_btn)
        bottom.addStretch(1)
        # review 2026-12-15 (01-server 57): the page was read only when an exe was chosen
        self.reread_btn = QPushButton("Read again")
        self.reread_btn.setToolTip("Read the chosen exe again (after you swapped the copy in).")
        self.reread_btn.clicked.connect(self.refresh)
        bottom.addWidget(self.reread_btn)
        page.addLayout(bottom)
        self.result_lbl = QLabel()
        self.result_lbl.setWordWrap(True)
        self.result_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.result_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        page.addWidget(self.result_lbl)
        page.addStretch(1)

        self.refresh()

    # ------------------------------------------------------------------
    _LABEL = "Client patcher settings (wolfrat_client_patcher.json)"

    def _load_path(self) -> str:
        # safe_store (review-1215 17-core pattern 1).
        if self._settings_file is None:
            return ""
        data = safe_store.load_data(self._settings_file, label=self._LABEL)
        return safe_store.pick(data, "exe", "", str, label=self._LABEL)

    def _save_path(self):
        if self._settings_file is None:
            return
        if not safe_store.save(self._settings_file, {"exe": self.path}, label=self._LABEL, indent=None):
            wire_log("[PATCHER] could not remember the client exe (the log says why)")

    def _choose(self):
        start = os.path.dirname(self.path) if self.path else ""
        path, _ = QFileDialog.getOpenFileName(self, "Choose your game's exe", start, "Programs (*.exe)")
        if path:
            self.choose(os.path.normpath(path))

    def choose(self, path: str):
        self.path = path
        self._save_path()
        self.refresh()

    def refresh(self):
        self.result = None
        self.result_lbl.setText("")
        self.state = None
        if not self.path:
            self.path_lbl.setText("Game exe: (none)")
            self._status(NO_EXE, warn=False)
            self._enable(False)
            return
        self.path_lbl.setText(f"Game exe: {self.path}")
        self.path_lbl.setToolTip(self.path)
        try:
            self.state = C.read_state(self.path)
        except PatchError as exc:
            self._status(str(exc), warn=True)
            self._enable(False)
            return
        except Exception as exc:                  # never a crash box for a strange file
            wire_log(f"[PATCHER] could not read client exe {self.path}: {exc!r}")
            self.state = None
            self._status("WolfRAT could not read this exe (a damaged or unusual file).", warn=True)
            self._enable(False)
            return
        if not self.state.known:
            steam = self.state.stamp == sp.BUILD_STAMP_1757
            self.state = None
            self._status(STEAM_NOTE if steam else NOT_KNOWN, warn=True)
            self._enable(False)
            return
        self._status("", warn=False)
        self._enable(True)
        self._show(self.state, C.default_choice(self.state))

    def _status(self, text: str, warn: bool):
        self.status_lbl.setText(text)
        self.status_lbl.setVisible(bool(text))
        self.status_lbl.setStyleSheet(_WARN if warn else _NOTE)

    def _enable(self, on: bool):
        for check in self.boxes.values():
            check.setEnabled(on)
        self.build_btn.setEnabled(on)
        if not on:
            self.old_2gb_row.setVisible(False)
            self.old_2gb_box.setChecked(False)

    def _show(self, state: C.State, choice: C.Choice):
        have = {"laa": state.laa, "vehicle": bool(state.vehicle),
                "spectator": state.spectator_complete, "grass": bool(state.grass)}
        for key, label, _doc_page, what in TICKS:
            check, note = self.boxes[key], self.notes[key]
            blocked = C.why_not(state, key) if key in ("spectator", "grass") else ""
            if key == "grass" and state.grass is None:
                # WolfRAT cannot tell: greyed, never "nothing to build" (review
                # 2026-12-15, 01-server 21)
                blocked = CANNOT_TELL_TIP
            removable = key == "grass"            # grass can be taken out again (Dale)
            check.setChecked(have[key] or (getattr(choice, key) and not blocked))
            check.setEnabled((removable or not have[key]) and not blocked)
            check.setText(label + ("  (already in - untick to remove)" if have[key] and removable
                                   else "  (already in)" if have[key]
                                   else "  (version 1 in - this updates it to 2: fast camera)"
                                   if key == "spectator" and state.spectator_needs_fast
                                   else "  (version 1 in - this updates it to 2: single player fix)"
                                   if key == "vehicle" and state.vehicle_old else ""))
            note.setText(blocked or what)
            note.setStyleSheet(_WARN if blocked else _NOTE)
        # unticked: whether to tick it by default is Dale's call (review 2026-12-15)
        self.old_2gb_row.setVisible(bool(state.old_2gb))
        self.old_2gb_box.setChecked(False)

    def choice(self) -> C.Choice:
        choice = C.Choice(**{key: self.boxes[key].isChecked() for key in self.boxes})
        choice.revert_2gb = bool(self.state and self.state.old_2gb) and self.old_2gb_box.isChecked()
        return choice

    # ------------------------------------------------------------------
    def build(self):
        if not self.path or self.state is None:
            return
        try:
            self.result = C.build(self.path, self.choice())
        except Exception as exc:                  # a PatchError, or a file that changed under us
            self.result = None
            text = str(exc) if isinstance(exc, PatchError) else \
                "WolfRAT could not build from this exe (a damaged or unusual file)."
            wire_log(f"[PATCHER] client copy not built: {exc!r}")
            self.result_lbl.setText(f'<span style="color:#ff6050">{html.escape(text)}</span>')
            return
        result = self.result
        wire_log(f"[PATCHER] built client {result.exe_path} changes: {', '.join(result.changed)}")
        steps = "".join(f"<li>{html.escape(step)}</li>" for step in result.steps)
        self.result_lbl.setText(
            f'<b style="color:#40d040">Built {html.escape(os.path.basename(result.exe_path))}</b> '
            f'<span style="color:{_TEXT}">beside your exe. Changes: '
            f'{html.escape(", ".join(result.changed))}.</span><br>'
            f'<span style="color:{_TEXT}">To use it:</span>'
            f'<ol style="color:{_TEXT}; margin-top:2px">{steps}</ol>')
