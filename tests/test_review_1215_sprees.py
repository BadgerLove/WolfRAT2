"""Review 2026-12-15, tabs-chat: the Sprees tab (report 10).

Rounds (the same map again, a map change WolfRAT did not watch), first blood
never handed to the next killer, streaks across leaving / rejoining, kill
jumps and the death loop, the Team Deathmatch / Deathmatch lead when a player
leaves, the announcement budget, the owner's line checks and the stats write.

Offscreen Qt, fake servers only; nothing connects anywhere.
"""
import os
import sys

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

import wolfrat.app as app_module  # noqa: E402
from wolfrat import admin_commands, announce_lines as al, chat_markup  # noqa: E402
from wolfrat import manual_mode, score_lead, zone_rules  # noqa: E402
from wolfrat.kill_feed_memory import FeedEvent  # noqa: E402
from wolfrat.runtime import DesktopRuntime  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv[:1])


class Server:
    players = []
    is_connected = True

    def _log(self, msg):
        pass

    def send_chat(self, msg):
        pass

    def refresh_players(self, quiet=False):
        pass


class Messages:
    _kd_enabled = False


@pytest.fixture(autouse=True)
def full_mode():
    manual_mode.state.reset()
    yield
    manual_mode.state.reset()
    admin_commands.set_extended_chat(False)


@pytest.fixture
def sprees(qtbot, tmp_path, monkeypatch):
    said = []

    def submit(owner, op, on_success=None, context="", *a, **k):
        said.append(op.__defaults__[0])
        if on_success is not None:
            on_success(None)

    monkeypatch.setattr(app_module, "submit_admin", submit)
    monkeypatch.setattr(app_module, "wire_log", lambda *_: None)
    tab = app_module.SpreeTab(Server(), Messages(), DesktopRuntime.isolated(tmp_path))
    qtbot.addWidget(tab)
    tab._stop_end_watch()                    # never read a real server from a test
    tab._stop_memory_watch()
    tab.helper = []
    tab.broadcast_ready = lambda: True
    tab.broadcast_line = lambda name, text: tab.helper.append((name, text)) or True
    tab.said, tab.folder = said, tmp_path
    return tab


def p(pid, name, kills, deaths=0, team=1):
    return {"id": str(pid), "name": name, "kills": str(kills), "deaths": str(deaths), "team": str(team)}


def missions(name):
    return [f"0: {name} - (1x) () () <> <CURRENT MISSION>"]


def lines(tab):
    return [chat_markup.visible(text) for _anchor, text in tab.helper]


def first_bloods(tab):
    return [line for line in tab.said + lines(tab) if "blood" in chat_markup.visible(line).lower()]


def kill(name):
    return FeedEvent("kill", name)


def death(name, killer=""):
    return FeedEvent("death", name, killer)


def no_fb_memory(tab):
    """The list decides first blood (WolfRAT on another PC)."""
    tab._fb_memory_live = False
    tab._start_memory_watch = lambda new_map: None


# ---- 10 #3: the same map twice in a row ------------------------------------------------

def test_the_same_map_again_gets_its_own_first_blood_and_fresh_streaks(sprees):
    no_fb_memory(sprees)
    sprees.on_missions_updated(missions("AS-SiakaRiver.bms"))
    sprees._fb_restart_pending = False                 # as after the start decision
    sprees.on_missions_updated(missions("TD-Pink.bms"))   # a real change
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0, team=2)])
    sprees.check_sprees([p(3, "Badger", 4), p(4, "Ham", 0, 4, team=2)])
    assert len(first_bloods(sprees)) == 1
    # The vote puts TD-Pink on again: same name, scores back to 0.
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0, team=2)])
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 1, 0, team=2)])
    assert len(first_bloods(sprees)) == 2 and "Ham" in first_bloods(sprees)[-1]
    sprees.helper.clear()
    sprees.check_sprees([p(3, "Badger", 1), p(4, "Ham", 1, 1, team=2)])
    assert not any("RAMPAGE" in line for line in lines(sprees))   # no streak from round 1


