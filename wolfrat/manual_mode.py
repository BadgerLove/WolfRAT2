"""Manual mode: this WolfRAT only does what its admin clicks.

Two WolfRATs on one server both answer the same chat commands, both welcome
the same player and both announce the same spree, because each one works from
the same player list and the same chat.  The admin protocol has no way for
one to see the other, so the admin tells us: a WolfRAT that connects from
another PC asks once per server whether another WolfRAT already looks after
it.  If so this one goes into Manual mode - it still shows chat, players,
logs and the map list, and every button still works, but nothing is sent to
the server unless the admin asked for it.

Three states:

``FULL``       everything works as it always has.
``MANUAL``     the automatic features are off.
``UNDECIDED``  connected from another PC and the admin has not answered yet:
               treated as Manual, so nothing fires while the question is on
               screen (or if it is closed without an answer).

The saved ticks on every tab are left alone; the automatic features look at
``quiet()`` before they act, so going back to Full brings everything back as
it was set up.

The answer is kept per server (``host:port``) in ``wolfrat_manual_mode.json``
next to the other WolfRAT settings.  Nothing is sent anywhere.
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
from typing import Callable, Optional

from wolfrat import safe_store

FULL, MANUAL, UNDECIDED = "full", "manual", "undecided"
_SAVED = (FULL, MANUAL)

NAME = "Manual mode"


_THIS_PC = {"localhost", "::1", "[::1]"}


def _host(host) -> str:
    """'localhost' and '127.0.0.1' are the same server (06-settings M7)."""
    host = str(host or '').strip().lower()
    return "127.0.0.1" if host in _THIS_PC else host


def server_key(host: str, port) -> str:
    return f"{_host(host)}:{port}"


class ManualMode:
    """Which mode this WolfRAT is in for the server it is connected to."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._path: Optional[str] = None
        self._choices: dict = {}
        self._key = ""
        self._mode = FULL
        self._noted: set = set()
        self._listeners: list = []
        self._log: Optional[Callable[[str], None]] = None

    # ---- set-up -------------------------------------------------------------
    def configure(self, path, log: Optional[Callable[[str], None]] = None) -> None:
        """Where the answers are kept, and where 'skipped' lines are written."""
        with self._lock:
            self._path = str(path) if path else None
            self._log = log
            self._choices = self._read()

    def reset(self) -> None:
        """Back to a WolfRAT that has never connected (tests)."""
        with self._lock:
            self._path, self._log = None, None
            self._choices, self._key, self._mode = {}, "", FULL
            self._noted = set()
            self._listeners = []

    _LABEL = "Manual mode answers (wolfrat_manual_mode.json)"

    @staticmethod
    def _clean(servers) -> dict:
        """{server: answer}; 'Full' typed by hand counts as 'full'."""
        if not isinstance(servers, dict):
            return {}
        out = {}
        for k, v in servers.items():
            v = v.lower() if isinstance(v, str) else v
            if v in _SAVED:
                host, sep, port = str(k).rpartition(":")
                out[server_key(host, port) if sep else str(k)] = v
        return out

    def _read(self) -> dict:
        # safe_store (review-1215 06-settings M7, 17-core pattern 1): a damaged
        # file is kept aside and the owner told; a capital letter is accepted.
        if not self._path:
            return {}
        data = safe_store.load_data(self._path, label=self._LABEL)
        return self._clean(data.get("servers"))

    def _write(self) -> None:
        if not self._path:
            return

        def merge(base, disk, ours):
            # Two WolfRATs on one folder: each keeps the other's answers.
            return {"servers": safe_store.merge3((base or {}).get("servers") or {},
                                                  self._clean((disk or {}).get("servers")),
                                                  ours["servers"])}

        def adopt(merged):
            self._choices = self._clean(merged.get("servers"))

        # A failed write: the mode still holds for this session (logged by safe_store).
        safe_store.save(self._path, {"servers": dict(self._choices)}, label=self._LABEL,
                        merge=merge, adopt=adopt)

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def _changed(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                pass

    # ---- the connection -----------------------------------------------------
    def begin_connect(self, host: str, port, *, can_ask: bool = True) -> None:
        """A connection to ``host:port`` is about to start.

        Called BEFORE the socket opens: the server's first player list and
        chat arrive the moment it does, and nothing may act on them until we
        know the mode.  A saved answer applies at once.  With none, the mode
        is UNDECIDED (quiet) until ``resolve`` - unless WolfRAT cannot ask at
        all (``can_ask`` False: tests, smoke run), where it stays FULL.
        """
        with self._lock:
            key = server_key(host, port)
            same_server = key == self._key
            self._key = key
            saved = self._choices.get(key)
            if saved in _SAVED:
                self._mode = saved
            elif not can_ask:
                self._mode = FULL
            elif same_server and self._mode in _SAVED:
                pass                  # a reconnect to a local server: keep Full
            else:
                self._mode = UNDECIDED
            self._noted = set()
        self._changed()

    def resolve(self, server_on_this_pc: bool) -> bool:
        """Connected.  True when the admin has to be asked.

        A server on this PC needs no question: this WolfRAT is the local one.
        """
        ask = False
        with self._lock:
            if self._mode == UNDECIDED:
                if server_on_this_pc:
                    self._mode = FULL
                else:
                    ask = True
        self._changed()
        return ask

    def choose(self, mode: str) -> None:
        """The admin's answer (the question, or the switch on the Server tab)."""
        if mode not in _SAVED:
            raise ValueError(f"unknown mode {mode!r}")
        with self._lock:
            self._mode = mode
            self._noted = set()
            if self._key:
                self._choices[self._key] = mode
                self._write()
        self._changed()

    # ---- what the features ask ------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def key(self) -> str:
        return self._key

    def saved(self) -> Optional[str]:
        return self._choices.get(self._key)

    def quiet(self) -> bool:
        """True while automatic features must not act."""
        return self._mode != FULL

    def skip(self, feature: str) -> bool:
        """``quiet()``, and one console line per feature per connection saying
        it was held back, so an admin can see why nothing happened."""
        if self._mode == FULL:
            return False
        note = None
        with self._lock:
            if feature not in self._noted:
                self._noted.add(feature)
                note = feature
        if note and self._log is not None:
            why = ("waiting for your answer" if self._mode == UNDECIDED
                   else "this WolfRAT is in Manual mode")
            try:
                self._log(f"[MANUAL MODE] {note}: not done, {why}.")
            except Exception:
                pass
        return True

    def describe(self) -> str:
        """One line for the status bar and the Server tab."""
        if self._mode == MANUAL:
            return "Manual mode - automatic features are off on this server"
        if self._mode == UNDECIDED:
            return "Waiting for your answer - automatic features are paused"
        return "Full - automatic features work as normal"


state = ManualMode()


def quiet() -> bool:
    return state.quiet()


def skip(feature: str) -> bool:
    return state.skip(feature)


# ---- the send-layer backstop (review 2026-12-15, 17-core pattern 6) ---------------
# Each feature still asks quiet() / skip() itself.  On top of that, the one
# send helper (app.say_public) and submit_admin(automatic=True) refuse an
# automatic line or action while quiet, so a feature whose own check is
# missing is held and logged instead of doubling up with the other WolfRAT.
# What the admin does by hand (a button, the phone, "Try it now", Start Vote)
# runs inside by_hand() and is never held.
#
# NOT held, on purpose (Dale 2026-12-15, vault Systems/Manual Mode.md "Not
# covered"): the memory features listed there (weather, sky, lag
# compensation, live patches and the rest of that list).  Their
# callers pass exempt=True.

_hand = threading.local()


@contextlib.contextmanager
def by_hand():
    """Everything sent inside this block is the admin's own doing."""
    _hand.depth = getattr(_hand, "depth", 0) + 1
    try:
        yield
    finally:
        _hand.depth -= 1


def acting_by_hand() -> bool:
    return getattr(_hand, "depth", 0) > 0


def held(feature: str, *, by_hand: bool = False, exempt: bool = False) -> bool:
    """The backstop: True (and one log line per feature per connection) when an
    automatic line / action must not go out now.  ``by_hand``: the admin asked
    for it; ``exempt``: one of the five features Manual mode leaves alone."""
    if by_hand or exempt or acting_by_hand():
        return False
    return state.skip(feature or "Automatic action")
