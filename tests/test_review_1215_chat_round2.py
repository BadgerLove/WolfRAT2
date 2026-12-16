"""Review 2026-12-15, round 2 for tabs-chat (verify/chat.md at 850ff2b).

The verifier's proofs, turned round: each one now shows the fault gone.
The dispatcher here reports failures EXACTLY like qt_dispatcher._deliver
("<context> failed: <error>" / "<context> rejected: <detail>").

Offscreen Qt, fake servers only; nothing connects anywhere.
"""
import json
import os
import sys
import tempfile

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

import wolfrat.app as app_module  # noqa: E402
from wolfrat import admin_commands, chat_markup, chat_out, manual_mode, score_lead  # noqa: E402
from wolfrat import first_blood_memory as fbm  # noqa: E402
from wolfrat import private_welcome as pw  # noqa: E402
from wolfrat import weather_dynamic as dyn  # noqa: E402
from wolfrat.admin_session import RequestNotSentError  # noqa: E402
from wolfrat.runtime import DesktopRuntime  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture(autouse=True)
def clean():
    manual_mode.state.reset()
    chat_out.route.reset()
    admin_commands.set_extended_chat(False)
    yield
    manual_mode.state.reset()
    chat_out.route.reset()
    admin_commands.set_extended_chat(False)


class RealishDispatcher:
    def submit(self, operation, *, context, policy, on_success, on_failure, **_kw):
        try:
            result = operation()
        except Exception as error:
            if on_failure is not None:
                on_failure(f"{context} failed: {error}")
            return None
        if result == "REJECT":
            if on_failure is not None:
                on_failure(f"{context} rejected: retail server rejected the operation")
            return None
        if on_success is not None:
            on_success(result)
        return None


class Server:
    """``shown`` = lines that reached the game.  ``after_send``: raised AFTER
    the line reached it (a late answer / a drop mid-answer).  ``before_send``:
    raised before it left (core-link's RequestNotSentError)."""

    def __init__(self):
        self.shown = []
        self.is_connected = True
        self.after_send = None
        self.before_send = None
        self.reject = False

    def _log(self, m):
        pass

    def send_chat(self, m):
        if self.before_send is not None:
            raise self.before_send
        self.shown.append(m)
        if self.reject:
            return "REJECT"
        if self.after_send is not None:
            raise self.after_send
        return "OK"

    def refresh_players(self, quiet=False):
        pass


@pytest.fixture
def realish(monkeypatch):
    monkeypatch.setattr(app_module, "_admin_dispatcher", lambda owner: RealishDispatcher())
    monkeypatch.setattr(app_module, "wire_log", lambda *_: None)


def messages_tab(server=None, folder=None):
    folder = folder or tempfile.mkdtemp()
    tab = app_module.MessagesTab(server or Server(), None, DesktopRuntime.isolated(folder))
    tab.clock = [1000.0]
    tab._join_clock = lambda: tab.clock[0]
    return tab


def names(*n):
    return [{"name": x} for x in n]


def fire(tab):
    for name in sorted(tab._welcome_pending):
        tab._welcome_due_now(name, tab._welcome_gen)


def welcomes(server):
    return [m for m in server.shown if "Welcome" in m]


# ---- 1. the retry rule (verify V1) -----------------------------------------------------------

TIMEOUT = TimeoutError("timed out: the server's answer took over 5 s")


def test_send_outcome_reads_only_the_error_never_the_context():
    o = app_module.send_outcome
    assert o("Send welcome to SessionKiller rejected: retail server rejected the operation",
             "Send welcome to SessionKiller") == app_module.REFUSED
    assert o("Send welcome to Disconnected failed: chat word cannot exceed 59",
             "Send welcome to Disconnected") == app_module.REFUSED
    assert o("Send welcome to Ann failed: not sent: connection lost (x)",
             "Send welcome to Ann") == app_module.UNSENT
    assert o("Send welcome to Ann failed: not connected to a retail admin session",
             "Send welcome to Ann") == app_module.UNSENT
    assert o("Send welcome to Ann failed: timed out: the server's answer took over 5 s",
             "Send welcome to Ann") == app_module.MAYBE_SENT
    assert o("X failed: retail server closed with 12 bytes outstanding", "X") == app_module.MAYBE_SENT
    assert o("held: Manual mode") == app_module.HELD
    assert not app_module.connection_trouble("timed out")


