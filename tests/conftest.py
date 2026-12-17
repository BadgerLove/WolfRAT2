"""Shared test set-up.

1. A few table actions still ask the owner a yes / no question first
   (``wolfrat.table_selection.confirm``: Clear log, a wide IP range).  Player
   actions (Kick / Ban / Kill / Zero Score / Warn / Swap) no longer ask (Dale
   2026-12-16).  A real question box would wait for a click for ever in an
   offscreen test, so every test gets a stand-in that answers yes and writes the
   question down (``table_selection.ASKED``).  A test that wants "no" sets
   ``ANSWER = False``.
2. safe_store keeps per-run state (which files failed to load, whether the owner
   has been shown the message); every test starts from a fresh run so one test's
   damaged file never holds another test's saves (review-1215 17-core pattern 1).
0. Offscreen Qt for the whole run, set here because this file is imported before
   any test module.  The QApplication is made once, at collection, by the first
   module that makes one (test_announce_lines.py does, without asking for
   offscreen); a later module's own ``setdefault("QT_QPA_PLATFORM", "offscreen")``
   comes too late.  Started without the variable, the whole run was on the real
   Windows platform (Segoe UI fonts) and the Bans tab's
   test_pages_scroll_instead_of_squashing failed 484 > 460 while passing alone
   (2026-12-17).  A run that sets QT_QPA_PLATFORM itself keeps its choice.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from wolfrat import safe_store  # noqa: E402


@pytest.fixture(autouse=True)
def _answer_action_questions(monkeypatch):
    try:
        from wolfrat import table_selection
    except Exception:                 # PyQt6 missing: nothing asks
        yield
        return
    asked = []

    def confirm(parent, title, question):
        asked.append((title, question))
        return table_selection.ANSWER

    monkeypatch.setattr(table_selection, "confirm", confirm)
    monkeypatch.setattr(table_selection, "ASKED", asked, raising=False)
    monkeypatch.setattr(table_selection, "ANSWER", True, raising=False)
    yield


@pytest.fixture(autouse=True)
def _fresh_safe_store():
    safe_store.reset()
    yield
    safe_store.reset()


@pytest.fixture(autouse=True)
def _app_style_sheet_put_back():
    """4. The QApplication is one for the whole run, so a style sheet set on it
    stays for every later test.  ``start_desktop`` (test_desktop_runtime,
    test_page_guard ...) and test_now_playing_tab's ``make_tab`` put the
    program's DARK_STYLE on it and never take it off; the dark look's taller
    buttons and headers then changed later layout tests (the Bans tab's
    test_pages_scroll_instead_of_squashing: Ban list 501 px against 449 after
    start_desktop, 433 px without it - 2026-12-17).  Each test gets the app's
    style sheet back as it found it; a test that wants the dark look sets it
    itself."""
    def app():
        try:
            from PyQt6.QtWidgets import QApplication
        except Exception:             # PyQt6 missing: no app, nothing to put back
            return None
        return QApplication.instance()

    before = app()
    sheet = before.styleSheet() if before is not None else ""
    yield
    after = app()
    if after is not None and after.styleSheet() != sheet:
        after.setStyleSheet(sheet)


@pytest.fixture(autouse=True)
def _no_link_timers_left():
    """3. A ServerManager a test connected starts its poll and its stale-link
    watchdog (threading.Timer, every 5 s).  Left running they fire inside a
    later test - one that swaps protocol's clock, say (test_wire_log) - so
    every such timer a test leaves behind is stopped when it ends
    (review-1215 second review)."""
    import threading
    yield
    for thread in threading.enumerate():
        if not isinstance(thread, threading.Timer):
            continue
        function = thread.function
        owner = getattr(function, "__self__", None)
        name = getattr(function, "__qualname__", "")
        if name.endswith("ServerManager._stale_watchdog_tick") or "ServerManager._schedule_poll" in name:
            if owner is not None and hasattr(owner, "stop_polling"):
                try:
                    owner.stop_polling()
                except Exception:
                    pass
            thread.cancel()
