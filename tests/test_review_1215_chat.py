"""Review 2026-12-15, core-chat fixes (17-core patterns 3, 6 and 10; 06 M1-M4).

* Pattern 10: text outside plain English reaches the game (wire_text): names
  read from the server go back byte for byte, typed curly quotes / long
  dashes are made plain, and every caller handles a refused line.
* Pattern 3: one send helper (app.say_public) gives every WolfRAT line a
  colour, keeps 59 / 118 characters and 23 words a line, and carries the
  colour onto a second piece.
* Pattern 6: Manual mode backstop at the send / act layer, plus M1 (running
  votes), M2 (idle kick), M3 (match records) and M4 (the question's text).

Offscreen Qt, fake servers only; nothing connects anywhere.
"""
import os
import sys
import tempfile

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from wolfrat import admin_commands as ac  # noqa: E402
from wolfrat import app as app_module  # noqa: E402
from wolfrat import chat_out, manual_mode, mmr_core, wire_text  # noqa: E402
from wolfrat.admin_session import RetailAdminSession  # noqa: E402
from wolfrat.manual_mode import FULL, MANUAL  # noqa: E402
from wolfrat.protocol import _split_chat_message, split_chat  # noqa: E402
from wolfrat.runtime import DesktopRuntime  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture(autouse=True)
def clean_state():
    manual_mode.state.reset()
    chat_out.route.reset()
    ac.set_extended_chat(False)
    yield
    manual_mode.state.reset()
    chat_out.route.reset()
    ac.set_extended_chat(False)


def go_manual():
    manual_mode.state.begin_connect("77.68.4.198", 4010)
    manual_mode.state.resolve(False)
    manual_mode.state.choose(MANUAL)


# ==== pattern 10: wire_text ==========================================================

def test_every_server_byte_reads_as_one_character_and_goes_back_exactly():
    raw = bytes(range(1, 256))
    assert wire_text.from_wire(raw).encode(wire_text.CODEC) == raw
    assert RetailAdminSession._decode_text(b"Z\xe9nek\x00") == "Z\xe9nek"


def test_typed_typography_is_made_plain_and_accents_the_game_has_stay():
    assert wire_text.fold("Dale’s “server” — wait…") == "Dale's \"server\" - wait..."
    assert wire_text.fold("Paweł Łukasz") == "Pawel Lukasz"
    assert wire_text.fold("Jos\xe9 M\xfcller") == "Jos\xe9 M\xfcller"          # Latin-1: kept
    assert wire_text.fold("Šime Őrs") == "Sime Ors"                   # no byte: accent dropped
    assert wire_text.fold("a b") == "a b"
    assert wire_text.fold("☃") == "?"
    assert wire_text.to_wire("Paweł") == b"Pawel"
    with pytest.raises(ValueError):
        wire_text.to_wire("two\nlines")


def test_words_split_where_the_game_splits():
    assert wire_text.words("a b\tc\xa0d") == ["a", "b", "c", "d"]
    assert wire_text.words("Bob\x85x") == ["Bob\x85x"]           # 0x85 stays inside a word
    assert wire_text.lines("one\r\ntwo\x85still two\nthree") == ["one", "two\x85still two", "three"]


def test_the_owner_is_told_what_will_be_sent():
    assert wire_text.problem("plain words") == ""
    assert wire_text.problem("Jos\xe9") == ""
    note = wire_text.problem("Visit Dale’s site")
    assert "Visit Dale's site" in note and "’" in note


def test_a_name_read_from_the_server_goes_back_byte_for_byte():
    name = wire_text.from_wire(b"Z\xe9nek")
    chunks = _split_chat_message(f"Welcome {name}!")
    spec = ac.AdminCommands.send_chat(chunks[0])
    assert RetailAdminSession._validate_command(spec.text) == b"CHAT SEND Welcome Z\xe9nek!"
    raw_name = wire_text.from_wire(b"\x8aime")
    assert RetailAdminSession._validate_command(
        ac.AdminCommands.send_chat(_split_chat_message(raw_name)[0]).text) == b"CHAT SEND \x8aime"


def test_curly_quotes_and_long_dashes_are_sent_not_refused():
    assert split_chat("Welcome to Dale’s server — enjoy…") == (
        "Welcome to Dale's server - enjoy...",)
    assert ac.raw_command("CHAT SEND it’s ok").text == "CHAT SEND it's ok"


