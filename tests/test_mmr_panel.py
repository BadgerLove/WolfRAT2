"""The Match records box in the Players tab: real widgets, a stand-in collector."""
import json
import os
import sys

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication

from wolfrat.mmr_panel import SETTINGS_FILE, MatchRecordsPanel

_app = QApplication.instance() or QApplication(sys.argv[:1])


class FakeCollector:
    def __init__(self):
        self.enabled = True
        self.status = "Collecting: round on AS-Test.npj, 4 playing. 12 rounds kept so far."
        self.started = self.stopped = 0

    def rating_text(self, name):
        return "1086" if name == "Alice" else None

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


def panel_in(folder):
    collector = FakeCollector()
    return MatchRecordsPanel(str(folder), collector=collector), collector


def test_on_by_default_and_shows_what_the_collector_says(tmp_path):
    panel, collector = panel_in(tmp_path)

    assert collector.enabled and panel.keep_box.isChecked()
    assert panel.status_lbl.text() == collector.status

    collector.status = "Not collecting: Not connected to a game server yet."
    panel.refresh_status()
    assert panel.status_lbl.text() == collector.status


def test_the_status_says_how_many_players_are_rated(tmp_path):
    from wolfrat.mmr_rating import Ratings, fit
    panel, collector = panel_in(tmp_path)
    assert "Ratings" not in panel.status_lbl.text()           # no fit yet: nothing claimed

    collector.ratings = Ratings(*fit({("a", "b"): 80, ("b", "a"): 40, ("c", "a"): 5}))
    panel.refresh_status()

    assert panel.status_lbl.text() == collector.status + "\nRatings (MMR): 2 players rated."
    assert panel.rating_text("Alice") == "1086" and panel.rating_text("Bob") is None


def test_unticking_turns_it_off_says_so_and_is_remembered(tmp_path):
    panel, collector = panel_in(tmp_path)

    panel.keep_box.setChecked(False)

    assert collector.enabled is False
    assert panel.status_lbl.text() == "Off: no match records are being kept."
    with open(os.path.join(str(tmp_path), SETTINGS_FILE)) as f:
        assert json.load(f) == {"enabled": False, "team_play": True, "maps_out": []}
    again, again_collector = panel_in(tmp_path)
    assert again_collector.enabled is False and not again.keep_box.isChecked()

    again.keep_box.setChecked(True)
    assert panel_in(tmp_path)[1].enabled is True


def test_a_broken_settings_file_means_on(tmp_path):
    with open(os.path.join(str(tmp_path), SETTINGS_FILE), "w") as f:
        f.write("{not json")

    assert panel_in(tmp_path)[1].enabled is True


def test_start_and_shutdown_reach_the_collector(tmp_path):
    panel, collector = panel_in(tmp_path)

    panel.start()
    panel.shutdown()

    assert (collector.started, collector.stopped) == (1, 1)
    assert not panel._timer.isActive()


def test_the_real_collector_is_made_for_the_folder(tmp_path):
    panel = MatchRecordsPanel(str(tmp_path))

    assert panel.collector.database_path == os.path.join(str(tmp_path), "wolfrat_matches.db")
    assert panel.collector.status == "Not started."
