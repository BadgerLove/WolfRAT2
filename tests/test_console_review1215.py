"""Console tab fixes from the 2026-12-15 review (report 03-console)."""

import os
import sys
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

keep = []


@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    keep.append(app)
    return app


def settle(app, rounds=30):
    for _ in range(rounds):
        app.processEvents()


class FakeServer:
    def __init__(self):
        self.is_connected = True
        self.sent = []
        self.pending = []
        self.logged = []
        self.chat = []
        self.game_state = {}

    def _log(self, text):
        self.logged.append(text)

    def execute_raw(self, text):
        self.sent.append(text)
        future = Future()
        self.pending.append(future)
        return future

    def send_chat(self, message):
        self.chat.append(message)
        return "ok"


@pytest.fixture
def chat_now(monkeypatch):
    """The app's dispatcher runs a chat send at once (as test_review_1215_chat);
    every other Console command keeps the real queued path. The fake takes
    submit_admin's keywords (automatic= / exempt= arrive via **_kw)."""
    from wolfrat import app as app_module, chat_out, manual_mode
    from wolfrat import admin_commands as ac
    manual_mode.state.reset()
    chat_out.route.reset()
    ac.set_extended_chat(False)
    real = app_module._admin_dispatcher

    class Dispatcher:
        def __init__(self, owner):
            self.owner = owner

        def submit(self, operation, *, context, policy, on_success, on_failure, **_kw):
            if context != "Console chat":
                return real(self.owner).submit(operation, context=context, policy=policy,
                                               on_success=on_success, on_failure=on_failure)
            try:
                result = operation()
            except Exception as error:
                if on_failure is not None:
                    on_failure(str(error))
                return None
            if on_success is not None:
                on_success(result)
            return None

    monkeypatch.setattr(app_module, "_admin_dispatcher", Dispatcher)
    yield
    manual_mode.state.reset()
    chat_out.route.reset()
    ac.set_extended_chat(False)


def make(qapp):
    from wolfrat.app import ConsoleTab
    server = FakeServer()
    tab = ConsoleTab(server)
    keep.append(tab)
    return tab, server


def answer(server, accepted=True, command="X"):
    server.pending.pop(0).set_result(SimpleNamespace(accepted=accepted, command=command, replies=("OK",)))


def lines(tab):
    return tab.console.toPlainText().splitlines()


def test_enter_twice_sends_once(qapp):
    tab, server = make(qapp)
    tab.cmd_input.setText("MISSION CYCLE")
    tab._send_command()
    tab._send_command()                 # second Enter while the first is on its way
    assert server.sent == ["MISSION CYCLE"]
    assert not tab.cmd_input.isEnabled() and not tab.send_btn.isEnabled()
    answer(server)
    settle(qapp)
    assert tab.cmd_input.isEnabled() and tab.cmd_input.text() == ""


def test_the_same_text_again_within_a_second_is_ignored(qapp):
    tab, server = make(qapp)
    tab.cmd_input.setText("MISSION REMOVE 1")
    tab._send_command()
    answer(server)
    settle(qapp)
    tab.cmd_input.setText("MISSION REMOVE 1")      # key repeat put it straight back
    tab._send_command()
    assert server.sent == ["MISSION REMOVE 1"]


def test_a_failure_opens_the_box_again_and_keeps_the_text(qapp):
    tab, server = make(qapp)
    tab.cmd_input.setText("PLAYER PUNT 3")
    tab._send_command()
    server.pending.pop(0).set_exception(ConnectionError("link dropped"))
    settle(qapp)
    assert tab.cmd_input.isEnabled() and tab.cmd_input.text() == "PLAYER PUNT 3"


def test_a_server_refusal_is_said_once_and_the_text_kept(qapp):
    tab, server = make(qapp)
    tab.cmd_input.setText("SET nosuch 1")
    tab._send_command()
    answer(server, accepted=False)
    settle(qapp)
    refused = [line for line in lines(tab) if "refused" in line]
    assert len(refused) == 1
    assert not any("rejected" in text for text in server.logged)
    assert tab.cmd_input.text() == "SET nosuch 1"


def test_refused_commands_never_look_sent_and_use_plain_words(qapp):
    tab, server = make(qapp)
    for text, words in (("PLAYER KICK 3", "PLAYER PUNT"), ("GOTO 3", "Missions tab"),
                        ("CHAT SEND " + "word " * 30, "Too many words"), ("QUIT", "never sent")):
        tab.cmd_input.setText(text)
        tab._send_command()
        assert words in lines(tab)[-1], (text, lines(tab)[-1])
        assert lines(tab)[-1].split("] ", 1)[1].startswith("Not sent:")
    assert server.sent == []