def test_a_player_list_row_with_an_odd_byte_stays_one_row():
    payload = wire_text.from_wire(
        b"Name\t#\tTeam\nAl\x85x\t3\t1\t0\t0\t0\nBob\t4\t2\t0\t0\t0\n")
    names = [p.name for p in ac.parse_players(payload, 1)]
    assert names == ["Al\x85x", "Bob"]


def test_passwords_stay_plain_letters():
    with pytest.raises(ValueError):
        ac.AdminCommands.set_setting("ServerPassword", "caf\xe9")
    assert "Dale's" in ac.AdminCommands.set_setting("ServerName", "Dale’s").text


# ==== pattern 3: colour and limits ===================================================

def test_a_plain_line_gets_its_tone_and_a_coloured_one_is_kept():
    assert chat_out.coloured("Map vote!", chat_out.VOTE) == "<cffff00>Map vote!"
    assert chat_out.coloured("<c00ff00>Mine", chat_out.VOTE) == "<c00ff00>Mine"
    assert chat_out.coloured("As typed", chat_out.KEEP) == "As typed"


def test_stock_server_gets_the_plain_words_long_chat_the_colour():
    line = chat_out.coloured("Hello there", chat_out.INFO)
    assert chat_out.for_admin(line, extended=False) == "Hello there"
    assert chat_out.for_admin(line, extended=True) == "<c40c0ff>Hello there"


def test_a_long_coloured_line_keeps_its_colour_on_the_second_piece():
    ac.set_extended_chat(True)
    line = "<c40c0ff>" + " ".join(["word"] * 30)          # more than 23 words
    chunks = _split_chat_message(line)
    assert len(chunks) == 2
    assert all(chunk.startswith("<c40c0ff>") for chunk in chunks)
    assert all(len(chunk) <= 118 and len(wire_text.words(chunk)) <= 23 for chunk in chunks)


def test_stock_limit_is_kept():
    chunks = _split_chat_message("x " * 40)
    assert all(len(chunk) <= 59 for chunk in chunks)


class FakeServer:
    def __init__(self):
        self.sent = []
        self.logged = []
        self.players = [{"name": "Ham", "id": 3}, {"name": "Dale", "id": 4}]

    def send_chat(self, message):
        self.sent.append(message)
        return "ok"

    def _log(self, text):
        self.logged.append(text)


class Owner:
    def __init__(self):
        self.server = FakeServer()


@pytest.fixture
def submitted(monkeypatch):
    """submit_admin runs the operation at once and reports like the dispatcher."""
    calls = []

    def bridge(owner, operation, on_success=None, context="", on_failure=None, **_kw):
        calls.append(context)
        try:
            result = operation()
        except Exception as error:                     # the dispatcher's failure path
            if on_failure is not None:
                on_failure(str(error))
            return None
        if on_success is not None:
            on_success(result)
        return None

    class Dispatcher:
        def submit(self, operation, *, context, policy, on_success, on_failure):
            return bridge(None, operation, on_success, context, on_failure)

    monkeypatch.setattr(app_module, "_admin_dispatcher", lambda owner: Dispatcher())
    monkeypatch.setattr(app_module, "wire_log", lambda *_: None)
    return calls


def test_say_public_colours_a_plain_line_on_a_long_chat_server(submitted):
    ac.set_extended_chat(True)
    owner, sent = Owner(), []
    assert app_module.say_public(owner, "Timed message", tone=chat_out.INFO,
                                 on_sent=sent.append) is True
    assert owner.server.sent == ["<c40c0ff>Timed message"] and sent == ["<c40c0ff>Timed message"]


def test_say_public_sends_plain_words_on_a_stock_server(submitted):
    owner = Owner()
    app_module.say_public(owner, "Timed message", tone=chat_out.INFO)
    assert owner.server.sent == ["Timed message"]


def test_say_public_goes_through_the_helper_when_it_is_loaded(submitted):
    owner, through = Owner(), []
    chat_out.route.ready = lambda: True
    chat_out.route.line = lambda name, text, everyone: through.append((name, text, everyone)) or True
    chat_out.route.players = lambda: ["Ham", "Dale"]
    assert app_module.say_public(owner, "Welcome Dale", tone=chat_out.WELCOME, about="Dale")
    assert through == [("Dale", "<c00ff00>Welcome Dale", True)] and owner.server.sent == []


def test_owner_typed_text_is_sent_as_typed(submitted):
    ac.set_extended_chat(True)
    owner = Owner()
    app_module.say_public(owner, "hello all", tone=chat_out.KEEP, by_hand=True)
    assert owner.server.sent == ["hello all"]