def test_the_same_map_again_seen_by_the_kill_feed(sprees):
    sprees.on_missions_updated(missions("TD-Pink.bms"))
    sprees._fb_restart_pending = False
    sprees._first_blood_ready = False                   # said on round 1
    round_before = sprees._round
    sprees._feed_events([FeedEvent("reset", other="round over")])
    sprees._feed._round_over = True
    sprees.on_missions_updated(missions("TD-Pink.bms"))   # still between rounds
    assert sprees._round == round_before
    sprees._feed._round_over = False
    sprees.on_missions_updated(missions("TD-Pink.bms"))   # running again
    assert sprees._round == round_before + 1 and sprees._first_blood_ready


# ---- 10 #5: a map change WolfRAT did not watch -------------------------------------------

def test_a_long_gap_is_decided_as_after_a_start_not_as_a_fresh_map(sprees):
    no_fb_memory(sprees)
    sprees.on_missions_updated(missions("AS-SiakaRiver.bms"))
    sprees._fb_restart_pending = False
    sprees.check_sprees([p(3, "Ace", 0)])
    sprees._missions_seen_at -= 300                      # five minutes without a list
    sprees.on_missions_updated(missions("TD-Pink.bms"))
    assert sprees._fb_restart_pending                   # waits for a fresh GameTime
    assert sprees._new_map_since is None                # never a fresh map
    sprees.check_sprees([p(3, "Ace", 7), p(4, "Ham", 2, 5, team=2)])
    sprees.check_sprees([p(3, "Ace", 7), p(4, "Ham", 2, 5, team=2)])
    assert first_bloods(sprees) == [] and sprees.helper == []


def test_another_server_is_decided_as_after_a_start(sprees):
    no_fb_memory(sprees)
    manual_mode.state.begin_connect("10.0.0.1", 4010, can_ask=False)
    sprees.on_missions_updated(missions("TD-Pink.bms"))
    sprees._fb_restart_pending = False
    manual_mode.state.begin_connect("10.0.0.2", 4010, can_ask=False)
    sprees.on_missions_updated(missions("TD-Pink.bms"))
    assert sprees._fb_restart_pending


# ---- 10 #1: first blood is never the next killer's ----------------------------------------

def test_a_refused_first_blood_ends_first_blood_for_the_round(sprees):
    sprees._first_blood_pending = True
    sprees._first_blood_failed("refused", "Dale")
    assert not sprees._first_blood_ready
    assert "not given to anyone else" in sprees.log_text.toPlainText()


# ---- 10 #6: the hand-over from the memory to the list --------------------------------------

def test_the_list_carries_on_from_what_the_memory_last_saw(sprees):
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0, team=2)])
    sprees._set_feed_live(True)
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0, team=2)])
    sprees._feed_events([kill("Badger"), kill("Badger")])       # 2 kills from memory
    sprees._feed.last_counts = {"badger": (2, 0), "ham": (0, 2)}
    sprees._set_feed_live(False)
    sprees.check_sprees([p(3, "Badger", 2), p(4, "Ham", 0, 2, team=2)])
    assert lines(sprees) == []                          # was 'KILLING SPREE! (3 Kills)' at 2


# ---- 10 #7: leaving and rejoining ------------------------------------------------------------

def test_a_streak_ends_when_the_player_leaves_the_server(sprees):
    sprees._set_feed_live(True)
    sprees._feed_events([kill("Bob")] * 4)
    sprees._feed_events([FeedEvent("left", "Bob")])
    sprees._feed_events([kill("Bob")])
    assert not any("RAMPAGE" in line for line in lines(sprees))


def test_a_newcomer_in_a_leavers_slot_does_not_get_his_streak(sprees):
    sprees.check_sprees([p(3, "Bob", 0), p(4, "Ham", 0, team=2)])
    sprees.check_sprees([p(3, "Bob", 4), p(4, "Ham", 0, 4, team=2)])
    sprees.helper.clear()
    sprees.check_sprees([p(4, "Ham", 0, 4, team=2)])                  # Bob left
    sprees.check_sprees([p(3, "Newguy", 0), p(4, "Ham", 0, 4, team=2)])
    sprees.check_sprees([p(3, "Newguy", 1), p(4, "Ham", 0, 5, team=2)])
    assert lines(sprees) == []


