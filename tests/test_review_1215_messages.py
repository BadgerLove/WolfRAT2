"""Review 2026-12-15, tabs-chat: the Messages tab (report 09).

Join detection (a welcome per real arrival, exactly once), timed messages
across map changes / reconnects / restarts, the owner's line checks, the
private welcome's reasons, and the helper's exact-name lookup.

Offscreen Qt, fake servers only; nothing connects anywhere.
"""
import os
import struct
import sys
import tempfile

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from wolfrat import admin_commands as ac  # noqa: E402
from wolfrat import app as app_module  # noqa: E402
from wolfrat import chat_out, join_country, manual_mode, rank_tone  # noqa: E402
from wolfrat import private_welcome as pw  # noqa: E402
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


class Server:
    def __init__(self):
        self.sent = []
        self.is_connected = True
        self.refuse = None          # an exception the next send raises

    def _log(self, m):
        pass

    def send_chat(self, m):
        if self.refuse is not None:
            error, self.refuse = self.refuse, None
            raise error
        self.sent.append(m)


@pytest.fixture
def submitted(monkeypatch):
    """submit_admin runs the operation at once and reports like the dispatcher;
    it accepts automatic= / exempt= like the real one."""
    calls = []

    def bridge(operation, on_success=None, context="", on_failure=None):
        calls.append(context)
        try:
            result = operation()
        except Exception as error:
            if on_failure is not None:
                on_failure(str(error))
            return None
        if on_success is not None:
            on_success(result)
        return None

    class Dispatcher:
        def submit(self, operation, *, context, policy, on_success, on_failure, **_kw):
            return bridge(operation, on_success, context, on_failure)

    monkeypatch.setattr(app_module, "_admin_dispatcher", lambda owner: Dispatcher())
    monkeypatch.setattr(app_module, "wire_log", lambda *_: None)
    return calls


def make(folder=None, server=None):
    folder = folder or tempfile.mkdtemp()
    tab = app_module.MessagesTab(server or Server(), None, DesktopRuntime.isolated(folder))
    tab.clock = [1000.0]
    tab._join_clock = lambda: tab.clock[0]
    tab.folder = folder
    return tab


def names(*n):
    return [{"name": x} for x in n]


def fire(tab):
    """The 40 s timers, now."""
    for name in sorted(tab._welcome_pending):
        tab._welcome_due_now(name, tab._welcome_gen)


def welcomed(tab):
    return [line for line in tab.server.sent if "Welcome" in line]


def past_warmup(tab):
    tab.clock[0] += pw.JOIN_WARMUP_SECONDS + 1


# ---- 09 #7: no burst on a first start / 'Full' ---------------------------------------------

def test_a_first_start_greets_nobody_already_playing(submitted):
    tab = make()
    everyone = [f"Player{i}" for i in range(30)]
    tab.check_new_players(names(*everyone))
    tab.clock[0] += 10
    tab.check_new_players(names(*everyone))
    fire(tab)
    assert tab.server.sent == []                      # was 30 lines at once
    past_warmup(tab)
    tab.check_new_players(names(*everyone, "Newbie"))
    fire(tab)
    assert welcomed(tab) == ["Welcome to the server, Newbie! Enjoy your stay."]


def test_two_joins_in_one_list_are_both_welcomed_once(submitted):
    tab = make()
    tab.check_new_players(names("Host"))
    past_warmup(tab)
    tab.check_new_players(names("Host", "Ann", "Bob"))
    fire(tab)
    tab.check_new_players(names("Host", "Ann", "Bob"))
    fire(tab)
    assert sorted(welcomed(tab)) == ["Welcome to the server, Ann! Enjoy your stay.",
                                     "Welcome to the server, Bob! Enjoy your stay."]


def test_a_map_change_and_reconnect_welcome_nobody_twice(submitted):
    tab = make()
    tab.check_new_players(names("Host"))
    past_warmup(tab)
    tab.check_new_players(names("Host", "Ann"))
    fire(tab)
    tab.clock[0] += 5
    tab.check_new_players([])                         # loading the next map
    tab.clock[0] += 20
    tab.check_new_players(names("Host", "Ann", "Late"))   # Late joined during the load
    fire(tab)
    tab.check_new_players(names("Host", "Ann", "Late"))
    fire(tab)
    assert welcomed(tab) == ["Welcome to the server, Ann! Enjoy your stay.",
                             "Welcome to the server, Late! Enjoy your stay."]