def test_a_refused_line_reaches_on_failed_never_on_sent(submitted):
    owner, sent, failed = Owner(), [], []
    ok = app_module.say_public(owner, "x" * 200, on_sent=sent.append, on_failed=failed.append)
    assert ok is False and sent == [] and failed and "cannot exceed" in failed[0]
    assert owner.server.sent == []
    ok = app_module.say_public(owner, "   ", on_sent=sent.append, on_failed=failed.append)
    assert ok is False and sent == []


# ==== pattern 6: the Manual mode backstop ============================================

def test_an_automatic_line_is_held_in_manual_mode(submitted):
    go_manual()
    owner, failed = Owner(), []
    assert app_module.say_public(owner, "Automatic", on_failed=failed.append) is False
    assert owner.server.sent == [] and failed == ["held: Manual mode"]


def test_by_hand_and_exempt_lines_are_not_held(submitted):
    go_manual()
    owner = Owner()
    app_module.say_public(owner, "clicked", by_hand=True)
    with manual_mode.by_hand():
        app_module.say_public(owner, "phone")
    app_module.say_public(owner, "weather", exempt=True)
    assert owner.server.sent == ["clicked", "phone", "weather"]


def test_submit_admin_holds_an_automatic_action(submitted):
    go_manual()
    held, done = [], []
    app_module.submit_admin(Owner(), lambda: done.append("kick"), context="Auto kick",
                            on_failure=held.append, automatic=True)
    assert done == [] and held == ["held: Manual mode"] and submitted == []
    app_module.submit_admin(Owner(), lambda: done.append("click"), context="Kick button")
    with manual_mode.by_hand():
        app_module.submit_admin(Owner(), lambda: done.append("phone"), context="x", automatic=True)
    assert done == ["click", "phone"]
    manual_mode.state.choose(FULL)
    app_module.submit_admin(Owner(), lambda: done.append("auto"), context="Auto kick", automatic=True)
    assert done == ["click", "phone", "auto"]


# ---- M1: player votes running when Manual mode starts ---------------------------------

class ModServer:
    def __init__(self):
        self.players = [{"name": n, "id": i, "team": 1, "revision": 7}
                        for i, n in enumerate(("Ham", "Ali", "Bo"), 3)]
        self.missions, self.mission_entries = [], []
        self.sent = []

    def _log(self, msg):
        pass

    def send_chat(self, msg):
        self.sent.append(msg)

    def swaps_blocked(self):
        return False


def test_a_running_player_vote_stops_when_manual_mode_starts(submitted):
    rt = DesktopRuntime.isolated(tempfile.mkdtemp())
    server = ModServer()
    tab = app_module.ModsTab(server, app_module.MissionsStore(rt), rt)
    tab._vote_active, tab._vote_map_name, tab._vote_voters = True, "TD-E", {"ham"}
    tab._vote_total, tab._vote_id = 8, 1
    tab._skip_active, tab._skip_voters, tab._skip_total, tab._skip_id = True, {"ham"}, 8, 1
    go_manual()
    assert tab.stop_votes_for_manual_mode() is True
    tab._vote_milestone(1, 20)
    tab._vote_expired()
    tab._skip_milestone(1, 40)
    tab._skip_expired()
    assert server.sent == []
    assert not tab._vote_active and not tab._skip_active


def test_the_backstop_holds_a_vote_line_whose_own_check_is_missing(submitted):
    rt = DesktopRuntime.isolated(tempfile.mkdtemp())
    server = ModServer()
    tab = app_module.ModsTab(server, app_module.MissionsStore(rt), rt)
    tab._vote_active, tab._vote_voters, tab._vote_total, tab._vote_id = True, {"ham"}, 8, 1
    go_manual()                                     # not stopped: the milestone still fires
    tab._vote_milestone(1, 20)
    assert server.sent == []
    manual_mode.state.choose(FULL)
    tab._vote_milestone(1, 20)
    assert server.sent and "Map Vote (20s)" in server.sent[0]


# ---- 13 #12: an automatic map vote running when Manual mode starts --------------------

class VoteServer:
    def __init__(self):
        self.players = [{"id": 1}, {"id": 2}]
        self.player_entries = ()

    def set_raw_chat_callback(self, cb):
        pass


class VoteMissions:
    _rotation_maps = ["A.bms", "B.bms"]

    def _find_display_name(self, f):
        return f

    def _mission_entry_at(self, i):
        return None


