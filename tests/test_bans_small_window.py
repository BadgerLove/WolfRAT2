"""The Bans tab's five pages in the REAL main window, in the program's own dark
look, at the window's default size (1000x720) and its minimum (960x650)
(Dale 2026-12-17: the pages did not fit a small window in the real look).

Each page must show whole: no page scroll bar, every control inside what the
page is given, each box at least its own minimum, and every table keeps a
whole row while scrolling inside itself.  Dale's 2026-09-22 complaint, "the
buttons under the table scrolled out of sight", is one of the things this
catches.

Fonts: the offscreen test platform has NO fonts.  Every character is drawn as
a box one font-size wide, so text comes out about twice as wide as Windows'
Segoe UI and a little shorter (2026-12-17: the Ban list page 1525 px wide
offscreen, 830 px with Segoe UI).  So:
- test_pages_fit_the_real_window_offscreen_font runs everywhere and checks
  height only (widths in that font are not what anyone sees);
- test_pages_fit_the_real_window_windows_font loads Windows' own UI font from
  the Windows font folder for itself (taken out again afterwards) and checks
  width and height; it is skipped where the font file is not there.
"""
import os

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel,  # noqa: E402
                             QLineEdit, QTableWidget)

from wolfrat.runtime import DesktopRuntime  # noqa: E402

PAGES = ["Ban list", "Whitelist", "Player history", "Connection checks", "Idle kick"]
SIZES = [(1000, 720), (960, 650)]          # MainWindow: resize(1000, 720), setMinimumSize(960, 650)
SEGOE = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name)
         for name in ("segoeui.ttf", "segoeuib.ttf")]

# Pages that still do not fit, and why.  Strict: a page that starts fitting
# fails the test until its line is taken out.
# The Ban list at the 960x650 minimum is 28 px short with Segoe UI (15 px
# offscreen) with both tables down to one row: the rest needs Dale's choice
# (2026-12-17 report: help and status lines sharing a row, the players on a
# page of their own, or a taller window minimum).
STILL_SCROLLS = {("Ban list", (960, 650))}


def _settle(app):
    for _ in range(15):
        app.processEvents()


def _problems(app, bans, size, check_width):
    """Everything on every page the user would not see whole, as text."""
    found = {}
    for index in range(bans.pages.count()):
        bans.pages.setCurrentIndex(index); _settle(app)
        name = bans.pages.tabText(index)
        scroll = bans.pages.widget(index)
        page, viewport = scroll.widget(), scroll.viewport()
        room = viewport.size()
        need = page.minimumSizeHint()
        need_h = need.height()
        if page.layout().hasHeightForWidth():
            need_h = max(need_h, page.heightForWidth(room.width()))
        wrong = []
        if scroll.verticalScrollBar().maximum() > 0 or need_h > room.height():
            wrong.append(f"needs {need_h} px of height, gets {room.height()}")
        if check_width and (scroll.horizontalScrollBar().maximum() > 0 or need.width() > room.width()):
            wrong.append(f"needs {need.width()} px of width, gets {room.width()}")
        for box in page.findChildren(QGroupBox):
            if box.height() < box.minimumSizeHint().height():
                wrong.append(f"box {box.title()!r} squashed: {box.height()} < {box.minimumSizeHint().height()}")
        seen = viewport.rect()
        for widget in page.findChildren((QAbstractButton, QLineEdit, QComboBox, QLabel, QTableWidget)):
            if not widget.isVisibleTo(page):
                continue
            where = widget.rect().translated(widget.mapTo(viewport, widget.rect().topLeft()))
            if not check_width:                 # top to bottom only
                where.setLeft(seen.left()); where.setRight(seen.right())
            if not seen.contains(where):
                text = getattr(widget, "text", None)
                wrong.append(f"{type(widget).__name__} {text() if callable(text) else ''!r} not in view")
        for table in page.findChildren(QTableWidget):
            if table.viewport().height() < table.verticalHeader().defaultSectionSize():
                wrong.append(f"table {table.horizontalHeaderItem(0).text()!r} shows no whole row")
        if wrong:
            found[(name, size)] = wrong
    return found


def _check_real_window(qapp, qtbot, tmp_path, check_width, family=None):
    from PyQt6.QtGui import QFontInfo
    from wolfrat.app import DARK_STYLE, start_desktop
    window = start_desktop(qapp, DesktopRuntime.isolated(tmp_path))   # puts DARK_STYLE on the app
    qtbot.addWidget(window)
    try:
        assert qapp.styleSheet() == DARK_STYLE
        bans = window.bans_tab
        window.tabs.setCurrentWidget(bans)
        if family is not None:                  # the check really runs in that font
            assert QFontInfo(bans.remove_btn.font()).family() == family
        assert [bans.pages.tabText(i) for i in range(bans.pages.count())] == PAGES
        found = {}
        for size in SIZES:
            window.resize(*size); _settle(qapp)
            assert (window.width(), window.height()) == size
            found.update(_problems(qapp, bans, size, check_width))
        report = "\n".join(f"{page} at {w}x{h}: " + "; ".join(why)
                           for (page, (w, h)), why in sorted(found.items()))
        assert set(found) == STILL_SCROLLS, report or "every page fits: take the line out of STILL_SCROLLS"
    finally:
        window.shutdown()
        window.close()


def test_pages_fit_the_real_window_offscreen_font(qapp, qtbot, tmp_path):
    _check_real_window(qapp, qtbot, tmp_path, check_width=False)


@pytest.mark.skipif(not all(os.path.exists(p) for p in SEGOE), reason="Windows' Segoe UI font file is not here")
def test_pages_fit_the_real_window_windows_font(qapp, qtbot, tmp_path):
    from PyQt6.QtGui import QFontDatabase
    ids = [QFontDatabase.addApplicationFont(p) for p in SEGOE]
    try:
        assert all(i >= 0 for i in ids)
        _check_real_window(qapp, qtbot, tmp_path, check_width=True, family="Segoe UI")
    finally:
        for i in ids:
            if i >= 0:
                QFontDatabase.removeApplicationFont(i)