def test_a_welcome_waiting_over_a_restart_is_given_once(submitted):
    tab = make()
    tab.check_new_players(names("Host"))
    past_warmup(tab)
    tab.check_new_players(names("Host", "Ann"))       # queued, 40 s to go
    assert "Ann" in tab._welcome_pending
    folder = tab.folder
    again = make(folder)                              # WolfRAT restarted
    again.check_new_players(names("Host", "Ann"))     # 'already here' time, but owed
    fire(again)
    again.clock[0] += 5
    again.check_new_players(names("Host", "Ann"))
    fire(again)
    assert welcomed(again) == ["Welcome to the server, Ann! Enjoy your stay."]
    third = make(folder)
    third.check_new_players(names("Host", "Ann"))
    fire(third)
    assert third.server.sent == []                    # given: not owed any more


def test_the_full_answer_does_not_greet_everyone_on_the_server(submitted):
    manual_mode.state.begin_connect("77.68.4.198", 4010)
    manual_mode.state.resolve(False)
    tab = make()
    tab.check_new_players(names(*[f"P{i}" for i in range(30)]))
    manual_mode.state.choose(manual_mode.FULL)
    tab.check_new_players(names(*[f"P{i}" for i in range(30)]))
    fire(tab)
    assert tab.server.sent == []


def test_switching_the_welcome_on_does_not_greet_everyone(submitted):
    tab = make()
    tab.welcome_cb.setChecked(False)
    tab.check_new_players(names("Host"))
    past_warmup(tab)
    tab.check_new_players(names("Host", "Ann", "Bob"))
    tab.welcome_cb.setChecked(True)
    tab.check_new_players(names("Host", "Ann", "Bob"))
    fire(tab)
    assert tab.server.sent == []


# ---- 09 #20: per server, any case ----------------------------------------------------------

def test_seen_is_kept_per_server_and_ignores_case(submitted):
    manual_mode.state.begin_connect("10.0.0.1", 4010, can_ask=False)
    tab = make()
    tab.check_new_players(names("Host"))
    past_warmup(tab)
    tab.check_new_players(names("Host", "Dale"))
    fire(tab)
    for _ in range(14):                               # Dale away 11+ minutes
        tab.clock[0] += 50
        tab.check_new_players(names("Host"))
    tab.check_new_players(names("Host", "dale"))      # same player, other case
    fire(tab)
    assert welcomed(tab) == ["Welcome to the server, Dale! Enjoy your stay."]
    manual_mode.state.begin_connect("10.0.0.2", 4010, can_ask=False)  # another server
    tab.check_new_players(names("Bob"))               # already on it
    past_warmup(tab)
    tab.check_new_players(names("Bob", "Dale"))
    fire(tab)
    assert welcomed(tab)[-1] == "Welcome to the server, Dale! Enjoy your stay."
    assert len(welcomed(tab)) == 2


def test_names_seen_before_the_per_server_lists_stay_seen_everywhere(submitted, tmp_path):
    (tmp_path / "wolfrat_messages.json").write_text(
        '{"welcome_enabled": true, "seen_players": ["Dale"]}', encoding="utf-8")
    manual_mode.state.begin_connect("10.0.0.9", 4010, can_ask=False)
    tab = make(str(tmp_path))
    tab.check_new_players(names())
    past_warmup(tab)
    tab.check_new_players(names("DALE"))
    fire(tab)
    assert tab.server.sent == []


def test_a_switch_of_server_drops_the_old_servers_waiting_welcomes(submitted):
    manual_mode.state.begin_connect("10.0.0.1", 4010, can_ask=False)
    tab = make()
    tab.check_new_players(names())
    past_warmup(tab)
    tab.check_new_players(names("Ann"))
    pending_gen = tab._welcome_gen
    manual_mode.state.begin_connect("10.0.0.2", 4010, can_ask=False)
    tab.check_new_players(names("Ann"))               # another Ann, already there
    tab._welcome_due_now("Ann", pending_gen)          # the old timer fires
    assert tab.server.sent == []


