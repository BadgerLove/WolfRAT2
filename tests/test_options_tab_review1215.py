"""Settings tab fixes from the 2026-12-15 review (report 06-settings)."""

import os
import sys
import time
from concurrent.futures import Future

import pytest

keep = []


@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    keep.append(app)
    return app


class Result:
    accepted = True
    verified = True
    replies = ()


class FakeServer:
    def __init__(self, fail=False):
        self.sent, self.logs, self.tod, self.fail = [], [], [], fail

    def _log(self, message):
        self.logs.append(message)

    def _done(self):
        future = Future()
        if self.fail:
            future.set_exception(ConnectionError("not connected"))
        else:
            future.set_result(Result())
        return future

    def set_setting(self, key, value):
        self.sent.append((key, value))
        return self._done()

    def set_time_of_day(self, value):
        self.tod.append(("TOD", value))
        return self._done()

    def set_time_rate(self, value):
        self.tod.append(("TODRATE", value))
        return self._done()

    def send_chat(self, message, quiet=False):
        return self._done()

    def refresh_settings(self, quiet=False):
        return self._done()


def pump(app, ms=50):
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def make(qapp, tmp_path, fail=False):
    from wolfrat.app import SettingsTab
    from wolfrat.runtime import DesktopRuntime
    server = FakeServer(fail)
    tab = SettingsTab(server, DesktopRuntime.isolated(str(tmp_path)))
    tab.resize(1000, 700)
    tab.show()
    keep.append(tab)
    pump(qapp)
    return server, tab


def wheel(widget, steps=1):
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtWidgets import QApplication
    pos = QPointF(widget.width() / 2, widget.height() / 2)
    glob = QPointF(widget.mapToGlobal(pos.toPoint()))
    event = QWheelEvent(pos, glob, QPoint(0, 0), QPoint(0, 120 * steps), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


SETTINGS = {"GameTime": "20/30", "KillLimit": "100", "ServerPassword": "oldpass",
            "FriendlyFire": "0", "MaxPing": "300"}


# ---- 2: typed numbers -------------------------------------------------------------
def test_every_number_box_waits_800_ms(qapp, tmp_path):
    _server, tab = make(qapp, tmp_path)
    assert {timer.interval() for timer in tab._debounce_timers.values()} == {800}


def test_typing_150_sends_150_once(qapp, tmp_path):
    from PyQt6.QtTest import QTest
    server, tab = make(qapp, tmp_path)
    _slider, spin = tab._sliders["killLimit"]
    spin.setFocus()
    spin.selectAll()
    for key in "150":
        QTest.keyClicks(spin, key)
        pump(qapp, 120)
    assert server.sent == []
    pump(qapp, 900)
    assert server.sent == [("killLimit", 150)]


def test_enter_sends_the_typed_number_at_once(qapp, tmp_path):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    server, tab = make(qapp, tmp_path)
    _slider, spin = tab._sliders["killLimit"]
    spin.setFocus()
    spin.selectAll()
    QTest.keyClicks(spin, "45")
    QTest.keyClick(spin, Qt.Key.Key_Return)
    pump(qapp, 50)
    assert server.sent == [("killLimit", 45)]
    pump(qapp, 900)
    assert server.sent == [("killLimit", 45)]


# ---- 3: the mouse wheel ------------------------------------------------------------
def test_the_wheel_over_a_control_without_focus_changes_nothing(qapp, tmp_path):
    server, tab = make(qapp, tmp_path)
    slider, spin = tab._sliders["gameTime"]
    before = slider.value()
    wheel(slider, 3)
    wheel(tab.ping_max_val, 1)
    wheel(tab.tod_combo, 1)
    pump(qapp, 900)
    assert slider.value() == before
    assert server.sent == [] and server.tod == []
    assert tab.tod_combo.currentText() == tab.NO_CHANGE


# ---- 1: the refresh during an edit -------------------------------------------------
def test_the_refresh_does_not_move_a_slider_being_dragged(qapp, tmp_path):
    server, tab = make(qapp, tmp_path)
    tab.update_settings(dict(SETTINGS))
    slider, _spin = tab._sliders["gameTime"]
    tab._on_slider_pressed("gameTime")
    slider.setValue(60)
    tab.update_settings(dict(SETTINGS))          # the 5 s refresh lands mid-drag
    assert slider.value() == 60
    tab._on_slider_released("gameTime")
    pump(qapp, 50)
    assert server.sent == [("gameTime", 60)]


def test_the_refresh_does_not_write_into_a_password_being_typed(qapp, tmp_path):
    from PyQt6.QtTest import QTest
    _server, tab = make(qapp, tmp_path)
    tab.update_settings(dict(SETTINGS))
    field = tab.pw_server
    assert field.text() == "oldpass"
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, "newp")
    tab.update_settings(dict(SETTINGS))
    QTest.keyClicks(field, "ass")
    assert field.text() == "newpass"


