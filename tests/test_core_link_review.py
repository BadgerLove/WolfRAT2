"""Review 2026-12-15 (core-link): the parachute put-back stays with its own
server (Server 7), one WolfRAT per server process on this PC (pattern 5),
and the pages say why server-memory features are off (Server 16)."""

import json

import pytest

from tests.test_live_patches import FakeServer
from wolfrat import live_patches as lp
from wolfrat import server_link as sl
from wolfrat import single_instance as si

ON = lp.ChuteWish(True)
OFF = lp.ChuteWish(False)


# ---- the parachute keeper ---------------------------------------------------------

def test_a_switch_off_by_someone_else_in_the_same_server_is_not_undone():
    """Two WolfRATs on one server: one unticks, the other used to put it back
    5 s later and log 'Server restarted'."""
    server, keeper = FakeServer(), lp.ChuteKeeper()
    keeper.changed()
    assert keeper.tick(server, ON, writable=True, reapply=True, pid=4242).state.on
    lp.chute_off(server)                                 # the other WolfRAT / admin
    result = keeper.tick(server, ON, writable=True, reapply=True, pid=4242)
    assert result.state.kind == lp.STOCK
    assert result.wish.on is False
    assert "someone else" in result.note and "restarted" not in result.note
    writes = len(server.code_writes)
    keeper.tick(server, OFF, writable=True, reapply=True, pid=4242)
    assert len(server.code_writes) == writes             # nothing written back


def test_a_real_restart_is_still_put_back():
    keeper = lp.ChuteKeeper()
    first = FakeServer()
    keeper.changed()
    keeper.tick(first, ON, writable=True, reapply=True, pid=100)
    restarted = FakeServer()                             # a new process, stock code
    result = keeper.tick(restarted, ON, writable=True, reapply=True, pid=101)
    assert result.state.on and "put back" in result.note


# ---- the parachute tick is kept per server -------------------------------------------

def test_the_tick_does_not_follow_wolfrat_to_another_server(qtbot, tmp_path):
    from wolfrat.live_patches_panel import LivePatchesPanel

    key = ["10.0.0.1:4010"]
    logged = []
    panel = LivePatchesPanel(tmp_path / "live.json", logged.append,
                             server_key=lambda: key[0])
    qtbot.addWidget(panel)
    server_a = FakeServer()
    panel.server_tick(server_a, True)
    panel.chute_cb.setChecked(True)                      # the owner ticks it on A
    panel.server_tick(server_a, True)
    assert lp.chute_state(server_a).on

    key[0] = "10.0.0.1:4011"                             # WolfRAT now on server B
    server_b = FakeServer()
    server_b.pid = 5555
    panel._reapply = True
    for _ in range(3):
        panel.server_tick(server_b, True)
    assert lp.chute_state(server_b).kind == lp.STOCK     # never written into B
    assert server_b.code_writes == []
    assert panel.chute_cb.isChecked() is False

    key[0] = "10.0.0.1:4010"                             # back on A: its tick is back
    panel.server_tick(server_a, True)
    assert panel.chute_cb.isChecked() is True
    saved = json.loads((tmp_path / "live.json").read_text())
    assert saved["servers"]["10.0.0.1:4010"] is True
    assert saved["servers"].get("10.0.0.1:4011", False) is False


def test_an_old_single_tick_goes_to_the_first_server_only(qtbot, tmp_path):
    from wolfrat.live_patches_panel import LivePatchesPanel

    (tmp_path / "live.json").write_text(json.dumps({"parachute": {"on": True}, "reapply": True}))
    key = ["127.0.0.1:4010"]
    panel = LivePatchesPanel(tmp_path / "live.json", lambda _t: None, server_key=lambda: key[0])
    qtbot.addWidget(panel)
    first = FakeServer()
    panel.server_tick(first, True)
    assert panel.chute_cb.isChecked() and lp.chute_state(first).on
    key[0] = "127.0.0.1:4011"
    second = FakeServer()
    panel.server_tick(second, True)
    assert not panel.chute_cb.isChecked() and second.code_writes == []


# ---- one WolfRAT per server process --------------------------------------------------

@pytest.fixture
def fresh_server_lock():
    si.release_server()
    yield
    si.release_server()