# ---- 10 #8: kill jumps and the death loop ------------------------------------------------------

def test_several_kills_in_one_read_say_only_the_highest_step(sprees):
    sprees._set_feed_live(True)
    sprees._feed_events([kill("Bob")] * 2)
    sprees._feed_events([kill("Bob")] * 3)               # 2 -> 5: crosses 3 and 5
    assert lines(sprees) == ["Bob is on a RAMPAGE! (5 Kills)"]


def test_a_kill_jump_that_cannot_happen_is_not_believed(sprees):
    sprees._set_feed_live(True)
    sprees._feed_events([kill("Bob")] * 12)
    assert lines(sprees) == []
    assert "not believed" in sprees.log_text.toPlainText()


def test_the_death_loop_ends_a_spree_once_and_sprees_carry_on(sprees):
    sprees._set_feed_live(True)
    sprees._feed_events([kill("Bob")] * 4)
    sprees.helper.clear()
    sprees._feed_events([death("Bob")] * 404)            # the spawn death loop
    assert lines(sprees) == ["Bob's 4-kill spree is over"]
    sprees.helper.clear()
    sprees._feed_events([kill("Bob")] * 3)
    assert lines(sprees) == ["Bob is on a KILLING SPREE! (3 Kills)"]


# ---- 10 #10: the lead when a player leaves -------------------------------------------------------

def tdm(*rows):
    return [p(i + 3, name, kills, team=team) for i, (name, team, kills) in enumerate(rows)]


