"""The "Make moderators from the game" box on the Mods tab (!mod / !unmod).

Owns the settings file and the little bit of UI.  The tab gives it two ways
to act - ``announce(text)`` and ``flash() -> bool`` - and calls ``perform``
when somebody has just been given a rank (mod_grant.py has the rules).
"""

from __future__ import annotations

import json
import os
import random
import time
from typing import Callable, Iterable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout,
                             QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)

from wolfrat import manual_mode, safe_store, wire_text
from wolfrat.colour_codes import show_colour_codes
from wolfrat.mod_grant import (DEFAULT_LINE, DEFAULT_SAYINGS, MAX_SAYINGS, GrantConfig,
                               line_problem, pick_saying, render_line, saying_problem)
from wolfrat.mod_ranks import MODERATOR

SETTINGS_FILE = "wolfrat_mod_grant.json"
SAMPLE_NAME = "Badger"            # never a real moderator's name (as the entrance box)


class SayingsDialog(QDialog):
    """One saying per row; one is said after the announcement, picked at random."""

    def __init__(self, sayings: Iterable[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sayings for a new moderator")
        self.resize(640, 420)
        layout = QVBoxLayout(self)
        intro = QLabel("One saying per row. WolfRAT says one, picked at random, right after "
                       "the announcement. Leave it empty for no saying. "
                       "Colours: <cFF8000>text (they show on a server with the long chat patch; "
                       "a stock server gets the plain words).")
        intro.setTextFormat(Qt.TextFormat.PlainText)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.edit = QPlainTextEdit("\n".join(sayings))
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.edit.textChanged.connect(self._check)
        layout.addWidget(self.edit, 1)
        self.check_lbl = QLabel()
        self.check_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.check_lbl.setWordWrap(True)
        layout.addWidget(self.check_lbl)
        row = QHBoxLayout()
        defaults = QPushButton("Put the standard sayings back")
        defaults.clicked.connect(lambda: self.edit.setPlainText("\n".join(DEFAULT_SAYINGS)))
        row.addWidget(defaults)
        colours = QPushButton("Colours...")
        colours.setToolTip("The colour codes, ready to copy into a saying.")
        colours.clicked.connect(lambda: show_colour_codes(self))
        row.addWidget(colours)
        row.addStretch()
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._check()

    def sayings(self) -> list:
        rows = [" ".join(row.split()) for row in self.edit.toPlainText().splitlines()]
        return [row for row in rows if row][:MAX_SAYINGS]

    def _check(self):
        rows = self.edit.toPlainText().splitlines()
        problems = [f"Row {number}: {problem}" for number, row in enumerate(rows, 1)
                    for problem in [saying_problem(row) or wire_text.problem(row)] if problem]
        count = len([row for row in rows if row.strip()])
        if problems:
            self.check_lbl.setText("\n".join(problems[:4])
                                   + (f"\n...and {len(problems) - 4} more." if len(problems) > 4 else ""))
        elif count:
            self.check_lbl.setText(f"All {count} sayings fit in one chat message.")
        else:
            self.check_lbl.setText("No sayings: only the announcement is sent.")


class ModGrantPanel(QGroupBox):
    def __init__(self, settings_dir: str,
                 announce: Callable[[str], None],
                 flash: Callable[[], bool],
                 log: Optional[Callable[[str], None]] = None,
                 rng: Optional[random.Random] = None,
                 allowed_ranks: Optional[Callable[[], Iterable[str]]] = None,
                 parent=None):
        super().__init__("When somebody is made a moderator in game (!mod)", parent)
        # The ranks that may type !mod / !unmod (the Ranks page's tick-box).
        self._allowed_ranks = allowed_ranks or (lambda: ())
        self._path = os.path.join(str(settings_dir), SETTINGS_FILE)
        self._announce = announce
        self._flash = flash
        self._log = log or (lambda _text: None)
        self._rng = rng or random.Random()
        self._last_saying = None
        self._loading = True
        self.config = self._load()
        self._build()
        self._loading = False
        self._refresh_status()

    # ------------------------------------------------------------ settings
    _LABEL = "!mod settings (wolfrat_mod_grant.json)"

    def _load(self) -> GrantConfig:
        # safe_store (review-1215 17-core pattern 1).
        data = safe_store.load_data(self._path, label=self._LABEL)
        try:
            return GrantConfig.from_dict(data)
        except Exception:
            safe_store.report_value(self._LABEL, self._path, "The !mod settings could not be used; "
                                    "WolfRAT started with the defaults for them.")
            return GrantConfig.from_dict({})

    def _save(self):
        if not safe_store.save(self._path, self.config.to_dict(), label=self._LABEL):
            self._log("Could not save the !mod settings (the log says why).")

    # ------------------------------------------------------------------ UI
    def _build(self):
        cfg = self.config
        layout = QVBoxLayout(self)

        # No switch here: who may type !mod / !unmod is one tick-box per rank
        # on the Ranks page.  This line says which ranks have it now.
        self.who_lbl = QLabel()
        self.who_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.who_lbl.setWordWrap(True)
        self.who_lbl.setToolTip(
            "!mod Badger Moderator gives a player on the server a rank; !unmod Badger takes it away.\n"
            "Nobody can give a rank that has commands they don't have themselves.")
        layout.addWidget(self.who_lbl)

        self.announce_cb = QCheckBox("Announce a new moderator in chat")
        self.announce_cb.setChecked(cfg.announce)
        self.announce_cb.toggled.connect(self._changed)
        layout.addWidget(self.announce_cb)

        self.lightning_cb = QCheckBox("...after a crack of lightning")
        self.lightning_cb.setChecked(cfg.lightning)
        self.lightning_cb.setToolTip("Uses the lightning add-on from the Weather tab. Without it "
                                     "the announcement still goes out, just without the thunder.")
        self.lightning_cb.toggled.connect(self._changed)
        layout.addWidget(self.lightning_cb)

        row = QHBoxLayout()
        row.addWidget(QLabel("Line"))
        self.line_edit = QLineEdit(cfg.line)
        self.line_edit.setToolTip("{player} becomes the name, {rank} the rank they were given. "
                                  "Colour codes work here (the list is under Edit the sayings).")
        self.line_edit.setPlaceholderText(DEFAULT_LINE)
        self.line_edit.editingFinished.connect(self._changed)
        self.line_edit.textChanged.connect(lambda _text: self._show_line_problem())
        row.addWidget(self.line_edit, 1)
        layout.addLayout(row)
        self.line_lbl = QLabel()
        self.line_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.line_lbl.setWordWrap(True)
        layout.addWidget(self.line_lbl)

        row = QHBoxLayout()
        self.sayings_btn = QPushButton("Edit the sayings...")
        self.sayings_btn.setToolTip("One is said after the announcement, picked at random.")
        self.sayings_btn.clicked.connect(self._edit_sayings)
        row.addWidget(self.sayings_btn)
        self.try_btn = QPushButton("Try it now")
        self.try_btn.setToolTip(f"Sends the announcement (as {SAMPLE_NAME}, {MODERATOR}), a saying "
                                "and the lightning, right now. Nobody is given a rank.")
        self.try_btn.clicked.connect(self._try_now)
        row.addWidget(self.try_btn)
        layout.addLayout(row)

        self.status_lbl = QLabel()
        self.status_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)
        self._show_line_problem()

    def _show_line_problem(self):
        text = self.line_edit.text()
        problem = (line_problem(text) or wire_text.problem(text)) if text.strip() else None
        self.line_lbl.setText(problem or "")
        self.line_lbl.setVisible(bool(problem))

    def _changed(self, *_):
        if self._loading:
            return
        cfg = self.config
        cfg.announce = self.announce_cb.isChecked()
        cfg.lightning = self.lightning_cb.isChecked()
        cfg.line = " ".join(self.line_edit.text().split()) or DEFAULT_LINE
        self._save()
        self._refresh_status()

    def _edit_sayings(self):
        dialog = SayingsDialog(self.config.sayings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.config.sayings = dialog.sayings()
            self._save()
            self._refresh_status()

    def _try_now(self):
        with manual_mode.by_hand():          # the admin's click: works in Manual mode too
            self.perform(SAMPLE_NAME, MODERATOR, force=True)

    def refresh_status(self):
        """The ranks changed (a tick on the Ranks page, a rename): say who may
        type !mod now."""
        self._refresh_status()

    def _refresh_status(self, last: str = ""):
        cfg = self.config
        try:
            ranks = [str(name) for name in self._allowed_ranks()]
        except Exception:                             # the label is never worth a crash
            ranks = []
        if ranks:
            self.who_lbl.setText("!mod and !unmod can be typed by: " + ", ".join(ranks)
                                 + ". Change it with the tick-box '!mod / !unmod' on the "
                                 "Ranks page above.")
        else:
            self.who_lbl.setText("No rank may type !mod or !unmod yet. To allow it, pick a rank "
                                 "on the Ranks page above and tick '!mod / !unmod'.")
        if not cfg.announce:
            text = "A new moderator gets one short chat line."
        else:
            sayings = len(cfg.sayings)
            text = (f"Announced {'with' if cfg.lightning else 'without'} lightning, "
                    + (f"then one of {sayings} saying{'s' if sayings != 1 else ''}."
                       if sayings else "no saying after it."))
        if last:
            text += f"\nLast: {last}"
        self.status_lbl.setText(text)

    # -------------------------------------------------------------- action
    def perform(self, player: str, rank: str, force: bool = False) -> bool:
        """A player was just given a rank: the lightning, then the announcement,
        then a saying.  False when the announcement is switched off (the tab
        then says one plain line itself).  ``force``: "Try it now"."""
        cfg = self.config
        if not cfg.announce and not force:
            return False
        stamp = time.strftime("%H:%M:%S")
        thunder = ""
        if cfg.lightning:
            try:
                fired = bool(self._flash())
            except Exception as exc:                  # a fanfare never breaks the command
                self._log(f"New moderator lightning failed: {exc}")
                fired = False
            thunder = " + lightning" if fired else " (no lightning - it is not ready on this map)"
        message = render_line(cfg.line, player, rank)
        saying = pick_saying(cfg.sayings, self._rng, self._last_saying)
        try:
            self._announce(message)
            if saying:
                self._announce(saying)
                self._last_saying = saying
        except Exception as exc:
            self._log(f"New moderator announcement for {player} could not be sent: {exc}")
            self._refresh_status(f"{stamp} {player} - could not send the announcement")
            return True
        self._log(f"New moderator: {message}" + (f" / {saying}" if saying else "") + thunder)
        self._refresh_status(f"{stamp} {player} ({rank}) - announced{thunder}")
        return True
