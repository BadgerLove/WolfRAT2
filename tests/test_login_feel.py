"""The login buttons' feel (Dale 2026-12-17): off looks off, the click comes
on the press, Enter connects, a connect can be cancelled, Connected is green."""

import threading

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, Qt

from tests.test_core_link_review import FlowServer, finish, make_tab, press_connect


@pytest.fixture(autouse=True)
def _windows_die_at_a_safe_moment(qtbot, monkeypatch):
    """Every widget a test gives qtbot is held here until Qt has deleted it.

    qtbot keeps only a weak reference.  A ServerTab sits in a reference
    cycle, so once a test lets go of it (the Enter test below makes four in a
    loop; every test lets go of its own when it ends) only Python's garbage
    collector frees it, at whatever moment a collection happens to start.
    The login button animates for a moment after a connect, so that moment
    can be inside the button's own timer slot: the collection deletes tab,
    button and timer under the running slot and the process dies with an
    access violation, or the slot raises 'wrapped C/C++ object of type
    ConnectButton has been deleted' (2026-12-17: 1 of 5 runs of this file
    alone; with a collection forced into that slot, 6 of 6).  The real
    WolfRAT is not affected: its Server tab belongs to the main window's tab
    bar, so Python's collector never deletes it.

    Held here, a widget lives until pytest-qt has closed it and called
    deleteLater() on it (before fixtures are torn down), and the deletion is
    carried out here, between tests, where none of it is running."""
    kept = []
    real_add = qtbot.addWidget

    def add(widget, *args, **kwargs):
        kept.append(widget)
        return real_add(widget, *args, **kwargs)

    monkeypatch.setattr(qtbot, "addWidget", add)
    yield
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    left = [type(widget).__name__ for widget in kept if not sip.isdeleted(widget)]
    kept.clear()
    assert not left, f"widgets qtbot did not delete: {left}"


class GatedServer(FlowServer):
    """Each connect waits for its own gate, like a server that is slow to answer."""

    def __init__(self, results):
        super().__init__([])
        self.results = list(results)
        self.gates = [threading.Event() for _ in self.results]

    def connect(self, host, port, username, password):
        index = len(self.connects)
        self.connects.append((host, port, username, password))
        self.gates[index].wait(10)
        ok = self.results[index]
        if ok:
            self.is_connected = True
        return ok, ("Connected" if ok else "Connection failed: test")


def fill(tab, host="127.0.0.1"):
    tab.host_input.setText(host)
    tab.port_input.setValue(4010)
    tab.user_input.setText("admin")
    tab.pass_input.setText("pw")


# ---- 1. a button that is off looks off --------------------------------------

