"""tabs-server round 2 (verifier 2026-12-16, verify/server-maps*.md): NF2, NF3,
03-console 8 and 11.  01-10 is in test_lag_comp_panel.py, 02-8 in
test_now_playing_review1215.py, 06-settings 4 in test_options_tab_review1215.py."""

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


# ---- NF2: the phone's vote numbers are the game's -----------------------------------
class _Timer:
    def remainingTime(self):
        return 30000


class _Mods:
    """A running !vote / !skip as ModsTab holds it."""

    def __init__(self, kind, total, threshold, voters, on_server):
        self._vote_active = kind == "map"
        self._skip_active = kind == "skip"
        self._vote_map_name = "AS-Somewhere"
        self._vote_total = self._skip_total = total
        self._vote_threshold = self._skip_threshold = threshold
        self._vote_voters = self._skip_voters = set(voters)
        self._vote_timer = self._skip_timer = _Timer()
        self.server = SimpleNamespace(players=[{"name": n} for n in on_server])

    def _on_server(self, names):
        from wolfrat.app import ModsTab
        return ModsTab._on_server(self, names)


def _phone_vote(qapp, mods):
    from wolfrat.web_bridge import PhoneBridge
    window = SimpleNamespace(mods_tab=mods, map_voting_tab=None, runtime=None)
    bridge = PhoneBridge(window, None)
    keep.append(bridge)
    return bridge._vote_state()


@pytest.mark.parametrize("kind", ["map", "skip"])
@pytest.mark.parametrize("total, threshold, needed", [
    (4, 75, 3), (10, 60, 6), (20, 75, 15), (10, "60", 6), (10, 100, 9),
])
def test_the_phone_asks_for_the_same_number_as_the_game(qapp, kind, total, threshold, needed):
    from wolfrat.app import votes_needed
    mods = _Mods(kind, total, threshold, [], [])
    state = _phone_vote(qapp, mods)
    assert state["kind"] == kind
    assert state["needed"] == needed == votes_needed(total, threshold)


@pytest.mark.parametrize("kind", ["map", "skip"])
def test_the_phone_counts_only_voters_still_on_the_server(qapp, kind):
    mods = _Mods(kind, 4, 75, ["ham", "dale", "gone"], ["Ham", "Dale", "Mako"])
    assert _phone_vote(qapp, mods)["votes"] == 2


# ---- NF3: a raw command that would lose a character -----------------------------------
@pytest.mark.parametrize("text", [
    "CMD say gg \U0001F600", "CHAT SEND привет",
    "PLAYER PUNT 3 ☃",
])
def test_raw_commands_with_a_character_the_game_has_no_letter_for_are_refused(text):
    from wolfrat import admin_commands
    with pytest.raises(ValueError, match="no letter for"):
        admin_commands.raw_command(text)


@pytest.mark.parametrize("text", [
    "CHAT SEND dobry wieczór",           # Latin-1: one byte, sent as it is
    "CHAT SEND “hi”",               # curly quotes fold to plain ones
    "CHAT SEND is it? yes",                   # a typed '?' is the owner's own
])
def test_raw_commands_that_fold_cleanly_still_go(text):
    from wolfrat import admin_commands
    admin_commands.raw_command(text)


class _ConsoleServer:
    def __init__(self):
        self.is_connected = True
        self.sent, self.logged, self.pending = [], [], []
        self.game_state = {}

    def _log(self, text):
        self.logged.append(text)

    def execute_raw(self, text):
        self.sent.append(text)
        future = Future()
        self.pending.append(future)
        return future


def _console(qapp, prefs=None):
    from wolfrat.app import ConsoleTab
    server = _ConsoleServer()
    tab = ConsoleTab(server, prefs_path=prefs)
    keep.append(tab)
    return tab, server


def _lines(tab):
    return tab.console.toPlainText().splitlines()


def test_the_console_refuses_an_emoji_and_says_why(qapp):
    tab, server = _console(qapp)
    tab.cmd_input.setText("CMD say gg \U0001F600")
    tab._send_command()
    assert server.sent == []
    assert "Not sent:" in _lines(tab)[-1] and "'?'" in _lines(tab)[-1]
    assert tab.cmd_input.isEnabled() and tab.cmd_input.text() == "CMD say gg \U0001F600"


def test_the_console_says_what_was_sent_when_a_quote_was_folded(qapp):
    tab, server = _console(qapp)
    tab.cmd_input.setText("SET servername “FMJ”")
    tab._send_command()
    assert server.sent == ["SET servername “FMJ”"]     # the session folds it on the way
    assert any('sent as: SET servername "FMJ"' in line for line in _lines(tab))


def test_a_plain_command_gets_no_sent_as_line(qapp):
    tab, server = _console(qapp)
    tab.cmd_input.setText("PLAYER LIST")
    tab._send_command()
    assert not any("sent as" in line for line in _lines(tab))


# ---- 03-11: QUERY / EVENTLOG ----------------------------------------------------------
@pytest.mark.parametrize("word", ["QUERY", "EVENTLOG", "query", "EventLog x"])
def test_query_and_eventlog_are_refused(word):
    from wolfrat import admin_commands
    with pytest.raises(ValueError, match="not an admin command"):
        admin_commands.raw_command(word)


def test_the_console_refuses_query_in_plain_words(qapp):
    tab, server = _console(qapp)
    tab.cmd_input.setText("QUERY")
    tab._send_command()
    assert server.sent == []
    assert "not admin commands" in _lines(tab)[-1] and "GET GAMESTATE" in _lines(tab)[-1]


def test_the_read_only_list_no_longer_names_them():
    from wolfrat import admin_commands
    assert admin_commands.raw_command("GET GAMESTATE").mutating is False
    assert admin_commands.raw_command("CHAT GET").mutating is False


# ---- 03-8: the Better Console tick is kept ---------------------------------------------
def test_better_console_tick_is_saved_and_read_back(qapp, tmp_path):
    prefs = tmp_path / "wolfrat_console.json"
    tab, _server = _console(qapp, prefs)
    assert tab.better_console_cb.isChecked()           # first run: on, as before
    tab.better_console_cb.setChecked(False)
    assert prefs.exists()
    again, _server = _console(qapp, prefs)
    assert again.better_console_cb.isChecked() is False
    again.better_console_cb.setChecked(True)
    third, _server = _console(qapp, prefs)
    assert third.better_console_cb.isChecked() is True


def test_a_damaged_console_file_keeps_the_default(qapp, tmp_path):
    prefs = tmp_path / "wolfrat_console.json"
    prefs.write_text('{"better_console": "sometimes"}', encoding="utf-8")
    tab, _server = _console(qapp, prefs)
    assert tab.better_console_cb.isChecked() is True


def test_the_main_window_gives_the_console_its_file():
    import inspect
    from wolfrat import app as app_module
    source = inspect.getsource(app_module)
    assert 'prefs_path=self.runtime.path("wolfrat_console.json")' in source
