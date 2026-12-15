"""Shared test set-up.

1. Ban / Kick / Punt / Kill / Zero Score ask the owner a yes / no question first
   (review 2026-12-15 pattern 12, ``wolfrat.table_selection.confirm``).  A real
   question box would wait for a click for ever in an offscreen test, so every
   test gets a stand-in that answers yes and writes the question down
   (``table_selection.ASKED``).  A test that wants "no" sets ``ANSWER = False``.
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