def test_disconnect_looks_different_when_off(qtbot, tmp_path):
    from wolfrat.app import DARK_STYLE
    assert "QPushButton#connectBtn:disabled" in DARK_STYLE
    assert "QPushButton#disconnectBtn:disabled" in DARK_STYLE
    tab = make_tab(qtbot, tmp_path, FlowServer([]))
    try:
        tab.setStyleSheet(DARK_STYLE)
        tab.resize(1100, 720)
        tab.show()
        for button in (tab.disconnect_btn,):       # the login button draws itself now
            button.setEnabled(True)
            qtbot.wait(20)
            lit = button.grab().toImage()
            button.setEnabled(False)
            qtbot.wait(20)
            dim = button.grab().toImage()
            assert lit != dim, button.objectName()
            # the lettering itself goes dim, not only the edge
            middle = QPoint(lit.width() // 2, lit.height() // 2)
            colours_lit = {lit.pixelColor(x, middle.y()).lightness() for x in range(lit.width())}
            colours_dim = {dim.pixelColor(x, middle.y()).lightness() for x in range(dim.width())}
            assert max(colours_dim) < max(colours_lit), button.objectName()
    finally:
        tab.shutdown()


# ---- 2. the click: sound on the press, action on the release, slide off = no ----

def test_button_sounds_on_press_and_fires_on_release_at_once(qtbot, monkeypatch):
    from wolfrat import app
    played, fired = [], []
    monkeypatch.setattr(app.sounds, "play", lambda name: played.append(name))
    button = app.SatisfyingButton("Go")
    qtbot.addWidget(button)
    button.clicked.connect(lambda *_: fired.append(1))
    button.show()
    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    assert played == ["click"] and fired == [] and button.isDown()
    qtbot.mouseRelease(button, Qt.MouseButton.LeftButton)
    assert fired == [1]                 # no wait, no timer
    assert played == ["click"] and not button.isDown()


def test_sliding_off_the_button_cancels_the_click(qtbot, monkeypatch):
    from wolfrat import app
    monkeypatch.setattr(app.sounds, "play", lambda name: None)
    fired = []
    button = app.SatisfyingButton("Go")
    qtbot.addWidget(button)
    button.clicked.connect(lambda *_: fired.append(1))
    button.show()
    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    qtbot.mouseRelease(button, Qt.MouseButton.LeftButton, pos=QPoint(-40, -40))
    qtbot.wait(250)                     # longer than the old 120 ms hold
    assert fired == []


def test_right_click_makes_no_sound(qtbot, monkeypatch):
    from wolfrat import app
    played = []
    monkeypatch.setattr(app.sounds, "play", lambda name: played.append(name))
    button = app.SatisfyingButton("Go")
    qtbot.addWidget(button)
    button.show()
    qtbot.mouseClick(button, Qt.MouseButton.RightButton)
    assert played == []


# ---- 3. Enter connects ------------------------------------------------------

def test_enter_in_each_login_box_presses_connect(qtbot, tmp_path, monkeypatch):
    from wolfrat import app
    monkeypatch.setattr(app.sounds, "play", lambda name: None)
    for box_name in ("host_input", "port_input", "user_input", "pass_input"):
        server = FlowServer([(True, False)])
        tab = make_tab(qtbot, tmp_path / box_name, server)
        try:
            tab.show()
            fill(tab)
            qtbot.keyClick(getattr(tab, box_name), Qt.Key.Key_Return)
            qtbot.waitUntil(lambda: bool(server.connects), timeout=3000)
            finish(qtbot, tab)
            assert server.connects == [("127.0.0.1", 4010, "admin", "pw")], box_name
            assert tab._by_hand is True, box_name       # the same as the button
            assert tab.status_label.text() == "Connected", box_name
        finally:
            tab.shutdown()


def test_enter_does_nothing_while_connected(qtbot, tmp_path, monkeypatch):
    from wolfrat import app
    monkeypatch.setattr(app.sounds, "play", lambda name: None)
    server = FlowServer([(True, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab.show()
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.connect_btn.state == "connected"
        qtbot.keyClick(tab.pass_input, Qt.Key.Key_Return)
        qtbot.wait(300)
        assert len(server.connects) == 1
    finally:
        tab.shutdown()


# ---- 4. Cancel --------------------------------------------------------------

def test_a_connect_that_hangs_can_be_cancelled(qtbot, tmp_path):
    server = GatedServer([False, True])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        fill(tab, "10.255.255.1")
        tab._do_connect(False)                              # the Connect button
        assert tab.status_label.text() == "Connecting..."
        assert tab.connect_btn.state == "connecting"
        assert not tab.disconnect_btn.isEnabled()           # nothing to disconnect from yet
        first = tab._connect_thread

        tab._connect_clicked()                              # the button, pressed as Cancel
        assert tab.status_label.text() == "Not Connected"
        assert tab.connect_btn.state == "idle"              # no wait for the network
        assert not tab.disconnect_btn.isEnabled()
        assert not tab.reconnect_timer.isActive()

        # the owner fixes the address and connects while the first try still hangs
        fill(tab, "127.0.0.1")
        tab._do_connect(False)
        second = tab._connect_thread
        assert second is not first and tab._pending_connect[0] == "127.0.0.1"

        server.gates[0].set()                               # the first try gives up, late
        first.join(timeout=5)
        qtbot.wait(100)
        assert tab.status_label.text() == "Connecting..."   # its result changed nothing
        assert tab._pending_connect[0] == "127.0.0.1"
        assert tab._help_popup is None and not tab.reconnect_timer.isActive()

        server.gates[1].set()
        finish(qtbot, tab)
        assert tab.status_label.text() == "Connected"
        assert tab.connect_btn.state == "connected" and tab.disconnect_btn.isEnabled()
    finally:
        for gate in server.gates:
            gate.set()
        tab.shutdown()


def test_cancelled_connect_stays_cancelled(qtbot, tmp_path):
    server = GatedServer([False])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        fill(tab)
        tab._do_connect(False)
        worker = tab._connect_thread
        tab._do_disconnect()
        server.gates[0].set()
        worker.join(timeout=5)
        qtbot.wait(150)
        assert tab.status_label.text() == "Not Connected"
        assert tab.connect_btn.state == "idle" and not tab.disconnect_btn.isEnabled()
        assert not tab.reconnect_timer.isActive()           # Auto-Reconnect is ticked: still no retry
        assert tab._help_popup is None
    finally:
        server.gates[0].set()
        tab.shutdown()


def test_the_button_says_retrying_while_a_retry_waits_and_a_press_cancels(qtbot, tmp_path):
    server = FlowServer([(False, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.reconnect_timer.isActive()
        assert tab.connect_btn.state == "retrying" and tab.connect_btn.text() == "RETRYING"
        assert not tab.disconnect_btn.isEnabled()
        tab._connect_clicked()
        assert not tab.reconnect_timer.isActive()
        assert tab.status_label.text() == "Not Connected"
        assert tab.connect_btn.state == "idle" and not tab.disconnect_btn.isEnabled()
    finally:
        tab.shutdown()


def test_a_failed_connect_with_no_retry_leaves_nothing_to_cancel(qtbot, tmp_path):
    server = FlowServer([(False, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab.auto_reconnect_cb.setChecked(False)
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.connect_btn.state == "disconnected"     # red: WolfRAT is not trying
        assert not tab.disconnect_btn.isEnabled()
    finally:
        tab.shutdown()


# ---- 5. the status colours --------------------------------------------------

def test_connected_is_green_and_a_real_disconnect_says_disconnected(qtbot, tmp_path):
    server = FlowServer([(True, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.status_label.text() == "Connected"
        assert tab.status_label.styleSheet() == tab.STATUS_GREEN
        assert "#40e040" in tab.STATUS_GREEN and tab.STATUS_GREEN != tab.STATUS_YELLOW
        tab._do_disconnect()
        assert tab.status_label.text() == "Disconnected"
        assert tab.status_label.styleSheet() == tab.STATUS_RED
    finally:
        tab.shutdown()
