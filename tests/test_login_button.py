"""The login button (Dale 2026-12-17): CONNECT / CONNECTING / CONNECTED /
RETRYING / DISCONNECTED on the one button, and what a press does in each."""

import pytest
from PyQt6.QtCore import Qt

from tests.test_core_link_review import FlowServer, finish, make_tab, press_connect
from tests.test_login_feel import GatedServer, fill
# Autouse: every widget handed to qtbot is held until Qt has deleted it, so
# the garbage collector never frees a tab or button from inside its own
# animation timer (see the fixture's note in test_login_feel).
from tests.test_login_feel import _windows_die_at_a_safe_moment  # noqa: F401


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def make_button(qtbot, monkeypatch):
    from wolfrat import app
    monkeypatch.setattr(app.sounds, "play", lambda name: None)
    clock = Clock()
    button = app.ConnectButton(clock=clock)
    qtbot.addWidget(button)
    button.resize(220, 40)
    button.show()
    return button, clock


# ---- the button itself --------------------------------------------------------

def test_wording_for_every_state(qtbot, monkeypatch):
    button, _clock = make_button(qtbot, monkeypatch)
    assert button.state == "idle" and button.text() == "CONNECT"
    for state, word in (("connecting", "CONNECTING"), ("connected", "CONNECTED"),
                        ("retrying", "RETRYING"), ("disconnected", "DISCONNECTED"),
                        ("idle", "CONNECT")):
        button.set_state(state)
        assert button.state == state and button.text() == word
        assert button.shown_label() == word
    with pytest.raises(ValueError):
        button.set_state("nonsense")


def test_under_the_mouse_it_says_what_a_press_does(qtbot, monkeypatch):
    button, _clock = make_button(qtbot, monkeypatch)
    button._hover = True
    expected = {"idle": "CONNECT", "connecting": "CANCEL", "retrying": "CANCEL",
                "disconnected": "CONNECT", "connected": "CONNECTED"}
    for state, word in expected.items():
        button.set_state(state)
        assert button.shown_label() == word, state


def test_it_only_animates_while_something_moves(qtbot, monkeypatch):
    button, clock = make_button(qtbot, monkeypatch)
    assert not button.is_moving()                     # idle: nothing runs
    button.set_state("connecting")
    assert button.is_moving() and button._anim.isActive()
    clock.now += 30
    assert button.is_moving()                         # as long as it takes
    button.set_state("retrying")
    clock.now += 3600
    assert button.is_moving()
    button.set_state("disconnected")
    assert button.is_moving()                         # the red flash
    clock.now += 1
    assert not button.is_moving()
    button._tick()
    assert not button._anim.isActive()                # and the timer stops


def test_the_green_border_closes_then_stays(qtbot, monkeypatch):
    button, clock = make_button(qtbot, monkeypatch)
    button.set_state("connecting")
    clock.now += 0.02                                 # the server answered at once
    button.set_state("connected")
    assert button.border_closed() < 0.2               # the lines had barely started
    clock.now += button.LOCK_S / 2
    assert 0.3 < button.border_closed() < 1.0
    clock.now += button.LOCK_S
    assert button.border_closed() == 1.0
    assert button.is_moving()                         # the wash still fading
    clock.now += 5
    assert button.border_closed() == 1.0 and not button.is_moving()
    # straight from RETRYING (a map load): closes from the middle, same time
    button.set_state("retrying")
    button.set_state("connected")
    assert button.border_closed() == 0.0
    clock.now += button.LOCK_S
    assert button.border_closed() == 1.0


def test_every_state_looks_different(qtbot, monkeypatch):
    button, clock = make_button(qtbot, monkeypatch)
    pictures = {}
    for state in ("idle", "connecting", "connected", "retrying", "disconnected"):
        button.set_state(state)
        clock.now += 2.2                              # past the flashes, mid-animation
        pictures[state] = button.grab().toImage()
    names = list(pictures)
    for index, first in enumerate(names):
        for second in names[index + 1:]:
            assert pictures[first] != pictures[second], (first, second)
    # connected: the border is green all the way round; idle: no green anywhere
    def greens(image):
        count = 0
        for x in range(image.width()):
            for y in range(image.height()):
                colour = image.pixelColor(x, y)
                if colour.green() > 180 and colour.red() < 120:
                    count += 1
        return count
    assert greens(pictures["connected"]) > 300
    assert greens(pictures["idle"]) == 0 and greens(pictures["retrying"]) == 0


def test_a_press_flashes_and_the_spot_moves(qtbot, monkeypatch):
    button, clock = make_button(qtbot, monkeypatch)
    before = button.grab().toImage()
    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    assert button._flash_alpha(clock.now) > 150
    assert button.grab().toImage() != before
    qtbot.mouseRelease(button, Qt.MouseButton.LeftButton)
    button.set_state("retrying")
    clock.now += 1.0
    first = button.grab().toImage()
    clock.now += button.SCAN_S / 4
    assert button.grab().toImage() != first


def test_no_garbage_collection_in_the_middle_of_a_paint(qtbot, monkeypatch):
    """A collection that starts inside the paint frees old Qt windows while
    Qt is drawing, and the program dies (found 2026-12-17: 10 of 10 runs)."""
    import gc
    button, _clock = make_button(qtbot, monkeypatch)
    seen = []
    real_paint = button._paint
    monkeypatch.setattr(button, "_paint", lambda: (seen.append(gc.isenabled()), real_paint()))
    assert gc.isenabled()
    button.set_state("connected")
    button.grab()
    assert seen and not any(seen)            # off while it draws
    assert gc.isenabled()                    # and back on afterwards
    gc.disable()
    try:
        button.grab()
        assert not gc.isenabled()            # left as it was found
    finally:
        gc.enable()