def test_the_second_wolfrat_on_a_server_is_told(fresh_server_lock):
    """A fake mutex table: the first claim wins, a second holder is seen."""
    taken = set()

    def acquire(name):
        first = name not in taken
        taken.add(name)

        class Lock(si.InstanceLock):
            def release(self):
                taken.discard(name)

        return Lock(name, None, first)

    assert si.claim_server(77, started=1, acquire_fn=acquire)
    assert si.holding_server() == (77, 1)
    assert si.claim_server(77, started=1, acquire_fn=acquire)    # map change: still ours
    # another WolfRAT (another folder) on the same server process
    other = acquire(si.server_mutex_name(77, 1))
    assert other.first is False
    si.release_server()
    assert si.claim_server(77, started=1, acquire_fn=acquire) is True
    taken.add(si.server_mutex_name(88, 2))                   # someone holds server 88
    assert si.claim_server(88, started=2, acquire_fn=acquire) is False
    assert si.holding_server() is None                       # let go of 77 on the switch


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows named mutex")
def test_real_named_mutex_sees_a_second_holder(fresh_server_lock):
    pid, started = 999_999_001, 1234
    other = si.acquire_named(si.server_mutex_name(pid, started))   # 'the other WolfRAT'
    try:
        assert other.first
        assert si.claim_server(pid, started=started) is False
    finally:
        other.release()
    assert si.claim_server(pid, started=started) is True
    assert si.holding_server() == (pid, started)


def test_process_start_time_of_this_process_is_known():
    import os, sys
    if sys.platform == "win32":
        assert si.process_start_time(os.getpid()) > 0
    assert si.process_start_time(0) == 0


# ---- the Server tab: reconnect target, wrong password, Disconnect -----------------------

