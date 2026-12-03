"""The Spree tab counting from the server's memory (kill_feed_memory, 2026-12-03)."""

import pytest

from wolfrat import admin_commands, chat_markup
from wolfrat.kill_feed_memory import FeedEvent
from tests.test_announce_lines import make_tab, p, with_helper


@pytest.fixture
def sprees(qtbot, tmp_path, monkeypatch):
    said = []
    tab = make_tab(qtbot, tmp_path, monkeypatch, said)
    tab.said = said
    with_helper(tab)
    tab._set_feed_live(True)
    yield tab
    admin_commands.set_extended_chat(False)


def kill(name, victim="Ham", clock=1):
    return FeedEvent("kill", name, victim, clock)


def death(name, killer="", clock=2):
    return FeedEvent("death", name, killer, clock)


def visible(tab):
    return [chat_markup.visible(text) for _anchor, text in tab.helper]


def test_three_kills_from_memory_say_the_spree_at_once(sprees):
    for _ in range(3):
        sprees._feed_event(kill("Badger"))
    assert visible(sprees) == ["Badger is on a KILLING SPREE! (3 Kills)"]


def test_the_list_does_not_count_while_the_memory_does(sprees):
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0)])
    sprees.check_sprees([p(3, "Badger", 5), p(4, "Ham", 0, 5)])
    sprees.check_sprees([p(3, "Badger", 5, 1), p(4, "Ham", 1, 5)])
    assert sprees.helper == []


def test_spree_ended_names_the_killer_from_the_same_read(sprees):
    for _ in range(4):
        sprees._feed_event(kill("Badger"))
    sprees.helper.clear()
    sprees._feed_event(death("Badger", "Ham"))
    assert visible(sprees) == ["Ham ended Badger's 4-kill spree"]


def test_a_suicide_ends_it_without_a_killer(sprees):
    for _ in range(3):
        sprees._feed_event(kill("Colinsky"))
    sprees.helper.clear()
    sprees._feed_event(death("Colinsky"))
    assert visible(sprees) == ["Colinsky's 3-kill spree is over"]


def test_kill_then_death_then_kill_in_one_read_is_a_new_streak_of_one(sprees):
    """The Redneck case: the list saw K+1 D+1 and lost the kill made after the death."""
    for _ in range(2):
        sprees._feed_event(kill("elk road"))
    sprees._feed_event(death("elk road", "Ham"))
    for _ in range(3):
        sprees._feed_event(kill("elk road"))
    assert visible(sprees) == ["elk road is on a KILLING SPREE! (3 Kills)"]


def test_reset_starts_every_streak_again(sprees):
    for _ in range(2):
        sprees._feed_event(kill("Badger"))
    sprees._feed_event(FeedEvent("reset"))
    sprees._feed_event(kill("Badger"))
    assert sprees.helper == []
    assert sprees._mem_streaks == {"badger": 1}


def test_a_map_change_in_the_mission_list_keeps_the_memorys_count(sprees):
    sprees._last_map = "DM-RedneckChristmas.npj"
    sprees._feed_event(FeedEvent("reset"))
    sprees._feed_event(kill("Badger"))
    sprees._feed_event(kill("Badger"))
    sprees.on_missions_updated(["3: AS-SulawaSpaceportTAC.npj - () () () <CURRENT MISSION> <>"])
    sprees._end_timer.stop()                 # never read a real server from a test
    assert sprees._mem_streaks == {"badger": 2}
    sprees._feed_event(kill("Badger"))
    assert visible(sprees)[-1] == "Badger is on a KILLING SPREE! (3 Kills)"


def test_memory_lost_hands_the_streaks_to_the_list(sprees):
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0)])
    sprees._feed_event(kill("Badger"))
    sprees._feed_event(kill("Badger"))
    sprees._set_feed_live(False)
    sprees.check_sprees([p(3, "Badger", 1), p(4, "Ham", 0, 1)])
    assert visible(sprees) == ["Badger is on a KILLING SPREE! (3 Kills)"]


def test_memory_back_takes_the_streaks_from_the_list(sprees):
    sprees._set_feed_live(False)
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0)])
    sprees.check_sprees([p(3, "Badger", 2), p(4, "Ham", 0, 2)])
    sprees._set_feed_live(True)
    sprees._feed_event(kill("Badger"))
    assert visible(sprees) == ["Badger is on a KILLING SPREE! (3 Kills)"]
