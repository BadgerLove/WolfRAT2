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
"""
import pytest

from wolfrat import safe_store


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