def test_a_late_answer_shows_the_welcome_once_and_marks_it(realish):
    server = Server()
    tab = messages_tab(server)
    tab.check_new_players(names("Host"))
    tab.clock[0] += pw.JOIN_WARMUP_SECONDS + 1
    tab.check_new_players(names("Host", "Ann"))
    server.after_send = TIMEOUT
    for _ in range(4):
        fire(tab)
        tab.clock[0] += 11
        tab.check_new_players(names("Host", "Ann"))
    fire(tab)
    assert len(welcomes(server)) == 1 and tab._is_seen("Ann")     # was 5 copies


def test_a_line_that_never_left_is_sent_again(realish):
    server = Server()
    tab = messages_tab(server)
    tab.check_new_players(names("Host"))
    tab.clock[0] += pw.JOIN_WARMUP_SECONDS + 1
    tab.check_new_players(names("Host", "Ann"))
    server.before_send = RequestNotSentError("not sent: connection lost (reset)")
    fire(tab)
    assert server.shown == [] and "Ann" in tab._welcome_retry
    server.before_send = None
    tab.check_new_players(names("Host", "Ann"))
    fire(tab)
    assert len(welcomes(server)) == 1


def test_a_link_word_in_a_name_does_not_turn_a_refusal_into_retries(realish):
    server = Server()
    tab = messages_tab(server)
    tab.check_new_players(names("Host"))
    tab.clock[0] += pw.JOIN_WARMUP_SECONDS + 1
    server.reject = True
    tab.check_new_players(names("Host", "SessionKiller"))
    fire(tab)
    for _ in range(3):
        tab.clock[0] += 11
        tab.check_new_players(names("Host", "SessionKiller"))
        fire(tab)
    assert len(server.shown) == 1 and "SessionKiller" in tab._welcome_refused


def test_a_timed_out_timed_message_is_not_repeated_every_list(realish):
    server = Server()
    tab = messages_tab(server)
    tab._recurring_messages = ["Visit fmj-squad.com", "Second"]
    tab.recur_list.addItems(tab._recurring_messages)
    server.after_send = TIMEOUT
    tab._toggle_recurring()
    for _ in range(5):
        tab.check_new_players(names("Host"))
    tab._recurring_timer.stop()
    assert len(server.shown) == 1                                 # was 6 in 25 s
    assert tab._recurring_index == 1                              # counted as sent


# ---- Sprees -------------------------------------------------------------------------------------

class Messages:
    _kd_enabled = False


@pytest.fixture
def sprees(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "_admin_dispatcher", lambda owner: RealishDispatcher())
    monkeypatch.setattr(app_module, "wire_log", lambda *_: None)
    server = Server()
    tab = app_module.SpreeTab(server, Messages(), DesktopRuntime.isolated(tmp_path))
    qtbot.addWidget(tab)
    tab._stop_end_watch()
    tab._stop_memory_watch()
    tab.helper = []
    tab.broadcast_ready = lambda: True
    tab.broadcast_line = lambda name, text: tab.helper.append((name, text)) or True
    tab.srv = server
    return tab


def p(pid, name, kills, deaths=0, team=1):
    return {"id": str(pid), "name": name, "kills": str(kills), "deaths": str(deaths), "team": str(team)}


def missions(name):
    return [f"0: {name} - (1x) () () <> <CURRENT MISSION>"]


def visible(tab):
    return [chat_markup.visible(t) for _a, t in tab.helper] + [chat_markup.visible(m) for m in tab.srv.shown]


def blood(tab):
    return [line for line in visible(tab) if "blood" in line.lower()]


def no_fb_memory(tab):
    tab._fb_memory_live = False
    tab._start_memory_watch = lambda new_map: None


def to_tdpink(tab):
    tab.on_missions_updated(missions("AS-SiakaRiver.bms"))
    tab._fb_restart_pending = False
    tab.on_missions_updated(missions("TD-Pink.bms"))


def test_first_blood_dropped_mid_answer_is_said_once(sprees, qtbot):
    no_fb_memory(sprees)
    sprees.FIRST_BLOOD_RETRY_MS = 50
    to_tdpink(sprees)
    sprees.check_sprees([p(3, "Zed", 0), p(4, "Bob", 0, team=2)])
    sprees.srv.after_send = ConnectionError("retail server closed with 12 bytes outstanding")
    sprees.check_sprees([p(3, "Zed", 1), p(4, "Bob", 0, 1, team=2)])
    sprees.srv.after_send = None
    qtbot.wait(200)
    sprees.check_sprees([p(3, "Zed", 1, 1), p(4, "Bob", 1, 1, team=2)])
    assert len(blood(sprees)) == 1 and "Zed" in blood(sprees)[0]      # was twice


# ---- 2. TDM lead after a map change (verify V2) --------------------------------------------

