"""One bad page must never stop WolfRAT opening (review 2026-12-15, 17-core
pattern 2).

Before, every page and panel in the main window was built with no guard: one
damaged settings file (or any other error) in ONE page gave the crash box at
every start and the window never opened (11 of 14 damaged-file cases in the
review). Now each page is built through ``build()``:

* it works: the real page, as before;
* it raises: the error goes in ``wolfrat_crash.log`` and the wire log, and a
  ``BrokenPage`` takes its place. The tab says, in plain words, that this page
  could not load and why, which settings file it reads, and that the rest of
  WolfRAT works. One notice after the window opens lists every such page.

The main window wires about 150 lines into its pages after they are built
(signals, callbacks, attributes). A broken page answers every one of them with
a harmless ``StandIn`` (callable, ``connect``/``emit`` do nothing, false,
empty, 0), so none of those lines has to change and none can stop the window
opening either.
"""

from __future__ import annotations

import sys
import traceback

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)


class StandIn:
    """Answers anything harmlessly: what a broken page hands to the wiring."""

    __slots__ = ("_label",)

    def __init__(self, label: str = "") -> None:
        object.__setattr__(self, "_label", label)

    # calls, attributes, items
    def __call__(self, *_args, **_kwargs):
        return StandIn(self._label)

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return StandIn(self._label)

    def __setattr__(self, _name, _value):
        pass

    def __getitem__(self, _key):
        return StandIn(self._label)

    def __setitem__(self, _key, _value):
        pass

    # signals: connect / disconnect / emit come through __getattr__ and do nothing
    # tests, containers, numbers
    def __bool__(self):
        return False

    def __len__(self):
        return 0

    def __iter__(self):
        return iter(())

    def __contains__(self, _item):
        return False

    def __int__(self):
        return 0

    def __index__(self):
        return 0

    def __float__(self):
        return 0.0

    def __str__(self):
        return ""

    def __repr__(self):
        return f"<StandIn for broken {self._label or 'page'}>"

    def __eq__(self, other):
        return isinstance(other, StandIn)

    def __hash__(self):
        return 0

    def __add__(self, _other):
        return 0

    __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __add__

    def __lt__(self, _other):
        return False

    __le__ = __gt__ = __ge__ = __lt__

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def reason_of(error: BaseException) -> str:
    text = str(error).strip().splitlines()[0] if str(error).strip() else ""
    if "StandIn" in text:
        return ("it needs another part of WolfRAT that could not load "
                "(see the other pages listed)")
    name = type(error).__name__
    text = f"{name}: {text}" if text else name
    return text if len(text) <= 240 else text[:237] + "..."


class BrokenPage(QWidget):
    """Sits where a page that could not be built would be."""

    def __init__(self, label: str, error: BaseException, files=(), details: str = "",
                 folder: str = "", note: str = "") -> None:
        super().__init__()
        object.__setattr__(self, "_admin_futures", None)   # a real dispatcher can still be made on it
        self.page_label = label
        self.error = error
        self.reason = reason_of(error)
        self.files = tuple(files or ())
        self.details = details
        self.is_broken_page = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        title = QLabel(f"This page could not load: {label}")
        title.setStyleSheet("font-size: 13pt; font-weight: bold; color: #ff9040;")
        title.setWordWrap(True)
        layout.addWidget(title)
        body = QLabel(self.text(folder, note))
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet("font-size: 10pt; color: #e8c840;")
        layout.addWidget(body)
        row = QHBoxLayout()
        copy = QPushButton("Copy details")
        copy.setToolTip("Copies the error's details, to send to BadgerLove (FMJ Squad)")
        copy.clicked.connect(self._copy_details)
        row.addWidget(copy)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)

    def text(self, folder: str = "", note: str = "") -> str:
        lines = [f"Reason: {self.reason}", ""]
        if self.files:
            names = ", ".join(self.files)
            lines.append(
                f"This page reads {names}. If that file was damaged (a crash or power cut "
                "while it was being saved, or an edit by hand), rename or remove it "
                "and restart WolfRAT: the page then starts with its defaults.")
            if folder:
                lines.append(f"The file is in: {folder}")
            lines.append("")
        if note:
            lines += [note, ""]
        lines.append("The rest of WolfRAT opened and works. The details are in "
                     "wolfrat_crash.log in WolfRAT's folder.")
        return "\n".join(lines)

    def _copy_details(self) -> None:
        try:
            QApplication.clipboard().setText(
                f"{self.page_label}: {self.reason}\n\n{self.details}")
        except Exception:
            pass

    def __getattr__(self, name):
        # Only for names the page would have had: QWidget's own are found first.
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return StandIn(self.page_label)


class Broken:
    """A non-widget part (a store, a helper) that could not be built."""

    def __init__(self, label: str, error: BaseException) -> None:
        self.page_label = label
        self.error = error
        self.reason = reason_of(error)
        self.is_broken_page = True

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return StandIn(self.page_label)

    def __bool__(self):
        return False


def is_broken(obj) -> bool:
    return isinstance(obj, (BrokenPage, Broken, StandIn))


def build(label: str, make, *, files=(), widget: bool = True, broken: list,
          reporter=None, folder: str = "", note: str = "", log=None):
    """``make()``, or a broken stand-in (logged, added to ``broken``) when it raises."""
    try:
        return make()
    except Exception as error:   # noqa: BLE001 - any cause, known or not, must not stop the window
        details = traceback.format_exc()
        if reporter is not None:
            try:
                reporter.write(type(error), error, error.__traceback__,
                               where=f"building the {label} page")
            except Exception:
                pass
        if log is not None:
            try:
                log(f"[PAGES] {label} could not be built: {reason_of(error)}")
            except Exception:
                pass
        else:
            try:
                print(f"[PAGES] {label} could not be built:\n{details}", file=sys.stderr)
            except Exception:
                pass
        if widget:
            part = BrokenPage(label, error, files, details, folder, note)
        else:
            part = Broken(label, error)
        broken.append((label, reason_of(error), tuple(files or ()), note))
        return part


# What a broken page takes down with it (the notice says so).
DEPENDS = {
    "Mods": "Weather, ban and rank-up lines are sent through the Mods page, so they "
            "will not go out until it loads again.",
    "Weather/Wildlife": "The server-memory features (server link, live patches, lag comp, "
                        "keep stats, scoreboard time, rank sounds, private lines) work "
                        "through this page, so they are off until it loads again.",
    "Server": "Connecting needs the Server page: WolfRAT cannot connect until it loads again.",
}