class FlowServer:
    """The server manager as the Server tab sees it; each connect takes the
    next (ok, login_rejected) outcome."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.connects = []
        self.is_connected = False
        self.disconnected_on_purpose = False
        self.login_rejected = False

    def connect(self, host, port, username, password):
        self.connects.append((host, port, username, password))
        ok, rejected = self.outcomes.pop(0) if self.outcomes else (False, False)
        self.is_connected = ok
        self.login_rejected = rejected
        return ok, ("Connected" if ok else "Connection failed: test")

    def disconnect(self):
        self.is_connected = False
        return 0

    def stop_polling(self):
        pass

    def close(self):
        pass


def make_tab(qtbot, tmp_path, server):
    from wolfrat.app import DesktopRuntime, LogSignals, ServerTab
    tab = ServerTab(server, LogSignals(), DesktopRuntime.isolated(tmp_path))
    qtbot.addWidget(tab)
    return tab


def press_connect(qtbot, tab, host, port=4010, user="admin", password="pw"):
    tab.host_input.setText(host)
    tab.port_input.setValue(port)
    tab.user_input.setText(user)
    tab.pass_input.setText(password)
    tab._do_connect()
    finish(qtbot, tab)


def finish(qtbot, tab):
    thread = tab._connect_thread
    if thread is not None:
        thread.join(timeout=5)
    qtbot.waitUntil(lambda: tab._connect_thread is None, timeout=5000)


def test_auto_reconnect_goes_back_to_the_server_it_was_on(qtbot, tmp_path):
    server = FlowServer([(True, False), (True, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "server-a.example", user="adminA", password="pwA")
        assert server.connects == [("server-a.example", 4010, "adminA", "pwA")]
        # the owner looks at another saved server; the map changes on A
        tab.host_input.setText("server-b.example")
        tab.user_input.setText("adminB")
        tab.pass_input.setText("pwB")
        server.is_connected = False
        tab.handle_disconnect_ui()
        assert tab.reconnect_timer.isActive()
        tab._auto_reconnect_tick()
        finish(qtbot, tab)
        assert server.connects[-1] == ("server-a.example", 4010, "adminA", "pwA")
    finally:
        tab.shutdown()


def test_a_wrong_password_stops_auto_reconnect(qtbot, tmp_path):
    """One quiet retry first (2026-12-17: on TAC a map change reloads the whole
    server, and a good login caught in that moment is closed the same way),
    then it stops."""
    server = FlowServer([(False, True), (False, True)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        assert tab.auto_reconnect_cb.isChecked()
        press_connect(qtbot, tab, "127.0.0.1", password="wrong")
        assert tab.reconnect_timer.isActive()               # the one retry
        tab._auto_reconnect_tick()
        finish(qtbot, tab)
        assert not tab.reconnect_timer.isActive()           # no more, nothing more logged
        assert tab.status_label.text() == "Wrong user name or password"
        assert len(server.connects) == 2
    finally:
        tab.shutdown()


def test_a_password_the_game_can_never_take_stops_at_once(qtbot, tmp_path):
    from wolfrat import login_help
    server = FlowServer([(False, True)])
    server.last_failure = login_help.BAD_CREDENTIAL
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1", password="x" * 40)
        assert not tab.reconnect_timer.isActive()
        assert len(server.connects) == 1
        assert tab.help_box.isVisible() or tab.help_box.text()
    finally:
        tab.shutdown()


def test_a_login_that_worked_gets_two_more_tries_then_stops(qtbot, tmp_path):
    server = FlowServer([(True, False), (False, True), (False, True), (False, True)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1")
        server.is_connected = False
        for expected_active in (True, True, False):
            tab._auto_reconnect_tick()
            finish(qtbot, tab)
            assert tab.reconnect_timer.isActive() is expected_active
        assert len(server.connects) == 4
        assert tab.status_label.text() == "Wrong user name or password"
    finally:
        tab.shutdown()


def test_other_failures_still_retry(qtbot, tmp_path):
    server = FlowServer([(False, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.reconnect_timer.isActive()
    finally:
        tab.shutdown()


def test_disconnect_and_a_new_server_let_go_of_the_memory_link(qtbot, tmp_path):
    from wolfrat import server_process as sp
    server = FlowServer([(True, False), (True, False), (True, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab.auto_reconnect_cb.setChecked(False)
        press_connect(qtbot, tab, "127.0.0.1")
        sp.set_endpoint(("127.0.0.1", 50000, "127.0.0.1", 4010))
        press_connect(qtbot, tab, "127.0.0.1")                # same server again: kept
        assert sp.endpoint() is not None
        tab.host_input.setText("203.0.113.9")
        tab._do_connect()                                     # another server: let go
        assert sp.endpoint() is None
        finish(qtbot, tab)
        sp.set_endpoint(("127.0.0.1", 50000, "127.0.0.1", 4010))
        tab._do_disconnect()
        assert sp.endpoint() is None
        assert tab._reconnect_target is None
    finally:
        sp.set_endpoint(None)
        tab.shutdown()


def test_success_on_a_link_that_already_dropped_is_a_failure(qtbot, tmp_path):
    """Server 18: 'Connected' was shown for a dead link for a minute."""
    server = FlowServer([])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab._pending_connect = ("127.0.0.1", 4010, "admin", "pw")
        server.is_connected = False
        tab._finish_connect(True, "Connected to 127.0.0.1:4010")
        assert tab.status_label.text() != "Connected"
        assert tab.reconnect_timer.isActive()
    finally:
        tab.shutdown()


def test_host_and_port_typed_together_are_split(qtbot, tmp_path):
    server = FlowServer([(False, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab.auto_reconnect_cb.setChecked(False)
        press_connect(qtbot, tab, "77.68.4.198:4010", port=4000)
        assert server.connects[0][:2] == ("77.68.4.198", 4010)
        assert tab.host_input.text() == "77.68.4.198" and tab.port_input.value() == 4010
    finally:
        tab.shutdown()


def test_retries_can_be_stopped_and_the_page_says_what_is_going_on(qtbot, tmp_path):
    server = FlowServer([(False, False)])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        press_connect(qtbot, tab, "127.0.0.1")
        assert tab.reconnect_timer.isActive()
        assert tab.status_label.text().startswith("Reconnecting in 3 s")
        assert tab.connect_btn.state == "retrying"       # pressing it is the way to stop the loop
        tab.auto_reconnect_cb.setChecked(False)          # unticking stops the waiting try
        assert not tab.reconnect_timer.isActive()
        assert tab.status_label.text() == "Not Connected"
        assert "Connection failed" in tab.status_label.toolTip()
    finally:
        tab.shutdown()


def test_a_drop_clears_the_old_servers_name_mode_and_count(qtbot, tmp_path):
    server = FlowServer([])
    tab = make_tab(qtbot, tmp_path, server)
    try:
        tab.auto_reconnect_cb.setChecked(False)
        tab.server_name_label.setText("Old server")
        tab.game_mode_label.setText("AAS")
        tab.player_count_label.setText("12")
        tab.handle_disconnect_ui()
        assert [l.text() for l in (tab.server_name_label, tab.game_mode_label,
                                   tab.player_count_label)] == ["-", "-", "-"]
    finally:
        tab.shutdown()


# ---- the link box and the Patches page say why ---------------------------------------

def test_link_box_before_connecting_says_connect_first():
    view = sl.describe(sl.LinkState(looked=True, found=False, connected=False))
    assert view.rows[0].title == "Not connected to a game server yet"
    assert "127.0.0.1" in view.hint
    assert "No jointops.exe is running" not in view.rows[0].detail


def test_link_box_on_another_pc_says_so():
    view = sl.describe(sl.LinkState(looked=True, found=False, connected=True, another_pc=True))
    assert view.rows[0].title == "Game server is on another PC"
    assert "works as normal" in view.hint


def test_patches_page_names_the_real_reason(qtbot):
    from wolfrat.server_patches_panel import NO_SERVER_HEADLINE, ServerPatchesPanel

    why = ["The server WolfRAT is connected to is on another PC, so the server-memory "
           "features are off here."]
    panel = ServerPatchesPanel(lambda: "", reason=lambda: why[0])
    qtbot.addWidget(panel)
    assert panel.headline_lbl.text() == "The game server is on another PC"
    assert "on another PC" in panel.rows_lbl.text()
    why[0] = "This jointops.exe is not the build WolfRAT's memory map was made for."
    panel.refresh(force=True)
    assert panel.headline_lbl.text() == "This server's exe is not a build WolfRAT knows"
    why[0] = ""
    panel.refresh(force=True)
    assert panel.headline_lbl.text() == NO_SERVER_HEADLINE