def test_tdm_lead_corrects_itself_after_a_map_change(sprees, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(sprees._lead_watch, "_clock", lambda: clock[0])
    sprees.score_mode_source = lambda: score_lead.TDM
    to_tdpink(sprees)
    sprees.on_missions_updated(missions("TD-Blue.bms"))
    old = [p(3, "A", 20), p(4, "B", 10), p(5, "R1", 12, team=2), p(6, "R2", 8, team=2)]
    sprees._note_players(old)
    sprees.score_tick(old)                               # the last map's scores, still on the list
    sprees.score_tick([p(3, "A", 0), p(4, "B", 0), p(5, "R1", 0, team=2), p(6, "R2", 0, team=2)])
    rebels = [p(3, "A", 0), p(4, "B", 0), p(5, "R1", 6, team=2), p(6, "R2", 4, team=2)]
    for _ in range(6):
        clock[0] += 10
        sprees.score_tick(rebels)
    assert sprees._tdm_totals == {1: 0, 2: 10}
    assert any("Rebels" in line for line in visible(sprees))


def test_tdm_totals_rebase_when_most_scores_fall_without_a_mission_list(sprees, monkeypatch):
    sprees.score_mode_source = lambda: score_lead.TDM
    sprees._new_map_since = None
    sprees.score_tick([p(3, "A", 20), p(5, "R1", 12, team=2)])
    sprees.score_tick([p(3, "A", 0), p(5, "R1", 1, team=2)])
    assert sprees._tdm_totals == {1: 0, 2: 1}


# ---- 3 / 5. a Mix mid-round is not a new round (verify V3); first blood only (V5) ----------

def test_a_team_shuffle_is_not_a_new_round(sprees):
    no_fb_memory(sprees)
    to_tdpink(sprees)
    sprees.check_sprees([p(3, "A", 0), p(4, "B", 0), p(5, "C", 0, team=2), p(6, "D", 0, team=2)])
    sprees.check_sprees([p(3, "A", 5, 2), p(4, "B", 3, 4), p(5, "C", 4, 3, team=2), p(6, "D", 2, 5, team=2)])
    sprees._new_map_since = None
    round_before = sprees._round
    sprees.check_sprees([p(3, "A", 0, 0, team=2), p(4, "B", 0, 0, team=2), p(5, "C", 0, 0, team=1),
                         p(6, "D", 2, 5, team=2)])
    sprees.check_sprees([p(3, "A", 0, 0, team=2), p(4, "B", 0, 0, team=2), p(5, "C", 0, 0, team=1),
                         p(6, "D", 3, 5, team=2)])
    assert len(blood(sprees)) == 1 and sprees._round == round_before


def test_the_same_map_again_still_gets_its_first_blood(sprees):
    no_fb_memory(sprees)
    to_tdpink(sprees)
    sprees.check_sprees([p(3, "A", 0), p(4, "B", 0, team=2)])
    sprees.check_sprees([p(3, "A", 4), p(4, "B", 0, 4, team=2)])
    sprees._new_map_since = None
    sprees.check_sprees([p(3, "A", 0), p(4, "B", 0, team=2)])          # same teams, all back to 0
    sprees.check_sprees([p(3, "A", 0), p(4, "B", 1, team=2)])
    assert len(blood(sprees)) == 2 and "B" in blood(sprees)[-1]


def test_first_blood_only_owner_gets_first_blood_on_the_list_and_again_on_the_same_map(sprees):
    no_fb_memory(sprees)
    sprees._spree_enabled = False
    sprees._spree_end_enabled = False
    to_tdpink(sprees)
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0, team=2)])
    sprees.check_sprees([p(3, "Badger", 4), p(4, "Ham", 0, 4, team=2)])
    sprees._new_map_since = None
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0, team=2)])
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 1, 0, team=2)])
    assert len(blood(sprees)) == 2
    assert not any("SPREE" in line for line in visible(sprees))
    assert sprees._feed_wanted()                         # the kill feed runs for first blood too


# ---- 6. KOTH: an unmatched gain waits one read (verify K1) -----------------------------------

def _reader(monkeypatch, reads, game_type, teams=True):
    monkeypatch.setattr(fbm, "_u32", lambda mem, addr: game_type if addr == fbm.GAME_TYPE_VA else 0)
    monkeypatch.setattr(fbm.FirstBloodMemory, "_read_slots", staticmethod(lambda mem: next(reads)))
    monkeypatch.setattr(fbm.FirstBloodMemory, "_note_deaths", lambda self, *a: None)
    from wolfrat import game_modes
    monkeypatch.setattr(game_modes, "round_has_teams", lambda *a: teams)
    reader = fbm.FirstBloodMemory(reader=object(), clock=lambda: 0.0)
    reader.start(new_map=True)
    return reader


