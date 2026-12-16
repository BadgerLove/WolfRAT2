"""Second review of the shared core (review-1215 verify, core-r2): the smaller
new faults, each against the real code."""

import json
import time
import types

import pytest

from wolfrat import safe_store


@pytest.fixture(autouse=True)
def fresh_store():
    safe_store.reset()
    safe_store.set_logger(lambda _line: None)
    yield
    safe_store.reset()


# ---- N-S11: a hand-edited wrong kind no longer takes a panel down ----------------------

@pytest.mark.parametrize("saved", [
    {"mode": ["wolfrat"]},                           # unhashable: used to raise TypeError
    {"mode": {"x": 1}},
    {"trigger": "Infinity"},
    {"trigger": 1e999},                              # json: Infinity -> OverflowError
])
def test_auto_balance_panel_opens_with_a_wrong_value(qtbot, tmp_path, saved):
    pytest.importorskip("PyQt6")
    from wolfrat.auto_balance import MODE_OFF
    from wolfrat.auto_balance_panel import SETTINGS_FILE, AutoBalancePanel
    text = json.dumps(saved).replace("1e+999", "Infinity").replace('"Infinity"', "Infinity")
    (tmp_path / SETTINGS_FILE).write_text(text, encoding="utf-8")
    panel = AutoBalancePanel(str(tmp_path), say=lambda _t: None, move=lambda *_a: None,
                             set_jo_balance=lambda _on: None)
    qtbot.addWidget(panel)
    if "mode" in saved:
        assert panel.mode == MODE_OFF


def test_scoreboard_time_panel_opens_with_an_endless_number(qtbot, tmp_path):
    pytest.importorskip("PyQt6")
    from wolfrat import scoreboard_time_panel as stp
    (tmp_path / stp.SETTINGS_FILE).write_text('{"enabled": true, "seconds": Infinity}',
                                              encoding="utf-8")
    panel = stp.ScoreboardTimePanel(str(tmp_path))
    qtbot.addWidget(panel)
    assert panel.timer.seconds == stp.DEFAULT_SECONDS
    panel._clock.stop()


# ---- C14: "false" typed by hand is not true --------------------------------------------

def test_first_blood_announced_false_as_text_is_false(tmp_path):
    from wolfrat.first_blood_state import FirstBloodStore
    path = tmp_path / "wolfrat_first_blood_map.json"
    path.write_text(json.dumps({"map": "A.bms", "announced": "false", "pid": 1e999}),
                    encoding="utf-8")
    store = FirstBloodStore(path)
    assert store._load() is None or store._load().announced is False   # 1e999 pid: nothing, no crash
    path.write_text(json.dumps({"map": "A.bms", "announced": "false"}), encoding="utf-8")
    assert FirstBloodStore(path)._load().announced is False


def test_map_weapons_manual_false_as_text_is_false(tmp_path):
    from wolfrat.map_weapons import MapWeaponsKeeper
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"map": "A.bms", "at": time.time(), "manual": "false"}),
                    encoding="utf-8")
    keeper = types.SimpleNamespace(_state_path=str(path), STATE_LABEL="state",
                                   STATE_SECONDS=MapWeaponsKeeper.STATE_SECONDS)
    assert MapWeaponsKeeper._load_state(keeper, time.time) == ("A.bms", False)


# ---- C17: a near-miss download size reads as two different numbers -------------------

def test_a_near_miss_size_is_said_in_bytes():
    from wolfrat import update_swap
    with pytest.raises(update_swap.BadDownload) as caught:
        update_swap.check_download(head=b"MZ" + b"\0" * 62, got=6_000_100,
                                   expected_size=6_000_000)
    assert "6,000,100 bytes, the update is 6,000,000 bytes" in str(caught.value)
    with pytest.raises(update_swap.BadDownload) as caught:
        update_swap.check_download(head=b"MZ", got=5_000_000, expected_size=6_000_000)
    assert "(5.0 MB, the update is 6.0 MB)" in str(caught.value)


# ---- C2 / C3: colour on every piece, and a code that colours nothing --------------------

@pytest.fixture
def long_chat():
    from wolfrat import admin_commands
    admin_commands.set_extended_chat(True)
    yield
    admin_commands.set_extended_chat(False)


def test_every_piece_of_a_split_coloured_line_is_coloured(long_chat):
    from wolfrat import protocol
    message = "<c40c0ff>Look at this " + "x" * 115 + " and more words after it"
    pieces = protocol.split_chat(message)
    assert len(pieces) >= 2
    assert all(protocol._CHAT_TAG_RE.search(piece) for piece in pieces), pieces
    assert all(len(piece) <= protocol.chat_limit() for piece in pieces)
    joined = "".join(protocol._CHAT_TAG_RE.sub("", p).replace(" ", "") for p in pieces)
    assert joined == "Lookatthis" + "x" * 115 + "andmorewordsafterit"


def test_a_line_whose_only_code_colours_nothing_is_not_coloured():
    from wolfrat import chat_out
    assert not chat_out.has_colour("Welcome to the server<c00ff00>")
    assert not chat_out.has_colour("Welcome<co> to the server")
    assert chat_out.has_colour("<c00ff00>Welcome")
    assert chat_out.coloured("Welcome<c00ff00>", chat_out.INFO).startswith("<c")
    assert chat_out.coloured("Welcome<c00ff00>", chat_out.INFO) != "Welcome<c00ff00>"


