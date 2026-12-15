"""review-1215 tabs-players: the Stats, XP and ranks box.

- the best streak comes from the kill feed the panel reads on the Save player stats
  box's own server handle (Dale 2026-12-15);
- the Ranks window never drops a row it can't read (04-players fault 15).
"""

import pytest
from PyQt6.QtWidgets import QApplication, QTableWidgetItem

from tests.test_kill_feed_memory import FakeServer, at
from wolfrat.career_panel import CareerPanel, RanksDialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def panel(app, tmp_path):
    made = CareerPanel(str(tmp_path))
    yield made
    made.shutdown()


def test_best_streak_from_the_kill_feed_through_the_panel(panel):
    server = FakeServer()
    panel.memory_source = lambda: server.mem
    server.join(1, "Streaker", team=1)
    server.join(2, "Victim", team=1)
    server.join(3, "Other", team=1)
    panel.observe([], frozenset())                     # the feed's first look: where counting starts
    server.die(1, 2, at(10.0))
    panel.observe([], frozenset())
    server.spawn(2)
    server.die(1, 2, at(15.0))
    panel.observe([], frozenset())
    server.spawn(2)
    server.die(1, 3, at(20.0))
    panel.observe([], frozenset())
    assert panel.store.find("Streaker").best_streak == 3
    server.die(2, 1, at(25.0))                         # Streaker dies: the next run starts at 0
    server.spawn(1)
    server.die(1, 2, at(30.0))
    panel.observe([], frozenset())
    assert panel.store.find("Streaker").best_streak == 3


def test_no_server_handle_means_no_streak_and_no_error(panel):
    panel.memory_source = lambda: None
    panel.observe([], frozenset())
    assert panel.store.count() == 0


def _dialog(app, rows):
    dialog = RanksDialog([], None)
    dialog.table.setRowCount(0)
    for name, xp in rows:
        at = dialog.table.rowCount()
        dialog.table.insertRow(at)
        dialog.table.setItem(at, 0, QTableWidgetItem(name))
        dialog.table.setItem(at, 1, QTableWidgetItem(xp))
    return dialog


def test_ranks_window_reads_5k_and_spaces(app):
    dialog = _dialog(app, [("Maggot", "0"), ("Grunt", "5k"), ("Boss", "9 000"), ("Top", "1,500,000")])
    assert dialog.bad_rows() == []
    assert dialog.rows() == [("Maggot", 0), ("Grunt", 5000), ("Boss", 9000), ("Top", 1500000)]


def test_ranks_window_refuses_ok_on_a_row_it_cannot_read(app):
    dialog = _dialog(app, [("Maggot", "0"), ("Grunt", "lots"), ("", "")])
    dialog.accept()
    assert dialog.result() != dialog.DialogCode.Accepted
    assert dialog.bad_rows() == [1]
    assert "Row 2" in dialog.problem_lbl.text()
    dialog.table.item(1, 1).setText("500")
    dialog.accept()
    assert dialog.result() == dialog.DialogCode.Accepted