def test_an_automatic_map_vote_stops_and_one_started_by_hand_runs_on(monkeypatch):
    monkeypatch.setattr(app_module, "wire_log", lambda *_: None)
    tab = app_module.MapVotingTab(VoteServer(), VoteMissions(),
                                  DesktopRuntime.isolated(tempfile.mkdtemp()))
    tab._tick_timer.stop()
    tab._vote_active, tab._vote_by_hand = True, False
    assert tab.stop_for_manual_mode() is True and not tab._vote_active
    tab._vote_active, tab._vote_by_hand = True, True
    assert tab.stop_for_manual_mode() is False and tab._vote_active


# ---- M2: idle kick after Manual mode -> Full ----------------------------------------

def test_back_in_full_an_idle_player_is_warned_before_he_is_kicked():
    from tests.test_bans_tab import FakeChecker, Rig, poll_pos
    from wolfrat.bans_tab import BansTab
    rig = Rig(tempfile.mkdtemp())
    rig.tab = BansTab(rig.folder,
                      punt=lambda p, why: rig.punts.append((p["name"], why)),
                      announce=rig.said.append, log=rig.logged.append, reader=rig.reader,
                      clock=lambda: rig.now, admin_name="Dale", checker=FakeChecker(), mods=lambda: ())
    rig.tab.idle_cb.setChecked(True)
    rig.tab.idle_minutes.setValue(10)
    still = ("Camper", "5.6.7.8", (100, 100, 5))
    poll_pos(rig, still)
    go_manual()
    for _ in range(180):                            # 15 minutes of Manual mode
        poll_pos(rig, still)
    manual_mode.state.choose(FULL)
    poll_pos(rig, still)
    assert rig.punts == []                          # no instant kick
    for _ in range(9 * 12):                         # nine more minutes standing still
        poll_pos(rig, still)
    assert rig.punts == [] and any("not moved" in line for line in rig.said)


# ---- M3: match records across a Manual spell ------------------------------------------

def test_manual_mode_mid_round_does_not_close_the_round():
    from tests.test_mmr_collector import FakeServer as Game, collector_for, K
    game = Game()
    game.join(1, "Alpha", team=1)
    game.counter(1, K, 2)
    quiet = [False]
    collector, _lines = collector_for(tempfile.mkdtemp(), game, quiet=lambda: quiet[0])
    state = {'next_full': 0.0, 'game': 0}
    for t in (1000.0, 1001.0, 1002.0):
        collector.step(t, state)
    assert collector._tracker.round is not None
    quiet[0] = True
    collector.step(1003.0, state)
    collector.step(1003.0 + mmr_core.GONE_SECONDS + 5, state)
    assert collector._tracker.round is not None     # held open, not 'server_stopped'
    assert collector._db.execute(
        "SELECT COUNT(*) FROM rounds WHERE end_reason = 'server_stopped'").fetchone()[0] == 0
    quiet[0] = False
    collector.step(1100.0, state)
    assert collector._tracker.round is not None
    collector._close()


# ---- M4: the question says what really stops ------------------------------------------

def test_the_question_lists_what_really_stops_and_what_keeps_running():
    from wolfrat import manual_mode_panel as panel
    for held in ("idle kick", "rank-up", "private welcome", "where-from", "match records",
                 "already running"):
        assert held in panel.GOES_QUIET.lower()
    for kept in ("weather", "sky", "sharks", "lag compensation", "live patches"):
        assert kept in panel.MEMORY_ON
    assert not hasattr(panel, "SHORT_OFF")


# ==== Messages tab: a refused line ===================================================

class MessageServer:
    def __init__(self):
        self.sent = []

    def _log(self, m):
        pass

    def send_chat(self, m):
        self.sent.append(m)


def test_one_refused_timed_message_does_not_stop_the_rotation(submitted):
    tab = app_module.MessagesTab(MessageServer(), None,
                                 DesktopRuntime.isolated(tempfile.mkdtemp()))
    tab._recurring_messages = ["First line", "y" * 200, "Third line"]
    tab._recurring_index = 0
    for _ in range(4):
        tab._send_next_recurring()
    assert tab.server.sent == ["First line", "Third line", "First line"]


def test_a_refused_welcome_does_not_mark_the_player_welcomed(submitted, monkeypatch):
    tab = app_module.MessagesTab(MessageServer(), None,
                                 DesktopRuntime.isolated(tempfile.mkdtemp()))
    tab._welcome_enabled = True
    tab._send_welcome("", "Bob")                          # an emptied welcome box
    assert "Bob" not in tab._seen_players
    tab._send_welcome("Welcome Z\xe9nek!", "Z\xe9nek")     # an accented name now goes out
    assert tab.server.sent == ["Welcome Z\xe9nek!"] and "Z\xe9nek" in tab._seen_players
