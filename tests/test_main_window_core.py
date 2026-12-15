"""MainWindow core fixes (review 2026-12-15, 17-core pattern 4 and faults 22, 23).

The window is built on an isolated data folder and never started: nothing
connects and no server is looked for. pytest-qt fails a test when a slot
raises, which is exactly the path that used to give the crash box.
"""

import time

import pytest
from PyQt6.QtWidgets import QMessageBox, QPushButton

from wolfrat import map_rescan
from wolfrat.runtime import DesktopRuntime


@pytest.fixture
def window(qapp, qtbot, tmp_path):
    from wolfrat.app import MainWindow
    win = MainWindow(DesktopRuntime.isolated(tmp_path))
    win.show()
    yield win
    win.shutdown()
    win.deleteLater()


def _buttons(widget, text):
    return [b for b in widget.findChildren(QPushButton) if b.text() == text]


def _not_connected_shown(window):
    return "Not connected" in window.feedback_label.text()


def test_every_refresh_while_disconnected_says_not_connected(window, qtbot):
    assert not window.server.is_connected
    clicks = [
        *_buttons(window.players_tab, "Refresh"),                 # 04 #7
        *_buttons(window.missions_tab, "Refresh"),                # 05 A8: maps + rotation
        *_buttons(window.weapons_tab, "Update List from Server"), # 07 A5
    ]
    assert len(clicks) == 4
    window.server_tab.refresh_btn.setEnabled(True)               # race: enabled, link just dropped
    clicks.append(window.server_tab.refresh_btn)
    for button in clicks:
        window.feedback_label.setText("")
        button.click()
        assert _not_connected_shown(window), button.text()
    window.feedback_label.setText("")
    window.settings_tab._do_refresh()
    assert _not_connected_shown(window)


def test_rows_without_identity_while_disconnected_never_raise(window, monkeypatch):
    tab = window.missions_tab
    monkeypatch.setattr(tab, "_rotation_maps", [{"file": "a.bms"}])
    monkeypatch.setattr(tab, "_mission_entry_at", lambda _row: None)
    tab._switch_to_map(0)
    tab._set_next_mission(0)
    tab._remove_from_rotation_at(0)


def test_a_rescan_ending_after_the_link_dropped_still_shows_its_warning(window, monkeypatch):
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warned.append(a[2])))
    window.missions_tab._rescan_finished(map_rescan.Result(too_long=["x" * 40 + ".bms"]))
    assert warned and "Do not add" in warned[0]


def test_close_asks_while_a_map_list_is_going_on(window, monkeypatch):
    window.missions_tab._feed = {"label": "Load Preset", "done": 3, "total": 10}
    answers = [QMessageBox.StandardButton.No]
    asked = []

    def question(*args, **_kwargs):
        asked.append(args[2])
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    window.close()
    assert asked and "3 of 10 done" in asked[0]
    assert window.isVisible() and not window._shutdown          # No: stays open
    answers.append(QMessageBox.StandardButton.Yes)
    window.close()
    assert window._shutdown                                     # Yes: closes


def test_close_asks_while_map_weapons_are_being_set(window, monkeypatch):
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.Yes))
    window.map_weapons.applying = "Rock Island"
    window.close()
    assert asked and "Rock Island" in asked[0]


def test_close_does_not_ask_when_idle_or_for_an_update(window, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: pytest.fail("asked")))
    window._closing_for_update = True
    window.missions_tab._feed = {"label": "Load Preset", "done": 1, "total": 2}
    window.close()
    assert window._shutdown


def test_shutdown_hides_first_and_stops_the_map_weapons_keeper(window):
    keeper = window.map_weapons
    window.shutdown()
    assert not window.isVisible()
    assert keeper._closed


def test_telemetry_stop_waits_half_a_second_at_most(tmp_path, monkeypatch):
    import threading
    from wolfrat import bstats
    release = threading.Event()
    monkeypatch.setattr(bstats, "_ping", lambda _kind: release.wait(5))
    bstats.bstats_start("wolfrat", "test", data_dir=tmp_path)
    try:
        started = time.monotonic()
        with pytest.raises(RuntimeError):
            bstats.bstats_stop(join_timeout=0.5)
        assert time.monotonic() - started < 1.5
    finally:
        release.set()
        bstats.bstats_stop()


def test_bstats_goes_over_https_with_its_own_user_agent():
    from wolfrat import bstats
    assert bstats.BSTATS_URL == "https://fmj-squad.com/bstats/ping"
    assert bstats.USER_AGENT == "FMJ-BStats/1.0"