def test_a_value_waiting_to_send_is_not_overwritten(qapp, tmp_path):
    server, tab = make(qapp, tmp_path)
    tab.update_settings(dict(SETTINGS))
    _slider, spin = tab._sliders["killLimit"]
    spin.setValue(250)                            # waits 800 ms
    tab.update_settings(dict(SETTINGS))
    assert spin.value() == 250
    pump(qapp, 900)
    assert server.sent == [("killLimit", 250)]


# ---- 7: out of range ----------------------------------------------------------------
def test_values_outside_the_range_are_shown_as_they_are(qapp, tmp_path):
    _server, tab = make(qapp, tmp_path)
    tab.update_settings({"GameTime": "0/0", "KillLimit": "1000", "MaxScore": "5000"})
    assert tab._sliders["killLimit"][1].value() == 1000
    assert tab._sliders["maxScore"][1].value() == 5000
    assert tab._sliders["gameTime"][1].value() == 0


# ---- 8: a change that failed --------------------------------------------------------
def test_a_failed_change_puts_the_server_value_back_and_says_so(qapp, tmp_path):
    server, tab = make(qapp, tmp_path, fail=True)
    said = []
    tab._show_feedback = said.append
    tab.update_settings(dict(SETTINGS))
    tab._checkboxes["friendlyFire"].setChecked(True)
    pump(qapp, 50)
    assert tab._checkboxes["friendlyFire"].isChecked() is False
    assert said and "NOT changed" in said[-1]


# ---- 9: passwords -------------------------------------------------------------------
def test_passwords_are_hidden_and_never_in_the_status_bar(qapp, tmp_path):
    from PyQt6.QtWidgets import QLineEdit
    _server, tab = make(qapp, tmp_path)
    said = []
    tab._show_feedback = said.append
    assert tab.pw_server.echoMode() == QLineEdit.EchoMode.Password
    tab.pw_show_cb.setChecked(True)
    assert tab.pw_server.echoMode() == QLineEdit.EchoMode.Normal
    tab._set_password("serverPassword", "hunter2")
    pump(qapp, 50)
    assert said == ["Server password set"]


# ---- 10: time of day ----------------------------------------------------------------
def test_the_same_hour_can_be_sent_again_and_no_change_sends_nothing(qapp, tmp_path):
    server, tab = make(qapp, tmp_path)
    tab.tod_combo.setCurrentText("1200")
    tab._on_time_of_day(tab.tod_combo.currentText())     # the Send button
    tab._on_time_of_day(tab.NO_CHANGE)
    pump(qapp, 50)
    assert server.tod == [("TOD", "1200"), ("TOD", "1200")]


# ---- 6: one save per drag ------------------------------------------------------------
def test_dragging_a_threshold_saves_the_mods_file_once(qapp, tmp_path):
    _server, tab = make(qapp, tmp_path)
    saves = []

    class Mods:
        _vote_enabled, _vote_threshold, _skip_enabled, _skip_threshold = True, 51, True, 51
        _vote_active = _skip_active = False

        def _save_config(self):
            saves.append(self._vote_threshold)

    tab.mods_tab = Mods()
    for value in range(52, 91):
        tab.vote_threshold_spin.setValue(value)
    assert saves == []
    pump(qapp, 900)
    assert saves == [90]