def test_koth_counter_before_the_death_waits_and_a_team_kill_never_counts(monkeypatch):
    KOTH = 0x00001
    tk, mate = fbm._Seen("TeamKiller", 0x100, 0, 0), fbm._Seen("Mate", 0x200, 0, 0)
    after = fbm._Seen("TeamKiller", 0x100, 1, 0)
    reads = iter([{1: tk, 2: mate}, {1: after, 2: mate}, {1: after, 2: mate}])
    reader = _reader(monkeypatch, reads, KOTH)
    reader._step(object(), lambda n: False)
    assert reader._step(object(), lambda n: False) == []          # waits one read
    reader._teamkills[1] = 1                                      # the death showed: a team kill
    assert reader._step(object(), lambda n: False) == []


def test_koth_a_real_unmatched_kill_still_counts_one_read_later(monkeypatch):
    KOTH = 0x00001
    a, b = fbm._Seen("A", 0x100, 0, 0), fbm._Seen("B", 0x200, 0, 0)
    a1 = fbm._Seen("A", 0x100, 1, 0)
    reads = iter([{1: a, 2: b}, {1: a1, 2: b}, {1: a1, 2: b}])
    reader = _reader(monkeypatch, reads, KOTH)
    reader._step(object(), lambda n: False)
    assert reader._step(object(), lambda n: False) == []
    kills = reader._step(object(), lambda n: False)
    assert [k.name for k in kills] == ["A"]


def test_tdm_takes_an_unmatched_gain_at_once(monkeypatch):
    TDM = 0x10000
    a, b = fbm._Seen("A", 0x100, 0, 0), fbm._Seen("B", 0x200, 0, 0)
    reads = iter([{1: a, 2: b}, {1: fbm._Seen("A", 0x100, 1, 0), 2: b}])
    reader = _reader(monkeypatch, reads, TDM)
    reader._step(object(), lambda n: False)
    assert [k.name for k in reader._step(object(), lambda n: False)] == ["A"]


# ---- 7. cosmetic ----------------------------------------------------------------------------

def test_first_blood_counts_in_the_chat_budget(sprees):
    for n in range(4):
        sprees._say("LEAD", [f"<c40c0ff>Lead line {n}"], "Announce lead change")
    sprees._first_blood_ready = True
    sprees._announce_first_blood("F")
    sprees._say("LEAD", ["<c40c0ff>Lead line 6"], "Announce lead change")    # over 5 now
    assert len(visible(sprees)) == 5 and len(sprees._said_times) == 5


def test_npz_map_names_are_file_names():
    assert dyn.is_file_name("Foo.npz")
    assert dyn.map_rule_for("MegaCity2.npz", {"MegaCity.npz": "no_weather"}, ()) == dyn.MAP_NORMAL


# ---- 4. a bad wildlife value never stops the Weather tab -------------------------------------

def _no_server(writable=True):
    from wolfrat import weather
    raise weather.WeatherError("No jointops.exe is running on this PC.")


def test_a_bad_wildlife_value_never_stops_the_weather_tab(qtbot, tmp_path):
    from wolfrat.weather_tab import WeatherTab
    for bad in (None, "far", [3], True):
        folder = tmp_path / f"case{abs(hash(repr(bad)))}"
        folder.mkdir()
        (folder / "wolfrat_weather.json").write_text(
            json.dumps({"wildlife": {"attack_m": bad, "enabled": "yes"}}), encoding="utf-8")
        tab = WeatherTab(DesktopRuntime.isolated(folder), send_chat=lambda _l: None,
                         attach=_no_server)
        qtbot.addWidget(tab)
        tab._timer.stop()
        config = tab.wildlife_page.config()
        assert config["enabled"] is False


def test_a_sub_page_that_raises_falls_back_to_its_defaults(qtbot, tmp_path, monkeypatch):
    from wolfrat import weather_tab as wt
    real = wt.WildlifePage

    class Fussy(real):
        def __init__(self, config=None):
            if config:
                raise ValueError("cannot read this")
            super().__init__(config)

    monkeypatch.setattr(wt, "WildlifePage", Fussy)
    (tmp_path / "wolfrat_weather.json").write_text(
        json.dumps({"wildlife": {"enabled": True}}), encoding="utf-8")
    tab = wt.WeatherTab(DesktopRuntime.isolated(tmp_path), send_chat=lambda _l: None,
                        attach=_no_server)
    qtbot.addWidget(tab)
    tab._timer.stop()
    assert isinstance(tab.wildlife_page, real)
    text = "\n".join(tab.log_list.item(i).text() for i in range(tab.log_list.count()))
    assert "Wildlife page could not read its settings" in text
