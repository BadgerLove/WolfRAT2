"""The Patcher page on the Server tab: tick the patches, WolfRAT writes a
patched copy of the server's exe beside it (see server_patcher).  The running
exe is never touched; the admin stops the server and renames the copy."""

from __future__ import annotations

import html
import os
from typing import Callable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QFileDialog, QGroupBox,
                             QHBoxLayout, QLabel, QPushButton, QRadioButton, QScrollArea,
                             QSizePolicy, QVBoxLayout, QWidget)

from wolfrat import server_patcher as P
from wolfrat import server_patches as sp
from wolfrat.protocol import wire_log

_TEXT = "#c8b040"
_NOTE = "color: #a89830; font-size: 8pt;"
_WARN = "color: #ffa030; font-size: 8pt;"

FPS_TEXT = "Frame rate lock (~125 FPS)"
SPAWN_TEXT = "Spawn protection set in game.cfg"
FPS_NOTE = ("Set lock_framerate = 7 in game.cfg (with the server stopped). Without it the "
            "server runs one CPU core at 100%.")
# Patches checked against the game code or in an emulator, not yet in a real game
# (public notes 19, 20, 21, 22 status lines; review 2026-12-15, 01-server 25).
UNPROVEN = "  (not yet proven in game)"
UNPROVEN_TIP = ("Checked against the game's code, but not yet tested in a real game. "
                "Try it on a test server first.")
CANNOT_TELL_TIP = ("This exe has something else where this patch goes (patched another way, "
                   "or a build WolfRAT does not know), so WolfRAT leaves it alone.")
NO_EXE_NOTE = "No exe to look at yet."
MEMORY_LOCKED_NOTE = ("This server has a hook DLL (binkw32.dll, e.g. onHook) that sets the mission "
                      "memory itself, and WolfRAT cannot read which size it sets. The memory is "
                      "left as it is: changing it in the exe would stop that DLL starting the server.")
MEMORY_DLL_NOTE = ("The mission memory is set by this server's binkw32.dll, so WolfRAT changes a copy "
                   "of the DLL, not the exe. A new binkw32.dll from an update brings its own setting back.")
STEAM_NOTE = sp.STEAM_COPY
RESEND_NOTE = ("Your server has Smart Resend, which handles lost packets; hole-skip goes into "
               "the exe as a backup.")


def spawn_in_cfg(cfg: dict) -> str:
    """What game.cfg says, as it says it (Dale: the patched server writes 0 at
    first, so an admin sees it and knows to change it)."""
    value = sp._cfg_int(cfg, "e_spawn_protection")
    return "not in game.cfg yet" if value is None else f"game.cfg says {value} seconds"
ADMIN_FIX_HAVE = ("Already in your server. WolfRAT keeps it in every exe it builds: the other "
                  "patches are no use on a server that falls over.")
ADMIN_FIX_MISSING = ("Your server does not have this yet, so it can crash when admin tools such as "
                     "WolfRAT connect (the 'empty server' SYSDUMP). WolfRAT always adds it and will "
                     "not build a server exe without it - the other patches are no use on a server "
                     "that falls over.")
ADMIN_FIX_AT_START = ("Your server adds this when it starts, but the exe itself does not carry it. "
                      "WolfRAT puts it in the exe too, so it is there whatever starts the server. "
                      "Nothing clashes: the start-up fix sees it is already in and leaves it.")
NOT_KNOWN = ("WolfRAT does not recognise this exe, so it will not patch it. It knows Joint Ops "
             "1.7.5.7 server exes (and mods that use the same exe).")
NO_SERVER = ("No game server found on this PC. Start the server (WolfRAT finds its exe), or press "
             "Choose exe... to pick a jointops.exe.")


def _note(text: str = "", style: str = _NOTE) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setStyleSheet(style)
    return label


def _doc(name: str) -> QLabel:
    link = QLabel(f'<a href="{sp.DOCS}{name}" style="color:#5090ff">?</a>')
    link.setOpenExternalLinks(True)
    link.setToolTip("What is this?")
    return link


