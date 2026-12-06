"""The Rescan Maps button on the Missions tab (Dale, 2026-12-06)."""

import pytest

from wolfrat import app as app_module
from wolfrat import map_rescan
from wolfrat.app import MissionsStore, MissionsTab
from wolfrat.runtime import DesktopRuntime


class FakeServer:
    def __init__(self):
        self.is_connected = True
        self.available_mission_entries = ()
        self.mission_entries = ()
        self.logs, self.refreshed = [], []

    def _log(self, message, *args, **kwargs):
        self.logs.append(message)

    def refresh_missions(self, quiet=False):
        self.refreshed.append("rotation")

    def refresh_available_maps(self):
        self.refreshed.append("available")

    def refresh_game_state(self):
        pass


@pytest.fixture
def tab(qtbot, tmp_path, monkeypatch):
    rt = DesktopRuntime.isolated(tmp_path / "data")
    server = FakeServer()
    tab = MissionsTab(server, MissionsStore(rt), rt)
    qtbot.addWidget(tab)
    tab.update_available_maps("0. AS-Old.bms (Old)\n1. TD-Other.npj (Other)\n")
    server.refreshed.clear()
    boxes = []
    monkeypatch.setattr(app_module.QMessageBox, "warning", lambda *args, **kwargs: boxes.append(args[2]))
    tab.boxes = boxes
    return tab


def test_the_button_rescans_the_connected_server_and_reads_both_lists_again(tab, qtbot, monkeypatch):
    calls = []

    def rescan(pid, data_dir, known):
        calls.append((pid, list(known)))
        return map_rescan.Result(old_count=2, new_count=3, added=["NEW-Map.bms"], added_total=1)

    monkeypatch.setattr(app_module.weather, "find_process_ids", lambda: [4242])
    monkeypatch.setattr(app_module.map_rescan, "rescan", rescan)
    tab.rescan_btn.click()
    qtbot.waitUntil(lambda: tab.rescan_btn.isEnabled() and bool(tab.server.refreshed), timeout=3000)
    assert calls == [(4242, ["AS-Old.bms", "TD-Other.npj"])]
    assert tab.server.refreshed == ["available", "rotation"]
    assert any("1 new: NEW-Map.bms" in line for line in tab.server.logs)
    assert tab.boxes == []


def test_a_refusal_is_shown_and_the_button_comes_back(tab, qtbot, monkeypatch):
    def rescan(pid, data_dir, known):
        raise map_rescan.MapRescanError("The server did not take the rescan.")

    monkeypatch.setattr(app_module.weather, "find_process_ids", lambda: [4242])
    monkeypatch.setattr(app_module.map_rescan, "rescan", rescan)
    tab.rescan_btn.click()
    qtbot.waitUntil(lambda: bool(tab.boxes), timeout=3000)
    assert tab.rescan_btn.isEnabled() and tab.server.refreshed == []
    assert tab.boxes == ["The server did not take the rescan."]


def test_a_crash_in_the_worker_never_leaves_the_button_dead(tab, qtbot, monkeypatch):
    monkeypatch.setattr(app_module.weather, "find_process_ids", lambda: [4242])
    monkeypatch.setattr(app_module.map_rescan, "rescan", lambda *a: 1 / 0)
    tab.rescan_btn.click()
    qtbot.waitUntil(lambda: bool(tab.boxes), timeout=3000)
    assert tab.rescan_btn.isEnabled() and "Rescan failed" in tab.boxes[0]


def test_wolfrat_on_another_pc_is_told_and_nothing_runs(tab, monkeypatch):
    monkeypatch.setattr(app_module.weather, "find_process_ids", lambda: [])
    monkeypatch.setattr(app_module.map_rescan, "rescan", lambda *a: pytest.fail("must not run"))
    tab.rescan_btn.click()
    assert tab.rescan_btn.isEnabled()
    assert any("server's own PC" in line for line in tab.server.logs)


def test_a_long_named_file_already_in_the_list_gets_a_warning_box(tab, qtbot, monkeypatch):
    long_name = "AS-SurgaMountainOverwatchTAC.npj"
    monkeypatch.setattr(app_module.weather, "find_process_ids", lambda: [4242])
    monkeypatch.setattr(app_module.map_rescan, "rescan",
                        lambda *a: map_rescan.Result(new_count=2, too_long=[long_name]))
    tab.rescan_btn.click()
    qtbot.waitUntil(lambda: bool(tab.boxes), timeout=3000)
    assert long_name in tab.boxes[0] and "31 characters" in tab.boxes[0]


def test_it_waits_while_a_map_list_is_being_loaded(tab, monkeypatch):
    monkeypatch.setattr(app_module.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(app_module.weather, "find_process_ids", lambda: pytest.fail("must not look"))
    tab._feed = {"label": "Load Preset", "done": 1, "total": 5}
    tab.rescan_btn.click()
    assert tab.rescan_btn.isEnabled()
