"""!mycmd / !mmr / the private welcome when the private-line helper is not in
the server (2026-12-16: on NY the TAC mod's onHook light switch sync holds the
game call the helper needs, and !mycmd said nothing at all).

The answer then comes from a small table of fixed lines WolfRAT writes into
the server script's whisper block (whisper.py), or a short "can't send that
privately" so the player is not met with silence; never public chat."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

from tests.test_mycmd import rig_with  # noqa: E402
from tests.test_whisper import Clock, FakeServer  # noqa: E402
from wolfrat import chat_out, manual_mode, mycmd, private_welcome, server_wac, weather, whisper  # noqa: E402
from wolfrat.app import MainWindow  # noqa: E402
from wolfrat.mod_ranks import ADMIN  # noqa: E402


# ---- the Mods tab ---------------------------------------------------------------

def no_helper_rig(tmp_path, fallback=True, note=True):
    rig = rig_with(tmp_path)
    rig.tab.private_line = lambda name, text: False           # the helper is not in the server
    rig.fallback, rig.notes = [], []
    rig.tab.private_fallback = lambda name, lines: rig.fallback.append((name, list(lines))) or fallback
    rig.tab.private_note = lambda name: rig.notes.append(name) or note
    rig.tab.private_status = lambda: "Private lines ... are not available: TAC onHook."
    return rig


def log_lines(rig):
    return [rig.tab.mod_log.item(i).text() for i in range(rig.tab.mod_log.count())]


def test_mycmd_falls_back_to_the_scripts_fixed_lines(tmp_path):
    rig = no_helper_rig(tmp_path)
    rig.tab._check_mod_command("Ham: !mycmd")
    assert rig.said == []                                      # never public
    assert [name for name, _ in rig.fallback] == ["ham"] and rig.notes == []
    lines = rig.fallback[0][1]
    assert lines == mycmd.reply_lines(rig.tab.roster.rank_of("Ham"),
                                      list(mycmd.PLAYER_COMMANDS), whisper.LINE_LIMIT)
    assert all(len(line) <= whisper.LINE_LIMIT for line in lines) and len(lines) <= 3
    assert any("!mycmd from ham: sent from the server script" in line for line in log_lines(rig))


def test_mycmd_not_in_the_running_table_gets_the_short_note(tmp_path):
    rig = no_helper_rig(tmp_path, fallback=False)
    rig.tab._check_mod_command("Ham: !mycmd")
    assert rig.notes == ["ham"] and rig.said == []
    assert any("can't send that privately" in line and "TAC onHook" in line
               for line in log_lines(rig))


def test_nothing_possible_says_why_on_the_mods_page(tmp_path):
    rig = no_helper_rig(tmp_path, fallback=False, note=False)
    rig.tab._check_mod_command("Ham: !mycmd")
    assert rig.said == []
    assert any("nothing said" in line and "TAC onHook" in line for line in log_lines(rig))


def test_mycmd_through_the_helper_never_touches_the_fallback(tmp_path):
    rig = no_helper_rig(tmp_path)
    sent = []
    rig.tab.private_line = lambda name, text: sent.append(text) or True
    rig.tab._check_mod_command("Ham: !mycmd")
    assert sent and rig.fallback == [] and rig.notes == []


def test_mmr_gets_only_the_note_its_number_cannot_be_in_the_script(tmp_path):
    rig = no_helper_rig(tmp_path)
    rig.tab.match_records_panel = SimpleNamespace(
        mmr_reply=lambda name: ["<c40c0ff>Your rating: 1116 (12 rounds)"], has_ratings=lambda: True)
    rig.tab._check_mod_command("Ham: !mmr")
    assert rig.fallback == [] and rig.notes == ["ham"] and rig.said == []


# ---- the table and the fallback (MainWindow) --------------------------------------

class Window:
    """The MainWindow parts the fixed lines use, on stand-ins."""
    PRIVATE_NOTE = MainWindow.PRIVATE_NOTE
    _fixed_lines = staticmethod(MainWindow._fixed_lines)
    _welcome_fixed_lines = MainWindow._welcome_fixed_lines
    _mycmd_fixed_lines = MainWindow._mycmd_fixed_lines
    _private_table = MainWindow._private_table
    _private_table_refresh = MainWindow._private_table_refresh
    _private_fallback = MainWindow._private_fallback
    _private_note = MainWindow._private_note

    def __init__(self, tmp_path, ready=False, problem="another program ... (binkw32.dll)",
                 welcome=None, folder=None, memory=None):
        rig = rig_with(tmp_path)
        self.mods_tab = rig.tab
        self.rank_tone = SimpleNamespace(ready=lambda: ready, problem=problem)
        settings = private_welcome.Settings(enabled=welcome is not None,
                                            lines=list(welcome or []) + ["", "", ""])
        self.messages_tab = SimpleNamespace(private_welcome=SimpleNamespace(settings=settings))
        self.weather_tab = SimpleNamespace(_server_dir=lambda: str(folder or ""))
        self.logged = []
        self.server_tab = SimpleNamespace(log=self.logged.append)
        self.whisperer = whisper.Whisperer(lambda: memory, Clock())


@pytest.fixture(autouse=True)
def full_mode(monkeypatch):
    monkeypatch.setattr(manual_mode, "quiet", lambda: False)
    monkeypatch.setattr(manual_mode, "held", lambda *a, **k: False)


def test_no_table_while_the_helper_works_or_its_state_is_not_known(tmp_path, monkeypatch):
    assert Window(tmp_path / "a", ready=True)._private_table() == ()
    assert Window(tmp_path / "b", problem="")._private_table() is None      # starting
    monkeypatch.setattr(manual_mode, "quiet", lambda: True)
    assert Window(tmp_path / "c")._private_table() is None                  # Manual mode


def test_the_table_holds_the_note_the_player_list_and_each_rank(tmp_path):
    w = Window(tmp_path)
    table = w._private_table()
    keys = [key for key, _ in table]
    assert keys[:2] == ["note", "mycmd"] and "mycmd Moderator" in keys
    assert f"mycmd {ADMIN}" in keys and "mycmd Guest" in keys
    for _key, lines in table:
        assert whisper.entry_problem(lines) is None            # 63 a line, plain letters, <= 3
        assert all(line.startswith("<c") for line in lines)    # coloured, never white
        assert all(len(line.split()) <= 23 for line in lines)
    assert dict(table)["note"] == (f"<c{chat_out.TONES[chat_out.REPLY]}>{MainWindow.PRIVATE_NOTE}",)


def test_more_ranks_than_flags_keep_the_first_and_the_rest_get_the_note(tmp_path):
    w = Window(tmp_path)
    for i in range(10):
        w.mods_tab.roster.add_rank(f"Rank{i}")
    assert len(w._private_table()) == len(whisper.TABLE_SAY_FLAGS)


def test_end_to_end_the_fixed_mycmd_reaches_the_player(tmp_path):
    folder = tmp_path / "server"
    folder.mkdir()
    weather.install_addon(folder)
    whisper.install(folder)                                    # the block, linked server
    server = FakeServer(["Ham", "Bob"])
    w = Window(tmp_path / "w", folder=folder, memory=server)
    w._private_table_refresh()                                 # written; live from the next map
    number, table = whisper.read_table(folder)
    assert table and number and w.logged and "next map" in w.logged[0]
    assert weather.addon_installed(folder)
    rank = w.mods_tab.roster.rank_of("Ham")
    lines = mycmd.reply_lines(rank, list(mycmd.PLAYER_COMMANDS), whisper.LINE_LIMIT)
    assert not w._private_fallback("Ham", lines, "Private reply")   # this map: not compiled yet
    server.table = table                                       # the next map compiles it
    for _ in range(3):
        w.whisperer.tick()
        server.script_run()
        w.whisperer._clock.now += whisper.PROBE_SECONDS
    w.whisperer.tick()
    assert w._private_fallback("Ham", lines, "Private reply")
    server.script_run()
    assert [text for _name, text in server.said] == list(w._fixed_lines(lines, chat_out.REPLY))
    # helper back: the table comes out again, the rest of the file is kept
    w.rank_tone = SimpleNamespace(ready=lambda: True, problem="")
    w._private_table_refresh()
    assert whisper.read_table(folder) == (0, ()) and weather.addon_installed(folder)
    assert "taken out" in w.logged[-1]


def test_an_unlinked_server_folder_is_never_written(tmp_path):
    folder = tmp_path / "server"
    folder.mkdir()
    w = Window(tmp_path / "w", folder=folder)
    w._private_table_refresh()
    assert not (folder / server_wac.FILENAME).exists()


def test_manual_mode_holds_the_fallback_like_the_helper(tmp_path, monkeypatch):
    w = Window(tmp_path)
    sent = []
    w.whisperer = SimpleNamespace(whisper_lines=lambda name, lines: sent.append(name) or True)
    monkeypatch.setattr(manual_mode, "held", lambda *a, **k: True)
    assert not w._private_fallback("Ham", ["x"], "Private reply") and sent == []
    assert not w._private_note("Ham", "Private reply")


# ---- the private welcome ----------------------------------------------------------

def test_the_welcome_goes_in_only_if_the_script_can_carry_it():
    on = lambda *lines: private_welcome.Settings(enabled=True, lines=list(lines) + ["", ""])  # noqa: E731
    assert private_welcome.script_lines(on("Welcome to FMJ!")) == (
        f"<c{chat_out.TONES[chat_out.WELCOME]}>Welcome to FMJ!",)
    assert private_welcome.script_lines(on("Welcome, {player}!")) == ()       # a name: can't
    assert private_welcome.script_lines(on("x" * 60)) == ()                    # 60 + colour > 63
    assert private_welcome.script_lines(private_welcome.Settings(lines=["Hi", "", ""])) == ()  # off


def test_the_welcome_page_falls_back_and_says_why(qtbot, tmp_path):
    from wolfrat.private_welcome_panel import PrivateWelcomePanel
    logs = []
    panel = PrivateWelcomePanel(str(tmp_path / "pw.json"), lambda: "", log=logs.append)
    qtbot.addWidget(panel)
    panel.settings = private_welcome.Settings(enabled=True, lines=["Welcome to FMJ!", "", ""])
    panel.send_private = lambda name, text: False
    fell_back = []
    panel.send_fallback = lambda name: fell_back.append(name) or True
    panel.helper_status = lambda: "Not available: the TAC mod's onHook holds the call."
    assert panel._send_to("Bob")
    assert fell_back == ["Bob"] and "server's script" in logs[-1]
    panel._show_state()
    text = panel.state_lbl.text()
    assert "TAC mod's onHook" in text and "same PC" not in text
    assert "from the next map" in text
    panel.settings = private_welcome.Settings(enabled=True, lines=["Hi {player}!", "", ""])
    panel._show_state()
    assert "{player}" in panel.state_lbl.text()