def test_team_deathmatch_lead_does_not_flip_when_the_top_player_leaves(sprees, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(sprees._lead_watch, "_clock", lambda: clock[0])
    sprees.score_mode_source = lambda: score_lead.TDM
    sprees._note_players(tdm(("A", 1, 15), ("R1", 2, 25)))                # the helper's anchors
    sprees.score_tick(tdm(("Top", 1, 15), ("A", 1, 15), ("R1", 2, 25)))   # Joint Ops 30-25
    sprees.score_tick(tdm(("A", 1, 15), ("R1", 2, 25)))                    # Top left
    for _ in range(10):
        clock[0] += 10
        sprees.score_tick(tdm(("A", 1, 15), ("R1", 2, 25)))
    assert sprees.helper == []
    sprees.score_tick(tdm(("A", 1, 15), ("R1", 2, 31)))                    # Rebels really lead
    for _ in range(3):
        clock[0] += 10
        sprees.score_tick(tdm(("A", 1, 15), ("R1", 2, 31)))
    assert len(sprees.helper) == 1 and "Rebels" in lines(sprees)[0]


def test_deathmatch_leader_leaving_is_not_a_new_leader(sprees, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(sprees._lead_watch, "_clock", lambda: clock[0])
    sprees.score_mode_source = lambda: score_lead.DM
    dm = lambda *rows: [p(i + 3, n, k) for i, (n, k) in enumerate(rows)]   # noqa: E731
    sprees._note_players(dm(("Bob", 12), ("Cid", 11)))
    sprees.score_tick(dm(("Lead", 20), ("Bob", 12), ("Cid", 11)))
    sprees.score_tick(dm(("Bob", 12), ("Cid", 11)))
    for _ in range(10):
        clock[0] += 10
        sprees.score_tick(dm(("Bob", 12), ("Cid", 11)))
    assert sprees.helper == [] and sprees.said == []


# ---- 10 #16: the announcement budget ----------------------------------------------------------

def test_the_budget_drops_spree_ended_first_then_low_steps(sprees):
    sprees._chat_budget = 4
    sprees._set_feed_live(True)

    def kills(name, count):
        for _ in range(count):                              # one kill a read
            sprees._feed_events([kill(name)])

    for name in ("A", "B", "C"):
        kills(name, 4)
        sprees._feed_events([kill(name)])                   # the 5th: RAMPAGE, high step
    sprees.helper.clear()
    sprees._said_times = sprees._said_times[-3:]            # 3 said in the window
    sprees._feed_events([death("A")])                       # spree ended: dropped at 3 of 4
    kills("D", 3)                                           # step 0: dropped at 3 of 4
    kills("E", 7)                                           # 'E' 3 / 5 dropped, UNSTOPPABLE the 4th
    kills("F", 7)                                           # over the limit
    said = lines(sprees)
    assert said == ["E is UNSTOPPABLE! (7 Kills)"]
    assert "not said" in sprees.log_text.toPlainText()


def test_advance_and_secure_lead_is_held_and_spaced(sprees, monkeypatch):
    sprees._note_players([p(3, "Dale", 0), p(4, "Ham", 0, team=2)])
    sprees.announce_zone_capture(zone_rules.LeadEvent(2, 3, 5))
    assert sprees.helper == [] and sprees._aas_timer.isActive()   # held
    sprees.announce_zone_capture(zone_rules.LeadEvent(1, 3, 5))   # flipped back within the hold
    sprees._aas_timer.stop()
    sprees._aas_due()
    assert len(sprees.helper) == 1 and "Joint Ops" in lines(sprees)[0]
    sprees.announce_zone_capture(zone_rules.LeadEvent(2, 3, 5))
    sprees._aas_timer.stop()
    sprees._aas_due()                                    # within the gap: waits
    assert len(sprees.helper) == 1 and sprees._aas_timer.isActive()


# ---- 10 #11: the owner's lines ------------------------------------------------------------

def test_an_empty_step_says_nothing_and_is_named(sprees):
    sprees._spree_thresholds = {3: "", 5: "{player} on a SPREE of {kils}"}
    sprees._check_lines()
    text = sprees.spree_lines_warn.text()
    assert "3-kill step is empty" in text and "{kils} is not a placeholder" in text
    sprees._set_feed_live(True)
    sprees._feed_events([kill("Bob")] * 3)
    assert sprees.helper == []


def test_a_lone_colour_code_is_an_empty_line(sprees):
    sprees._say("SPREE", ["<cff0000>"], "Announce killing spree")
    assert sprees.helper == [] and sprees.said == []


def test_the_otherwise_line_asking_for_a_killer_is_named_and_logged(sprees):
    sprees.spree_end_plain_edit.setText("{killer} got {player}")
    sprees._spree_end_lines_changed()
    assert "can't use {killer}" in sprees.spree_end_warn.text()
    sprees._announce_spree_end("Bob", 5, "")
    assert sprees.helper == [] and "asks for {killer}" in sprees.log_text.toPlainText()


def test_an_emptied_lead_box_means_the_default_lines(sprees):
    sprees.lead_lines_edit.setPlainText("")
    assert sprees._lead_lines == list(al.LEAD_LINES)


# ---- 10 #12 / #17 / #19 / #15 ----------------------------------------------------------------

def test_the_page_says_where_kills_are_counted_from(sprees):
    assert "player list" in sprees.source_label.text()
    sprees._set_feed_live(True)
    assert "server's memory" in sprees.source_label.text()


def test_the_activity_log_is_capped(sprees):
    assert sprees.log_text.document().maximumBlockCount() == app_module.MESSAGE_LOG_LINES


def test_a_stock_line_is_cut_after_a_whole_word():
    line = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA is on a KILLING SPREE! (3 Kills)"
    assert al.render(line, 59, False) == "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA is on a KILLING SPREE! (3"
    zone = al.ZONE_LINE_PLAYER.replace("{player}", "PLATINUM-00ZE-1").replace(
        "{zone}", "Charlie").replace("{team}", "Joint Ops")
    assert len(zone) <= 59


class Store:
    def __init__(self):
        self.calls = []

    def update_players(self, rows):
        self.calls.append(list(rows))


def test_stats_are_written_once_per_list_and_only_when_changed(sprees):
    store = Store()
    sprees.messages_tab = type("M", (), {"_kd_enabled": True, "stats_store": store})()
    players = [p(i, f"P{i}", 1) for i in range(3, 20)]
    sprees.check_sprees(players)
    sprees.check_sprees(players)
    changed = [dict(row) for row in players]
    changed[0]["kills"] = "2"
    sprees.check_sprees(changed)
    assert [len(call) for call in store.calls] == [17, 1]