def test_a_console_chat_line_goes_out_through_say_public_as_typed(qapp, chat_now):
    # 03-console 10: one send path; typed by the owner = exactly as typed (KEEP).
    tab, server = make(qapp)
    tab.cmd_input.setText("CHAT SEND <c40e040>server restarts in 5")
    tab._send_command()
    assert server.chat == ["<c40e040>server restarts in 5"]
    assert server.sent == []                      # not the raw execute path
    assert "Sent to all players" in lines(tab)[-1]
    assert tab.cmd_input.isEnabled() and tab.cmd_input.text() == ""


def test_a_plain_console_chat_line_gets_no_colour_added(qapp, chat_now):
    from wolfrat import admin_commands as ac
    ac.set_extended_chat(True)
    tab, server = make(qapp)
    tab.cmd_input.setText("CHAT SEND hello all")
    tab._send_command()
    assert server.chat == ["hello all"]           # KEEP: the default colour is Dale's call


def test_a_console_chat_line_is_never_held_in_manual_mode(qapp, chat_now):
    from wolfrat import manual_mode
    tab, server = make(qapp)
    manual_mode.state.choose(manual_mode.MANUAL)
    assert manual_mode.quiet()
    tab.cmd_input.setText("CHAT SEND typed by the owner")
    tab._send_command()
    assert server.chat == ["typed by the owner"]


def test_an_empty_console_chat_line_is_refused_and_the_box_opens(qapp, chat_now):
    tab, server = make(qapp)
    tab.cmd_input.setText("CHAT SEND")
    tab._send_command()
    assert server.chat == [] and server.sent == []
    assert "Not sent" in lines(tab)[-1]
    assert tab.cmd_input.isEnabled() and tab.cmd_input.text() == "CHAT SEND"


def test_a_failed_console_chat_line_keeps_the_text(qapp, chat_now):
    tab, server = make(qapp)

    def broken(_message):
        raise ConnectionError("link dropped")
    server.send_chat = broken
    tab.cmd_input.setText("CHAT SEND hello")
    tab._send_command()
    assert "Not sent: link dropped" in lines(tab)[-1]
    assert tab.cmd_input.isEnabled() and tab.cmd_input.text() == "CHAT SEND hello"


def test_two_pasted_lines_are_refused_at_the_box(qapp):
    tab, server = make(qapp)
    tab.cmd_input.setText("MISSION CYCLE\nPLAYER PUNT 3")
    tab._send_command()
    assert server.sent == []
    assert "2 lines" in lines(tab)[-1]


def test_cmd_answers_carry_the_silent_no_op_note(qapp):
    tab, server = make(qapp)
    tab.cmd_input.setText("CMD nosuchcommand 1")
    tab._send_command()
    answer(server)
    settle(qapp)
    assert "[CMD nosuchcommand 1] Note: the server says OK to every CMD command" in lines(tab)[-1]


def test_mission_add_outside_a_round_is_flagged(qapp):
    tab, server = make(qapp)
    server.game_state = {"mode": "Menus"}
    tab.cmd_input.setText("MISSION ADD TD-Test.bms")
    tab._send_command()
    answer(server)
    settle(qapp)
    assert "not in a round" in lines(tab)[-1]


def test_better_console_hides_only_the_quiet_lines(qapp):
    tab, _server = make(qapp)
    tab.log("__QUIET__>> player_list")
    tab.log("<< PLAYER LIST = something typed")
    assert len(lines(tab)) == 1
    tab.better_console_cb.setChecked(False)
    tab.log("__QUIET__>> player_list")
    assert lines(tab)[-1].endswith(">> player_list")


def test_raw_answers_are_labelled_with_their_command():
    from wolfrat.protocol import ServerManager
    manager = ServerManager.__new__(ServerManager)
    import threading
    manager._lock = threading.RLock()
    manager._session = None
    said = []
    manager._log = said.append
    done = Future()
    done.set_result(SimpleNamespace(accepted=True, command="MISSION LIST",
                                    replies=("OK - Entry Added\n",)))
    manager._observe_raw_result(done)
    assert said == ["<< [MISSION LIST] OK - Entry Added"]


def test_the_dispatcher_writes_no_success_debug_lines(monkeypatch, qapp):
    from wolfrat import protocol
    from wolfrat.qt_dispatcher import CompletionPolicy, QtAdminDispatcher
    written = []
    monkeypatch.setattr(protocol, "wire_log", written.append)
    bridge = QtAdminDispatcher(error_sink=lambda _m: None)
    keep.append(bridge)
    done = Future()
    done.set_result(SimpleNamespace(accepted=True, verified=True))
    got = []
    bridge.submit(lambda: done, context="Kick", policy=CompletionPolicy.ACCEPTED, on_success=got.append)
    settle(qapp)
    assert got and not [line for line in written if "[DISPATCH]" in line]