# ---- 09 #6 / #8: a lost link, a leaver ----------------------------------------------------

def test_a_player_who_left_before_his_welcome_is_not_greeted(submitted):
    tab = make()
    tab.check_new_players(names("Host"))
    past_warmup(tab)
    tab.check_new_players(names("Host", "Ghost"))
    tab.check_new_players(names("Host"))              # gone
    fire(tab)
    assert tab.server.sent == [] and not tab._is_seen("Ghost")
    tab.clock[0] += 60
    tab.check_new_players(names("Host", "Ghost"))     # back within 10 minutes
    fire(tab)
    assert welcomed(tab) == ["Welcome to the server, Ghost! Enjoy your stay."]


def test_a_lost_link_tries_again_and_a_refused_line_does_not(submitted):
    tab = make()
    tab.check_new_players(names("Host"))
    past_warmup(tab)
    tab.check_new_players(names("Host", "Ann"))
    tab.server.refuse = ConnectionError("not connected")
    fire(tab)
    assert tab.server.sent == [] and "Ann" in tab._welcome_retry
    tab.check_new_players(names("Host", "Ann"))       # connected again
    fire(tab)
    assert welcomed(tab) == ["Welcome to the server, Ann! Enjoy your stay."]
    tab.check_new_players(names("Host", "Ann", "Bob"))
    tab.server.refuse = ValueError("refused for good")
    fire(tab)
    tab.check_new_players(names("Host", "Ann", "Bob"))
    fire(tab)
    assert len(welcomed(tab)) == 1 and not tab._is_seen("Bob")


# ---- 09 #16 / #15 / #2: the text -------------------------------------------------------------

def test_a_colour_code_in_a_name_cannot_recolour_the_welcome(submitted):
    tab = make()
    tab.check_new_players(names())
    past_warmup(tab)
    tab.check_new_players(names("<cFF69B4>Rr</>"))
    fire(tab)
    assert welcomed(tab) == ["Welcome to the server, (cFF69B4)Rr(/)! Enjoy your stay."]


def test_the_welcome_box_says_empty_long_and_unknown_placeholders(submitted):
    tab = make()
    tab.welcome_input.setText("")
    assert "empty" in tab.welcome_text_warn.text()
    tab.welcome_input.setText("Please welcome {player} to the server! Enjoy your stay.")
    assert "two lines" in tab.welcome_text_warn.text()
    assert "16-letter name" in tab.welcome_text_warn.text()
    tab.welcome_input.setText("Hi {player} {kils}")
    assert "{kils} is not a placeholder" in tab.welcome_text_warn.text()
    tab.welcome_input.setText("Hi {player}")
    assert not tab.welcome_text_warn.text()


def test_the_welcome_and_timed_boxes_show_a_coloured_preview(submitted):
    tab = make()
    tab.welcome_input.setText("Hi {player}")
    html = tab.welcome_preview.text()
    assert "Hi Badger" in html and "#00ff00" in html          # the welcome's green
    tab.recur_input.setText("Visit fmj-squad.com")
    assert "#40c0ff" in tab.recur_preview.text()               # the info blue


def test_where_from_boxes_follow_the_long_chat_tick(submitted):
    tab = make()
    assert tab.country_input.maxLength() == 59 and tab.country.limit == 59
    tab._follow_chat_limit(118)
    assert tab.country_input.maxLength() == 118 and tab.country.limit > 59


def test_the_where_from_line_is_not_said_after_the_player_left():
    said, logs = [], []
    v = join_country.Verdict
    here = {"Ann"}
    now = [0.0]
    announcer = join_country.CountryAnnouncer(
        connection=lambda n: ("81.1.1.1", v(country="GB", country_name="United Kingdom",
                                            region="Scotland")),
        request=lambda n: None, say=said.append, log=logs.append, clock=lambda: now[0],
        present=lambda n: n in here)
    announcer.queue("Ann", 1)
    here.clear()
    now[0] = 5
    announcer.tick()
    assert said == [] and "left before it was due" in announcer.last


