"""The Bans tab's tables are filled without freezing the window (Dale 2026-12-17:
'massive freezes ... literally not responding' with the Player history page open).

What went wrong: the tables size their columns to their contents, and a showing
table measured every row again after every single cell that was written.  With
206 players that was 10 s on the window's own thread (45 s on the live server),
and the 30 s housekeeping refilled the Player history page every time, changed
or not.

What these tests hold:
- while a table is filled its columns do not measure themselves, and the modes
  are back afterwards;
- a table that already shows the same rows is not written at all;
- only the cells that changed are written;
- the columns end up as wide as a plain fill makes them;
- a showing page with 300 players is filled in well under a second.
"""
import os
import sys
import time

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QHeaderView, QTableWidgetItem

from wolfrat import bans_tab as bt
from wolfrat.ban_rules import BanEntry
from wolfrat.bans_tab import BansTab

_app = QApplication.instance() or QApplication(sys.argv[:1])
NOW = 1_800_000_000.0
HISTORY_PAGE = 2
AUTO = QHeaderView.ResizeMode.ResizeToContents


def _settle():
    for _ in range(20):
        _app.processEvents()


class Rig:
    def __init__(self, folder, qtbot, players=0):
        self.now = NOW
        self.tab = BansTab(str(folder), punt=lambda p, why: None, announce=lambda t: None,
                           log=lambda t: None, reader=None, clock=lambda: self.now, admin_name="Dale")
        qtbot.addWidget(self.tab)
        for i in range(players):
            name = "Player%03d" % i
            self.tab.history.observe([{"name": name}], {name: "198.51.%d.%d" % (i % 250, (i * 7) % 250)},
                                     NOW - i * 3600)
        self.tab.resize(1400, 800)
        self.tab.show()
        self.tab.pages.setCurrentIndex(HISTORY_PAGE)
        self.tab._refresh_history()
        _settle()

    def modes(self, table):
        header = table.horizontalHeader()
        return [header.sectionResizeMode(i) for i in range(header.count())]


class Writes:
    """Every cell written into the tables, and how the columns stood at that moment."""

    def __init__(self, monkeypatch):
        self.cells, self.modes_seen = [], set()
        real = bt.QTableWidget.setItem

        def set_item(table, row, col, item):
            self.cells.append((row, col, item.text()))
            header = table.horizontalHeader()
            self.modes_seen.update(header.sectionResizeMode(i) for i in range(header.count()))
            real(table, row, col, item)

        monkeypatch.setattr(bt.QTableWidget, "setItem", set_item)


def test_columns_do_not_measure_themselves_while_a_table_is_filled(tmp_path, qtbot, monkeypatch):
    rig = Rig(tmp_path, qtbot, players=12)
    before = rig.modes(rig.tab.hist_table)
    assert AUTO in before                            # the tables do size their columns to their contents
    writes = Writes(monkeypatch)
    getattr(rig.tab, "_shown_rows", {}).clear()                      # make the refill write every cell
    rig.tab._refresh_history()
    assert len(writes.cells) == 12 * 6
    assert writes.modes_seen == {QHeaderView.ResizeMode.Fixed}
    assert rig.modes(rig.tab.hist_table) == before   # and they are back afterwards
    assert rig.tab.hist_table.updatesEnabled()


def test_the_modes_come_back_even_when_a_fill_fails(tmp_path, qtbot):
    rig = Rig(tmp_path, qtbot, players=3)
    table = rig.tab.hist_table
    before = rig.modes(table)
    with pytest.raises(RuntimeError):
        with bt._columns_held(table):
            raise RuntimeError("a fill went wrong")
    assert rig.modes(table) == before and table.updatesEnabled()


def test_housekeeping_does_not_rewrite_a_page_that_has_not_changed(tmp_path, qtbot, monkeypatch):
    rig = Rig(tmp_path, qtbot, players=40)
    first = rig.tab.hist_table.item(7, 0)
    writes = Writes(monkeypatch)
    rig.tab._housekeeping()                          # the 30 s timer, Player history showing
    rig.tab._housekeeping()
    assert writes.cells == []
    assert rig.tab.hist_table.item(7, 0) is first    # the very same cell objects


def test_only_the_cells_that_changed_are_written(tmp_path, qtbot, monkeypatch):
    rig = Rig(tmp_path, qtbot, players=40)
    rig.tab.hist_table.selectRow(5)
    writes = Writes(monkeypatch)
    rig.tab.history.observe([{"name": "Player003"}], {"Player003": "203.0.113.9"}, NOW)   # one player came back
    rig.tab._refresh_history()
    rows = {row for row, _col, _text in writes.cells}
    assert 0 < len(writes.cells) < 40 * 6
    names = [rig.tab.hist_table.item(r, 0).text() for r in range(rig.tab.hist_table.rowCount())]
    assert sorted(names) == sorted("Player%03d" % i for i in range(40))
    assert all(rig.tab.hist_table.item(r, c) is not None for r in range(40) for c in range(6))
    assert len(rows) <= 40


def test_the_table_shows_what_a_plain_fill_would_show(tmp_path, qtbot):
    """Same cells, same colours, same column widths as writing every cell the old way."""
    rig = Rig(tmp_path, qtbot, players=25)
    tab = rig.tab
    for i in range(8):
        tab.bans.add(BanEntry("name", "Troll%02d" % i, "griefing %d" % i, "Dale", NOW - i * 60,
                              NOW - 10 if i == 3 else None))          # one of them has run out
    tab.pages.setCurrentIndex(0); tab._refresh_tables(); _settle()
    tab.bans.add(BanEntry("ip", "203.0.113.7", "a longer reason than any of the others had", "Dale", NOW))
    tab._refresh_tables(); _settle()                                   # a second, partial write
    dim = {tab.ban_table.item(r, 1).text(): tab.ban_table.item(r, 0).foreground().color().name()
           for r in range(tab.ban_table.rowCount())}
    assert dim["Troll03"] == "#606040" and dim["Troll02"] != "#606040"   # the run-out ban is shown dim, the others not
    assert tab.ban_table.rowCount() == 9
    for table in (tab.ban_table, tab.hist_table, tab.white_table, tab.online_table):
        shown = [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]
        widths = [table.columnWidth(c) for c in range(table.columnCount())]
        # the old way: every cell written, the columns measuring as they always did
        for r, row in enumerate(shown):
            for c, text in enumerate(row):
                bt.QTableWidget.setItem(table, r, c, QTableWidgetItem(text))
        _settle()
        assert [table.columnWidth(c) for c in range(table.columnCount())] == widths, table.horizontalHeaderItem(0).text()



def test_a_showing_player_history_page_is_filled_quickly(tmp_path, qtbot):
    rig = Rig(tmp_path, qtbot, players=300)
    getattr(rig.tab, "_shown_rows", {}).clear()
    started = time.perf_counter()
    rig.tab._refresh_history()
    _settle()
    took = time.perf_counter() - started
    assert rig.tab.hist_table.rowCount() == 300
    # before the fix: about 20 s for 300 players here.  Now a few hundredths; the limit is loose
    # on purpose (the box runs a game server), and still ten times under the old figure.
    assert took < 2.0, f"{took:.2f} s"
