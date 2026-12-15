"""Shared test set-up.

Ban / Kick / Punt / Kill / Zero Score ask the owner a yes / no question first
(review 2026-12-15 pattern 12, ``wolfrat.table_selection.confirm``).  A real
question box would wait for a click for ever in an offscreen test, so every
test gets a stand-in that answers yes and writes the question down
(``table_selection.ASKED``).  A test that wants "no" sets ``ANSWER = False``.
"""
import pytest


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