class ServerPatcherPanel(QWidget):
    """``exe_path()`` -> the running server's jointops.exe, or "" if none."""

    def __init__(self, exe_path: Callable[[], str], live: Optional[sp.LiveRead] = None, parent=None):
        super().__init__(parent)
        self._exe_path = exe_path
        self._live = live
        self._chosen = ""                 # picked with Choose exe..., wins over the running one
        self.path = ""
        self.state: Optional[P.State] = None
        self.result: Optional[P.Result] = None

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

        # which exe
        top = QHBoxLayout()
        self.path_lbl = QLabel()
        self.path_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.path_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.path_lbl.setStyleSheet(f"color: {_TEXT};")
        top.addWidget(self.path_lbl, 1)
        self.choose_btn = QPushButton("Choose exe...")
        self.choose_btn.clicked.connect(self._choose)
        top.addWidget(self.choose_btn)
        self.running_btn = QPushButton("Use the running server")
        self.running_btn.clicked.connect(self._use_running)
        top.addWidget(self.running_btn)
        page.addLayout(top)
        self.status_lbl = _note()
        page.addWidget(self.status_lbl)

        columns = QHBoxLayout()
        left, right = QVBoxLayout(), QVBoxLayout()
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        page.addLayout(columns)

        always = QGroupBox("Always included")
        box = QVBoxLayout(always)
        row = QHBoxLayout()
        self.admin_box = QCheckBox("Admin-port crash fix")
        self.admin_box.setChecked(True)
        self.admin_box.setEnabled(False)
        row.addWidget(self.admin_box)
        row.addStretch(1)
        row.addWidget(_doc("01-admin-port-crash-fix.md"))
        box.addLayout(row)
        self.admin_note = _note()
        box.addWidget(self.admin_note)
        left.addWidget(always)

        speed = QGroupBox("Server speed")
        box = QVBoxLayout(speed)
        row = QHBoxLayout()
        self.speed_group = QButtonGroup(self)
        self.speed_btns = {}
        for hz in P.SPEEDS:
            btn = QRadioButton(f"{hz} Hz")
            self.speed_group.addButton(btn, hz)
            self.speed_btns[hz] = btn
            row.addWidget(btn)
        row.addStretch(1)
        row.addWidget(_doc("07-packet-send-rate.md"))
        box.addLayout(row)
        row = QHBoxLayout()
        self.hole_box = QCheckBox("Hole-skip")
        self.hole_box.setEnabled(False)            # follows the speed: in at 64 and 125 Hz
        row.addWidget(self.hole_box)
        row.addStretch(1)
        row.addWidget(_doc("09-nwu-hole-skip.md"))
        box.addLayout(row)
        self.speed_note = _note()
        box.addWidget(self.speed_note)
        self.speed_group.idToggled.connect(self._speed_toggled)
        left.addWidget(speed)

        memory = QGroupBox("Mission memory")
        box = QVBoxLayout(memory)
        row = QHBoxLayout()
        self.memory_group = QButtonGroup(self)
        self.memory_btns = {}
        for mb in P.MEMORY:
            btn = QRadioButton(P.MEMORY_WORDS[mb])
            self.memory_group.addButton(btn, mb)
            self.memory_btns[mb] = btn
            row.addWidget(btn)
        row.addStretch(1)
        row.addWidget(_doc("04-memory-2gb.md"))
        box.addLayout(row)
        box.addWidget(_note("192 MB is the game's normal. Big maps need 512 MB; 1 GB for the largest."))
        self.memory_note = _note()
        box.addWidget(self.memory_note)
        self.memory_group.idToggled.connect(self._memory_toggled)
        left.addWidget(memory)
        left.addStretch(1)

        extras = QGroupBox("Patches")
        box = QVBoxLayout(extras)

        def tick(text: str, doc: str) -> QCheckBox:
            line = QHBoxLayout()
            check = QCheckBox(text)
            line.addWidget(check)
            line.addStretch(1)
            line.addWidget(_doc(doc))
            box.addLayout(line)
            return check

        self.fps_box = tick(FPS_TEXT, "11-fps-lock-125.md")
        self.fps_note = _note()
        box.addWidget(self.fps_note)
        self.fps_box.toggled.connect(self._fps_note_follow)
        self.laa_box = tick("Large Address Aware (more than 2 GB)", "05-large-address-aware.md")
        self.kill_box = tick("Kill List crash fix", "14-spectator-chat-server.md")
        # No seconds box: the time lives in game.cfg, which only the admin edits
        # (server stopped).  When the patch is in, the line reads game.cfg back.
        self.spawn_box = tick(SPAWN_TEXT, "12-spawn-protection-config.md")
        self.spectator_box = tick("Spectator chat", "14-spectator-chat-server.md")
        self.chat_box = tick("Long chat (118 characters)", "15-long-chat-server.md")
        line = QHBoxLayout()
        line.addSpacing(22)
        self.colour_box = QCheckBox("with colours")
        line.addWidget(self.colour_box)
        line.addStretch(1)
        box.addLayout(line)
        self.chat_box.toggled.connect(self.colour_box.setEnabled)
        # two patches, not one: a server may want one and not the other (Dale 2026-10-14)
        self.claymore_box = tick(P.KEEP_WORDS["claymore"], "19-keep-claymores.md")
        self.mine_box = tick(P.KEEP_WORDS["at_mine"], "20-keep-at-mines.md")
        self.revive_box = tick(P.REVIVE_WORDS, "21-revive-after-fall.md")
        self.revive_box.setToolTip("Medics can revive a player whose body fell after death "
                                   "(off a roof, or thrown by a blast).")
        self.fp_box = tick(P.FP_WORDS, "22-first-person-driver.md")
        self.fp_box.setToolTip("Makes mp_3rdperson_driver in game.cfg work. After swapping the exe "
                               "in, set mp_3rdperson_driver = 0 to lock first person in vehicles "
                               "(1 = third person allowed). Players need nothing. " + UNPROVEN_TIP)
        box.addWidget(_note("    then set mp_3rdperson_driver = 0 in game.cfg to lock it (1 = third person)"))
        # the withdrawn first version of patch 04: shown only on an exe that carries it
        self.old_2gb_box = tick("Put back the old '2 GB' patch's values", "04-memory-2gb.md")
        self.old_2gb_box.setToolTip(sp.OLD_2GB_WORDS + " This puts the four game values back "
                                    "(public note 04, revert_memory_2gb.py).")
        self.old_2gb_box.setVisible(False)
        self.extras_note = _note()
        box.addWidget(self.extras_note)
        right.addWidget(extras)
        right.addStretch(1)

        bottom = QHBoxLayout()
        self.build_btn = QPushButton("Build patched copy")
        self.build_btn.setStyleSheet("font-weight: bold; padding: 4px 14px;")
        self.build_btn.clicked.connect(self.build)
        bottom.addWidget(self.build_btn)
        bottom.addWidget(_note("Your server keeps running: WolfRAT writes a new exe beside it "
                               "and tells you how to swap it in."), 1)
        self.reread_btn = QPushButton("Read again")
        self.reread_btn.setToolTip("Read the exe, binkw32.dll and game.cfg again (after you "
                                   "swapped a file in or edited game.cfg).")
        self.reread_btn.clicked.connect(lambda: self.refresh(force=True))
        bottom.addWidget(self.reread_btn)
        page.addLayout(bottom)
        self.result_lbl = QLabel()
        self.result_lbl.setWordWrap(True)
        self.result_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.result_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        page.addWidget(self.result_lbl)
        self.copy_btn = QPushButton("Copy steps")
        self.copy_btn.setToolTip("Copy the swap-in steps, to paste them somewhere safe.")
        self.copy_btn.clicked.connect(self.copy_steps)
        self.copy_btn.setVisible(False)
        row = QHBoxLayout()
        row.addWidget(self.copy_btn)
        row.addStretch(1)
        page.addLayout(row)
        page.addStretch(1)

        # the build the steps belong to: kept until the next Build or another exe
        # (review 2026-12-15, 01-server 4: they vanished when the server stopped)
        self._result_for = ""
        self._seen = None                 # (path, sizes, dates) of the last read
        self.refresh(force=True)

    # ------------------------------------------------------------------
    def _choose(self):
        start = os.path.dirname(self.path) if self.path else ""
        path, _ = QFileDialog.getOpenFileName(self, "Choose the server's exe", start,
                                              "Programs (*.exe)")
        if path:
            self._chosen = os.path.normpath(path)
            self.refresh(force=True)

    def _use_running(self):
        self._chosen = ""
        self.refresh(force=True)

    def _target(self) -> str:
        if self._chosen:
            return self._chosen
        try:
            return self._exe_path() or ""
        except Exception:
            return ""

    @staticmethod
    def _file_stamp(path: str):
        """Path plus size and date of the exe, binkw32.dll and game.cfg: a swapped
        file or an edited game.cfg re-reads the page (review 2026-12-15, 01-server 57)."""
        stamp = [path]
        folder = os.path.dirname(path)
        for name in (path, os.path.join(folder, "binkw32.dll"), os.path.join(folder, "game.cfg")):
            try:
                st = os.stat(name)
                stamp += [st.st_size, st.st_mtime]
            except OSError:
                stamp += [None, None]
        return tuple(stamp)

    def refresh(self, force: bool = False):
        """Re-read the exe.  Keeps the admin's ticks unless the exe changed."""
        path = self._target()
        stamp = self._file_stamp(path) if path else None
        if path == self.path and stamp == self._seen and not force:
            return
        self.path, self._seen = path, stamp
        # The last Build's steps stay on screen until the next Build or a different
        # exe: stopping the server (step 1) makes the path go blank for a while.
        if path and path != self._result_for:
            self._clear_result()
        self.running_btn.setVisible(bool(self._chosen))
        self.state = None                         # never the last exe's ticks on a new file
        if not path:
            self.path_lbl.setText("Server exe: (none)")
            self._set_status(NO_SERVER if not self.result else
                             "The game server has stopped. Carry on with the steps below.", warn=True)
            self._set_enabled(False)
            return
        self.path_lbl.setText(f"Server exe: {path}")
        self.path_lbl.setToolTip(path)
        try:
            self.state = P.read_state(path, self._live_for(path))
        except P.PatchError as exc:
            self._set_status(str(exc), warn=True)
            self._set_enabled(False)
            return
        except Exception as exc:                  # never a crash box for a strange file
            wire_log(f"[PATCHER] could not read {path}: {exc!r}")
            self._set_status("WolfRAT could not read this exe (a damaged or unusual file).", warn=True)
            self._set_enabled(False)
            return
        if not self.state.known:
            steam = self.state.stamp == sp.BUILD_STAMP_1757
            self.state = None
            self._set_status(STEAM_NOTE if steam else NOT_KNOWN, warn=True)
            self._set_enabled(False)
            return
        status = f"Now: {sp.check(path, self._live_for(path)).headline}"
        warn = False
        if os.path.basename(path).lower() == P.OUT_EXE:
            status, warn = P.COPY_NAME, True
        elif P.launcher_beside(path):
            # review 2026-12-15 (01-server 37): unsettled whether the launcher puts its
            # own exe back on Host, so say it and say how to check
            status += "  " + P.LAUNCHER_STEP
            warn = True
        self._set_status(status, warn=warn)
        self._set_enabled(True)
        self._show_state(self.state, P.default_choice(self.state))

    def _clear_result(self):
        self.result = None
        self._result_for = ""
        self.result_lbl.setText("")
        self.copy_btn.setVisible(False)

    def copy_steps(self):
        if self.result is None:
            return
        QApplication.clipboard().setText(P.steps_text(self.result.changed, self.result.steps))

    def _live_for(self, path: str) -> Optional[sp.LiveRead]:
        """The running server only counts for its own exe, not a chosen one."""
        return None if self._chosen else self._live

    def _set_status(self, text: str, warn: bool):
        self.status_lbl.setText(text)
        self.status_lbl.setStyleSheet(_WARN if warn else _NOTE)

    def _set_enabled(self, on: bool):
        for widget in (list(self.speed_btns.values()) + list(self.memory_btns.values())
                       + [self.fps_box, self.laa_box, self.kill_box, self.spawn_box,
                          self.spectator_box, self.chat_box, self.colour_box,
                          self.claymore_box, self.mine_box, self.revive_box, self.fp_box,
                          self.old_2gb_box, self.build_btn]):
            widget.setEnabled(on)
        if not on:
            # nothing to look at: say so, never "your server does not have this"
            # (review 2026-12-15, 01-server 58)
            self.admin_note.setText(NO_EXE_NOTE)
            self.admin_note.setStyleSheet(_NOTE)
            self.speed_note.setText("")
            self.memory_note.setText("")
            self.extras_note.setText("")
            self.old_2gb_box.setVisible(False)

    @staticmethod
    def _already(box: QCheckBox, text: str, have: Optional[bool]):
        """have: True = in, False = not in, None = WolfRAT cannot tell (greyed, not
        ticked, with a tooltip; review 2026-12-15, 01-server 21: such a tick used to
        be skipped by Build without a word)."""
        box.setText(text + ("  (already in)" if have else ""))
        box.setToolTip("")
        if have:
            box.setChecked(True)
        if have is None:
            box.setChecked(False)
            box.setToolTip(CANNOT_TELL_TIP)
        box.setEnabled(have is False)

    def _show_state(self, state: P.State, choice: P.Choice):
        have = state.admin_fix or state.admin_fix_live
        self.admin_note.setText(ADMIN_FIX_HAVE if state.admin_fix else
                                ADMIN_FIX_AT_START if have else ADMIN_FIX_MISSING)
        self.admin_note.setStyleSheet(_NOTE if have else _WARN)

        for hz, btn in self.speed_btns.items():
            ok, why = P.speed_allowed(state, hz)
            btn.setEnabled(ok)
            btn.setToolTip(why)
        self.speed_btns[choice.speed].setChecked(True)
        self._speed_toggled(choice.speed, True)

        self._show_memory(state, choice)

        self.fps_box.setChecked(choice.fps_lock)
        self._already(self.fps_box, FPS_TEXT, bool(state.fps_lock))
        self._fps_follow_speed(choice.speed)
        self._fps_note_follow()
        self.laa_box.setChecked(choice.laa)
        self._already(self.laa_box, "Large Address Aware (more than 2 GB)", state.laa)
        self.kill_box.setChecked(choice.kill_list)
        self._already(self.kill_box, "Kill List crash fix", state.kill_list)
        self.spectator_box.setChecked(choice.spectator)
        self._already(self.spectator_box, "Spectator chat", state.spectator)
        self.chat_box.setChecked(choice.long_chat)
        chat = None if state.long_chat is None else state.long_chat in ("plain", "colour")
        self._already(self.chat_box, "Long chat (118 characters)", chat)
        self.colour_box.setChecked(choice.chat_colour)
        self.colour_box.setEnabled(self.chat_box.isChecked() and state.long_chat is not None)
        # the four patches not yet proven in a game say so (review 2026-12-15, 01-server 25)
        for box, device, have in ((self.claymore_box, "claymore", state.keep_claymores),
                                  (self.mine_box, "at_mine", state.keep_at_mines)):
            box.setChecked(choice.keep_claymores if device == "claymore" else choice.keep_at_mines)
            self._already(box, P.KEEP_WORDS[device] + UNPROVEN, have)
            if have is not None:
                box.setToolTip(UNPROVEN_TIP)
        self.revive_box.setChecked(choice.revive_fall)
        self._already(self.revive_box, P.REVIVE_WORDS + UNPROVEN, state.revive_fall)
        if state.revive_fall is not None:
            self.revive_box.setToolTip("Medics can revive a player whose body fell after death "
                                       "(off a roof, or thrown by a blast). " + UNPROVEN_TIP)
        self.fp_box.setChecked(choice.first_person)
        self._already(self.fp_box, P.FP_WORDS + UNPROVEN, state.first_person)
        if state.first_person is not None:
            self.fp_box.setToolTip("Makes mp_3rdperson_driver in game.cfg work. After swapping the exe "
                                   "in, set mp_3rdperson_driver = 0 to lock first person in vehicles "
                                   "(1 = third person allowed). Players need nothing. " + UNPROVEN_TIP)
        # the withdrawn '2 GB' patch: only shown when this exe carries it, unticked
        # (review 2026-12-15, 01-server 26; whether to tick it by default is Dale's call)
        self.old_2gb_box.setVisible(bool(state.old_2gb))
        self.old_2gb_box.setChecked(choice.revert_2gb)
        self.old_2gb_box.setEnabled(bool(state.old_2gb))

        self.spawn_box.setChecked(choice.spawn)
        self._already(self.spawn_box, SPAWN_TEXT, state.spawn == "config")
        if state.spawn == "config":
            self.spawn_box.setText(f"{SPAWN_TEXT}  (already in: {spawn_in_cfg(state.cfg)})")
        notes = []
        if state.spawn == "fixed":
            self.spawn_box.setChecked(False)
            self.spawn_box.setEnabled(False)
            notes.append("Spawn protection is fixed inside this exe, so it cannot be moved to "
                         "game.cfg. Start from an unpatched exe for that.")
        elif state.spawn == "stock" and state.spawn_live_ticks:
            notes.append(f"Spawn protection is already set to about "
                         f"{state.spawn_live_ticks * 16 / 1000:.1f} s when the server starts. Tick "
                         "this only to move it to game.cfg instead.")
        elif state.spawn == "unknown":
            self.spawn_box.setChecked(False)
            self.spawn_box.setEnabled(False)
            self.spawn_box.setToolTip(CANNOT_TELL_TIP)
        if state.old_2gb:
            notes.append(sp.OLD_2GB_WORDS + " Tick 'Put back' to set them to the game's own values.")
        if choice.memory is not None:
            self._memory_toggled(choice.memory, True)
        self.extras_note.setText(" ".join(notes))

    def _show_memory(self, state: P.State, choice: P.Choice):
        """No button picked = the memory is left as it is.  Greyed under a hook DLL
        WolfRAT cannot read (review 2026-12-15, 01-server 2), and nothing picked
        when the exe's value has no name (01-server 35)."""
        self.memory_group.setExclusive(False)
        for btn in self.memory_btns.values():
            btn.setChecked(False)
            btn.setEnabled(not state.memory_locked)
        self.memory_group.setExclusive(True)
        if choice.memory is not None:
            self.memory_btns[choice.memory].setChecked(True)
        if state.memory_locked:
            self.memory_note.setText(MEMORY_LOCKED_NOTE)
            self.memory_note.setStyleSheet(_WARN)
        elif state.memory_in_dll:
            self.memory_note.setText(MEMORY_DLL_NOTE)
            self.memory_note.setStyleSheet(_NOTE)
        elif state.memory is None and state.exe_memory_raw:
            self.memory_note.setText(f"This exe is set to {state.exe_memory_raw / 0x100000:g} MB. WolfRAT "
                                     "leaves that alone unless you pick a size above.")
            self.memory_note.setStyleSheet(_NOTE)
        else:
            self.memory_note.setText("")

    def _fps_note_follow(self, *_):
        """The lock needs lock_framerate = 7 in game.cfg, or the server runs
        flat out on one core (Dale 2026-09-27)."""
        state = self.state
        if state is None or not self.fps_box.isChecked():
            self.fps_note.setText("")
            self.fps_note.setVisible(False)
            return
        self.fps_note.setVisible(True)
        lock = sp._cfg_int(state.cfg, "lock_framerate")
        if not sp.fps_lock_needs_line(state.cfg):
            # 8, 16 and the rest are real settings: say what they give, leave them
            # (review 2026-12-15, 01-server 24; the Patches page's own rule)
            self.fps_note.setText(f"game.cfg has lock_framerate = {lock} ({sp.fps_for(lock)}).")
            self.fps_note.setStyleSheet(_NOTE)
        else:
            self.fps_note.setText(FPS_NOTE)
            self.fps_note.setStyleSheet(_WARN)

    def _fps_follow_speed(self, hz: int):
        """125 Hz locks the frame rate lock on (Dale 2026-09-27)."""
        if self.state is None or self.state.fps_lock:
            return                                  # already in: shown as such
        if hz == 125:
            self.fps_box.setChecked(True)
            self.fps_box.setEnabled(False)
            self.fps_box.setText(FPS_TEXT + "  (needed for 125 Hz)")
        else:
            self.fps_box.setEnabled(True)
            self.fps_box.setText(FPS_TEXT)

    def _speed_toggled(self, hz: int, on: bool):
        """Hole-skip comes with 64 and 125 Hz, in the version made for that speed."""
        state = self.state
        if not on or state is None:
            return
        self._fps_follow_speed(hz)
        made_for = sp.HOLE_VERSIONS.get(state.hole_settings) if state.hole_skip else None
        if hz == 32:
            self.hole_box.setChecked(bool(state.hole_skip))
            self.hole_box.setText("Hole-skip  (not needed at 32 Hz)" if not state.hole_skip
                                  else "Hole-skip  (already in, left as it is)")
        else:
            self.hole_box.setChecked(True)
            self.hole_box.setText(f"Hole-skip  ({hz} Hz version)")
        plan = P.hole_plan(state, hz)
        notes = []
        freeze_warning = (state.speed in (64, 125) and state.hole_skip is False
                          and not state.smart_resend)
        if state.smart_resend and hz != 32:
            # the Patches page says hole-skip is not needed there: no orange warning
            # (review 2026-12-15, 01-server 22)
            notes.append(RESEND_NOTE)
        elif freeze_warning:
            notes.append(f"Your server is on {state.speed} Hz without hole-skip: players can freeze "
                         "in place when a packet is lost.")
        if plan:
            notes.append(f"WolfRAT adds: {plan}.")
        elif hz != 32 and state.hole_skip and made_for is None:
            notes.append("Hole-skip is in with custom settings; WolfRAT leaves them alone.")
        if not P.speed_allowed(state, hz)[0]:
            notes.append(P.speed_allowed(state, hz)[1])
        if not notes:
            notes.append("Hole-skip stops players freezing in place when a packet is lost "
                         "(64 and 125 Hz need it; 32 Hz does not).")
        notes.append(sp.SPEED_SCOPE)              # 01-server 15: one branch of the game's rate
        self.speed_note.setText(" ".join(notes))
        self.speed_note.setStyleSheet(_WARN if freeze_warning else _NOTE)

    def _memory_toggled(self, mb: int, on: bool):
        if not on or self.state is None or self.state.laa or mb not in self.memory_btns:
            return
        if mb == 1024:
            self.laa_box.setChecked(True)
        self.laa_box.setEnabled(mb != 1024)

    def choice(self) -> P.Choice:
        memory = self.memory_group.checkedId()
        locked = self.state is not None and self.state.memory_locked
        return P.Choice(
            speed=self.speed_group.checkedId(),
            memory=None if memory not in P.MEMORY or locked else memory,
            laa=self.laa_box.isChecked(),
            fps_lock=self.fps_box.isChecked(),
            spawn=self.spawn_box.isChecked(),
            kill_list=self.kill_box.isChecked(),
            spectator=self.spectator_box.isChecked(),
            long_chat=self.chat_box.isChecked(),
            chat_colour=self.colour_box.isChecked(),
            keep_claymores=self.claymore_box.isChecked(),
            keep_at_mines=self.mine_box.isChecked(),
            revive_fall=self.revive_box.isChecked(),
            first_person=self.fp_box.isChecked(),
            revert_2gb=bool(self.state and self.state.old_2gb) and self.old_2gb_box.isChecked(),
        )

    # ------------------------------------------------------------------
    def build(self):
        if not self.path or self.state is None:
            return
        self._clear_result()
        try:
            self.result = P.build(self.path, self.choice(), self._live_for(self.path))
        except Exception as exc:                  # a PatchError, or a file that changed under us
            self.result = None
            text = str(exc) if isinstance(exc, P.PatchError) else \
                "WolfRAT could not build from this exe (a damaged or unusual file)."
            wire_log(f"[PATCHER] not built: {exc!r}")
            self.result_lbl.setText(f'<span style="color:#ff6050">{html.escape(text)}</span>')
            return
        result = self.result
        self._result_for = self.path
        wire_log(f"[PATCHER] built {result.exe_path or '(exe unchanged)'} "
                 f"{result.dll_path} changes: {', '.join(result.changed) or 'game.cfg only'}")
        built = [os.path.basename(p) for p in (result.exe_path, result.dll_path) if p]
        parts = []
        if built:
            parts.append(f'<b style="color:#40d040">Built {html.escape(" and ".join(built))}</b> '
                         f'<span style="color:{_TEXT}">in the server folder. Checked it: '
                         f'{html.escape(result.report.headline)}</span>')
        if result.changed:
            parts.append(f'<span style="color:{_TEXT}">Changes: '
                         f'{html.escape(", ".join(result.changed))}.</span>')
        steps = "".join(f"<li>{html.escape(step)}</li>" for step in result.steps)
        # nothing written = nothing to swap in, only game.cfg to set (01-server 24)
        heading = "To swap it in:" if result.built else "Nothing to build. To finish:"
        parts.append(f'<span style="color:{_TEXT}">{heading}</span>'
                     f'<ol style="color:{_TEXT}; margin-top:2px">{steps}</ol>')
        if result.steps_file:
            parts.append(f'<span style="color:{_TEXT}">These steps are also saved in '
                         f'{html.escape(os.path.basename(result.steps_file))} in the server folder.</span>')
        self.result_lbl.setText("<br>".join(parts))
        self.copy_btn.setVisible(True)