def test_the_logs_are_capped(submitted):
    tab = make()
    assert tab.log_text.document().maximumBlockCount() == app_module.MESSAGE_LOG_LINES
    for i in range(app_module.WELCOMED_ROWS + 20):
        tab._welcome_row(f"row {i}")
    assert tab.welcome_log.count() == app_module.WELCOMED_ROWS


# ---- 09 #13: timed messages ------------------------------------------------------------------

def test_timed_messages_wait_for_the_connection_and_never_pile_up(submitted):
    server = Server()
    server.is_connected = False
    tab = make(server=server)
    tab._recurring_messages = ["One", "Two", "Three"]
    tab.recur_list.addItems(tab._recurring_messages)
    tab._toggle_recurring()                           # start, not connected: nothing sent
    for _ in range(3):
        tab._send_next_recurring()                    # three ticks while disconnected
    assert server.sent == []
    waits = [l for l in tab.log_text.toPlainText().splitlines() if "not connected" in l]
    assert len(waits) == 1
    server.is_connected = True
    tab.check_new_players(names("Host"))              # connected again
    tab.check_new_players(names("Host"))
    assert [m.split(">")[-1] for m in server.sent] == ["One"]   # once, not three times
    tab._toggle_recurring()                           # Stop
    assert not tab._recurring_timer.isActive() and not tab._recurring_waiting


def test_the_place_in_the_rotation_survives_a_restart(submitted):
    tab = make()
    tab._recurring_messages = ["One", "Two", "Three"]
    tab._send_next_recurring()
    tab._send_next_recurring()
    again = make(tab.folder)
    again._recurring_messages = ["One", "Two", "Three"]
    again._send_next_recurring()
    assert [m.split(">")[-1] for m in again.server.sent] == ["Three"]


def test_removing_a_line_keeps_the_next_one_next(submitted):
    tab = make()
    tab._recurring_messages = ["One", "Two", "Three"]
    tab.recur_list.addItems(tab._recurring_messages)
    tab._recurring_index = 2                           # 'Three' is next
    tab.recur_list.setCurrentRow(0)
    tab._remove_recurring()
    tab._send_next_recurring()
    assert [m.split(">")[-1] for m in tab.server.sent] == ["Three"]


def test_removing_the_last_line_stops_the_timer(submitted):
    tab = make()
    tab._recurring_messages = ["Only"]
    tab.recur_list.addItems(tab._recurring_messages)
    tab._toggle_recurring()
    tab.recur_list.setCurrentRow(0)
    tab._remove_recurring()
    assert not tab._recurring_timer.isActive() and tab.recur_status.text() == "Stopped"


# ---- 09 #14 / #17: the private-line helper ---------------------------------------------------

class SlotMemory:
    """A fake slot table: rank_tone.find_slot reads it."""

    def __init__(self, slot_names):
        self.blob = {}
        base = 0x100000
        self.blob[rank_tone.CAPACITY_VA] = struct.pack("<i", len(slot_names))
        self.blob[rank_tone.SLOTPTR_VA] = struct.pack("<I", base)
        for index, name in enumerate(slot_names):
            head = bytearray(rank_tone.NAME_OFFSET + rank_tone.NAME_LEN)
            head[rank_tone.ACTIVE_OFFSET] = 1
            raw = name.encode("latin-1")
            head[rank_tone.NAME_OFFSET:rank_tone.NAME_OFFSET + len(raw)] = raw
            self.blob[base + index * rank_tone.SLOT_STRIDE] = bytes(head)

    def read(self, address, size):
        return self.blob[address][:size]


def test_the_helper_finds_the_exact_name_before_another_case():
    mem = SlotMemory(["Dale", "dale"])
    assert rank_tone.find_slot(mem, "dale") == (1, b"dale")
    assert rank_tone.find_slot(mem, "Dale") == (0, b"Dale")
    assert rank_tone.find_slot(SlotMemory(["Dale"]), "DALE") == (0, b"Dale")
    assert rank_tone.find_slot(SlotMemory(["Z\xe9nek"]), "Z\xe9nek") == (0, b"Z\xe9nek")


def test_the_helper_says_why_a_line_did_not_go():
    tone = rank_tone.RankTone(tempfile.mkdtemp())
    assert tone.queue_line("Ann", "Hi") is False
    assert "server on this PC" in tone.last_problem