# ---- C4: a Map Weapons job queued just before Manual mode is not sent after it ----------

def _drain(keeper):
    import threading
    keeper._closed = False
    worker = threading.Thread(target=keeper._run, daemon=True)
    worker.start()
    time.sleep(0.3)
    keeper.close()
    worker.join(5)
    assert not worker.is_alive()


def test_map_weapons_worker_checks_manual_mode_before_sending(tmp_path, monkeypatch):
    from tests.test_map_weapons import FakeServer, keeper, western_rule
    from wolfrat import manual_mode
    from wolfrat import map_weapons as mw
    monkeypatch.setattr(mw, "RETRY_SECONDS", 0)
    monkeypatch.setattr(mw, "RECHECK_SECONDS", 0)
    manual_mode.state.reset()
    try:
        server = FakeServer()
        k = keeper(tmp_path, server, rules=[western_rule()])
        k._ask("TD-Western.bms", "new map")              # queued while Full ...
        manual_mode.state.begin_connect("77.68.4.198", 4000)
        manual_mode.state.resolve(False)
        manual_mode.state.choose(manual_mode.MANUAL)     # ... then Manual mode
        _drain(k)
        assert server.commands == []
        k._ask("TD-Western.bms", "Apply now")            # the owner's click still goes
        _drain(k)
        assert server.commands
    finally:
        manual_mode.state.reset()


# ---- C5: Balance Teams / Mix lines go through the chat helper when it is loaded -------

def test_mix_lines_use_the_chat_helper_when_it_is_ready():
    from wolfrat import chat_out, protocol
    sent = []
    chat_out.route.ready = lambda: True
    chat_out.route.players = lambda: ["Ham"]
    chat_out.route.line = lambda name, text, everyone: sent.append((name, text)) or True
    try:
        manager = protocol.ServerManager()
        admin = []
        manager.send_chat = lambda message, quiet=False: admin.append(message)
        result = manager._say_tone("Mixing teams: Ham, Bob", chat_out.ADMIN).result()
        assert result.accepted and result.verified
        assert admin == [] and sent and sent[0][1].startswith("<c")
        chat_out.route.ready = lambda: False                 # helper not loaded: admin chat
        manager._say_tone("Teams shuffled! Good luck all.", chat_out.ADMIN)
        assert len(admin) == 1
    finally:
        chat_out.route.reset()


# ---- C6: !stats, rank-up lines and rank names keep accents the game can show ----------

def test_career_chat_text_keeps_the_games_own_letters():
    from wolfrat import career
    assert career.chat_safe("Z\u00e9nek") == "Z\u00e9nek"
    assert career.chat_safe("G\u00e9n\u00e9ral  \u2019x\u2019") == "G\u00e9n\u00e9ral 'x'"
    assert career.chat_safe("\u4e2d") == "?"
    ranks = career.build_ranks([("G\u00e9n\u00e9ral", 0)])
    assert ranks[0].name == "G\u00e9n\u00e9ral"


# ---- C10: a password with a curly quote is refused in words that say so -----------------

def test_a_curly_quote_password_is_refused_plainly():
    from wolfrat import admin_commands
    with pytest.raises(ValueError) as caught:
        admin_commands._setting_value("ServerPassword", "it\u2019s")
    assert "can only hold plain letters" in str(caught.value)
    assert "changes" not in str(caught.value)


# ---- N-S3: names saved by an older WolfRAT with the replacement mark -------------------

def test_an_old_accented_name_ban_still_matches_the_player():
    from wolfrat import ban_rules
    assert ban_rules.name_matches("Z\ufffdnek", "Z\u00e9nek")
    assert ban_rules.name_matches("z\ufffdnek", "Z\u00c9NEK")
    assert ban_rules.name_matches("Z\ufffd*", "Z\u00e9nek")
    assert not ban_rules.name_matches("Z\ufffdnek", "Zenek")         # a plain letter is not it
    assert not ban_rules.name_matches("Z\ufffdnek", "Z\u00e9\u00e9nek")
    assert ban_rules.name_matches("Zenek", "zenek") and not ban_rules.name_matches("Zenek", "Z\u00e9nek")


def test_an_old_marked_moderator_name_is_reported_not_matched(qtbot, tmp_path):
    from wolfrat.app import MissionsStore, ModsTab
    from wolfrat.mod_ranks import ADMIN
    from wolfrat.runtime import DesktopRuntime
    from tests.test_own_chat_lines import FakeServer
    rt = DesktopRuntime.isolated(tmp_path)
    (tmp_path / "wolfrat_mods.json").write_text(json.dumps(
        {"mods": ["Z\ufffdnek"], "mod_ranks": {"Z\ufffdnek": ADMIN}}), encoding="utf-8")
    tab = ModsTab(FakeServer(), MissionsStore(rt), rt)
    qtbot.addWidget(tab)
    notes = [p.message for p in safe_store.problems()]
    assert any("Z\ufffdnek" in m and "add them again" in m for m in notes), notes
    assert "z\u00e9nek" not in tab.mods