# ---- 4: hand-edited vote values: the Settings tab, the Mods tab and the game agree -----
# (round 2: "60" used to load as 51 and "false" as ON, and this test pinned that.)
HAND_EDITED = [
    # file text,                                   vote on, vote %, skip on, skip %
    ('{"vote_threshold": "60"}',                      True, 60, True, 51),
    ('{"vote_threshold": " 60% "}',                  True, 60, True, 51),
    ('{"vote_threshold": 60.0}',                      True, 60, True, 51),
    ('{"vote_threshold": 100}',                       True, 90, True, 51),   # held to the tab's 51-90
    ('{"vote_threshold": 0}',                         True, 51, True, 51),   # on / off is the tick box
    ('{"vote_threshold": "lots"}',                    True, 51, True, 51),   # not a number: default
    ('{"vote_enabled": "false"}',                     False, 51, True, 51),
    ('{"vote_enabled": "no", "skip_enabled": 0}',     False, 51, False, 51),
    ('{"vote_enabled": "OFF", "skip_enabled": "yes"}', False, 51, True, 51),
    ('{"vote_enabled": "maybe"}',                     True, 51, True, 51),   # neither: default
    ('{"skip_threshold": "75", "skip_enabled": false}', True, 51, False, 75),
]


@pytest.mark.parametrize("text, vote_on, vote_at, skip_on, skip_at", HAND_EDITED)
def test_hand_edited_vote_values_on_the_settings_tab(qapp, tmp_path, text, vote_on, vote_at,
                                                     skip_on, skip_at):
    (tmp_path / "wolfrat_mods.json").write_text(text, encoding="utf-8")
    _server, tab = make(qapp, tmp_path)
    tab.load_vote_settings()
    tab.load_skip_settings()
    assert tab._loading is False
    assert tab.vote_enabled_cb.isChecked() is vote_on
    assert tab.vote_threshold_spin.value() == vote_at
    assert tab.skip_enabled_cb.isChecked() is skip_on
    assert tab.skip_threshold_spin.value() == skip_at


@pytest.mark.parametrize("text, vote_on, vote_at, skip_on, skip_at", HAND_EDITED)
def test_hand_edited_vote_values_in_the_game(qapp, tmp_path, text, vote_on, vote_at,
                                             skip_on, skip_at):
    from wolfrat import app as app_module
    from wolfrat.runtime import DesktopRuntime
    rt = DesktopRuntime.isolated(str(tmp_path))
    (tmp_path / "wolfrat_mods.json").write_text(text, encoding="utf-8")

    class Server:
        players, missions, mission_entries = [], [], []

        def _log(self, _msg):
            pass

    mods = app_module.ModsTab(Server(), app_module.MissionsStore(rt), rt)
    keep.append(mods)
    assert (mods._vote_enabled, mods._vote_threshold,
            mods._skip_enabled, mods._skip_threshold) == (vote_on, vote_at, skip_on, skip_at)
    # The number the game asks for is the number the tab shows.
    assert app_module.votes_needed(10, mods._vote_threshold) == \
        app_module.votes_needed(10, vote_at)


# ---- 5: the threshold sum -----------------------------------------------------------
def test_votes_needed_is_at_least_the_percentage_rounded_up():
    from wolfrat.app import votes_needed
    assert votes_needed(4, 75) == 3
    assert votes_needed(10, 60) == 6
    assert votes_needed(2, 51) == 2
    assert votes_needed(10, 51) == 6
    assert votes_needed(0, 51) == 1
    assert votes_needed(10, "60") == 6          # a hand-edited text value
    assert votes_needed(10, "60%") == 6
    assert votes_needed(10, 100) == 9            # held to 90 %, as the tab shows
    assert votes_needed(10, 0) == 6              # held to 51 %
    assert votes_needed(10, None) == 6
    assert votes_needed(10, True) == 6           # a tick, not a number
    from wolfrat import vote_rules
    assert votes_needed is vote_rules.votes_needed   # one rule (the phone uses it too)
