"""No player !vote / !skip near the end of a map (Dale, 2026-12-03: "make it 3").

Players started 60 s votes in the last seconds and on the scoreboard.  With less
than 3 minutes left, or the round over, the vote is refused; !yes on a running
vote, admin commands and co-op maps (no clock) are untouched.
"""
from types import SimpleNamespace

import pytest

from tests.command_rig import rigs  # noqa: F401  (fixture)
from wolfrat import vote_end_guard as guard


@pytest.fixture
def rig(rigs):
    rig = rigs()
    rig.tab.messages_tab = SimpleNamespace(_kd_enabled=True, stats_store=SimpleNamespace(
        get_player=lambda name: None))
    return rig


def at(rig, minutes, over=False):
    rig.tab.minutes_left = lambda: minutes
    rig.tab.round_over_now = lambda: over


@pytest.mark.parametrize("minutes, over, late", [
    (None, None, False),      # co-op / unknown: allowed
    (None, False, False),
    (10, False, False),
    (3, False, False),        # 3 whole minutes left: still allowed
    (2, False, True),
    (1, False, True),
    (0, False, True),
    (20, True, True),         # scoreboard up: refused whatever the clock says
    (None, True, True),
])
def test_the_rule(minutes, over, late):
    assert guard.too_late(minutes, over) is late


def test_the_chat_line_fits_a_stock_server():
    assert len(guard.CHAT_LINE) <= 59


@pytest.mark.parametrize("text", ["!vote rapid strike", "!skip"])
def test_refused_in_the_last_minutes_in_game(rig, text):
    at(rig, 2)
    rig.game("Griefer", text)
    assert rig.server.chat == [guard.CHAT_LINE]
    assert rig.server.calls == []
    assert not rig.tab._vote_active and not rig.tab._skip_active


@pytest.mark.parametrize("text", ["!vote rapid strike", "!skip"])
def test_refused_on_the_scoreboard(rig, text):
    at(rig, 15, over=True)
    rig.game("Griefer", text)
    assert rig.server.chat == [guard.CHAT_LINE]
    assert not rig.tab._vote_active and not rig.tab._skip_active


@pytest.mark.parametrize("text", ["!vote rapid strike", "!skip"])
def test_the_phone_hears_the_longer_reason(rig, text):
    at(rig, 1)
    answer = rig.phone(text)
    assert answer == {"ok": False, "command": text.split()[0], "error": guard.PHONE_LINE}
    assert rig.server.chat == []


def test_a_vote_starts_with_time_to_spare(rig):
    at(rig, 3)
    rig.game("Griefer", "!vote rapid strike")
    assert rig.tab._vote_active
    assert guard.CHAT_LINE not in rig.server.chat


def test_a_skip_vote_starts_with_time_to_spare(rig):
    at(rig, 12)
    rig.game("Griefer", "!skip")
    assert rig.tab._skip_active or rig.server.calls     # running, or passed at once
    assert guard.CHAT_LINE not in rig.server.chat


def test_co_op_map_with_no_clock_is_allowed(rig):
    at(rig, None, over=None)
    rig.game("Griefer", "!vote rapid strike")
    assert rig.tab._vote_active


def test_yes_on_a_running_vote_still_counts_near_the_end(rig):
    at(rig, 10)
    rig.game("Griefer", "!vote rapid strike")
    assert rig.tab._vote_active
    voters = len(rig.tab._vote_voters)
    at(rig, 1)
    rig.game("Dale", "!yes")
    assert len(rig.tab._vote_voters) == voters + 1 or not rig.tab._vote_active   # counted (or passed)
    assert guard.CHAT_LINE not in rig.server.chat


def test_a_broken_clock_reader_never_blocks(rig):
    def boom():
        raise RuntimeError("no server")
    rig.tab.minutes_left = boom
    rig.tab.round_over_now = boom
    rig.game("Griefer", "!vote rapid strike")
    assert rig.tab._vote_active