def test_a_drawing_fault_never_takes_wolfrat_down(qtbot, monkeypatch):
    """An error that escapes a paint ends the whole program, so none may."""
    import gc
    from wolfrat import app
    logged = []
    monkeypatch.setattr(app, "wire_log", lambda text: logged.append(text))
    button, _clock = make_button(qtbot, monkeypatch)

    def boom(painter, now):
        raise RuntimeError("paint failed")
    monkeypatch.setattr(button, "_draw", boom)
    button.grab()                            # a real paint: must not raise
    button.grab()
    assert button._paint_error == "RuntimeError('paint failed')"
    assert len(logged) == 1 and "paint failed" in logged[0]    # said once, not every frame
    assert gc.isenabled()
    monkeypatch.undo()
    button.set_state("connected")
    assert not button.grab().toImage().isNull()                 # and it draws again


# ---- on the Server tab ----------------------------------------------------------

def test_start_then_connect_by_hand_then_disconnect(qtbot, tmp_path, monkeypatch):
    from wolfrat import app
    monkeypatch.setattr(app.sounds, "play", lambda name: None)
    server = GatedServer([True])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab.show()
        assert tab.connect_btn.state == "idle" and tab.connect_btn.text() == "CONNECT"
        assert not tab.disconnect_btn.isEnabled() and tab.disconnect_btn.text() == "Disconnect"
        fill(tab)
        qtbot.mouseClick(tab.connect_btn, Qt.MouseButton.LeftButton)
        assert tab.connect_btn.state == "connecting"
        assert tab._by_hand is True
        server.gates[0].set()
        finish(qtbot, tab)
        assert tab.connect_btn.state == "connected" and tab.connect_btn.text() == "CONNECTED"
        assert tab.disconnect_btn.isEnabled()
        # a press on CONNECTED does nothing: Disconnect is the button beside it
        qtbot.mouseClick(tab.connect_btn, Qt.MouseButton.LeftButton)
        assert tab.connect_btn.state == "connected" and server.is_connected
        assert len(server.connects) == 1
        qtbot.mouseClick(tab.disconnect_btn, Qt.MouseButton.LeftButton)
        assert tab.connect_btn.state == "idle" and tab.connect_btn.text() == "CONNECT"
        assert not tab.disconnect_btn.isEnabled()
    finally:
        for gate in server.gates:
            gate.set()
        tab.shutdown()


def test_a_map_load_shows_retrying_then_connected(qtbot, tmp_path):
    server = FlowServer([(True, False), (True, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.connect_btn.state == "connected"
        server.is_connected = False                   # the map changes: the link drops
        tab.handle_disconnect_ui()
        assert tab.connect_btn.state == "retrying" and tab.connect_btn.text() == "RETRYING"
        assert tab.reconnect_timer.isActive() and not tab.disconnect_btn.isEnabled()
        tab._auto_reconnect_tick()                    # the retry itself
        assert tab.connect_btn.state == "retrying"    # still RETRYING, never CONNECTING
        finish(qtbot, tab)
        assert tab.connect_btn.state == "connected"
        assert len(server.connects) == 2
    finally:
        tab.shutdown()


def test_a_lost_link_with_auto_reconnect_off_is_red(qtbot, tmp_path):
    server = FlowServer([(True, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab.auto_reconnect_cb.setChecked(False)
        press_connect(qtbot, tab, "127.0.0.1")
        server.is_connected = False
        tab.handle_disconnect_ui()
        assert tab.connect_btn.state == "disconnected"
        assert tab.connect_btn.text() == "DISCONNECTED"
        assert not tab.reconnect_timer.isActive()
    finally:
        tab.shutdown()


def test_a_login_that_can_not_work_ends_red_and_a_press_connects_again(qtbot, tmp_path):
    server = FlowServer([(False, True), (False, True), (True, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1")        # refused: one quiet retry first
        assert tab.connect_btn.state == "retrying"
        tab._auto_reconnect_tick()
        finish(qtbot, tab)                            # refused again: WolfRAT gives up
        assert not tab.reconnect_timer.isActive()
        assert tab.connect_btn.state == "disconnected"
        tab._connect_clicked()                        # pressed again once it is fixed
        finish(qtbot, tab)
        assert tab.connect_btn.state == "connected"
    finally:
        tab.shutdown()


def test_enter_never_cancels_a_retry(qtbot, tmp_path, monkeypatch):
    from wolfrat import app
    monkeypatch.setattr(app.sounds, "play", lambda name: None)
    server = FlowServer([(False, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab.show()
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.connect_btn.state == "retrying"
        qtbot.keyClick(tab.pass_input, Qt.Key.Key_Return)
        qtbot.wait(250)
        assert tab.connect_btn.state == "retrying" and tab.reconnect_timer.isActive()
        qtbot.mouseClick(tab.connect_btn, Qt.MouseButton.LeftButton)   # the press does
        assert tab.connect_btn.state == "idle" and not tab.reconnect_timer.isActive()
        assert tab.status_label.text() == "Not Connected"
    finally:
        tab.shutdown()


def test_unticking_auto_reconnect_while_it_waits_goes_back_to_connect(qtbot, tmp_path):
    server = FlowServer([(False, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.connect_btn.state == "retrying"
        tab.auto_reconnect_cb.setChecked(False)
        assert tab.connect_btn.state == "idle"
    finally:
        tab.shutdown()
