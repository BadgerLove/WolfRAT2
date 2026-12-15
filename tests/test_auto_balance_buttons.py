"""The Players tab's Team Balance buttons and the line above them (review 2026-12-15, report
04-players 35, 36, 62, 64 / balance helper B11, B13, B15, B17)."""

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QMessageBox

from wolfrat import auto_balance as ab
from wolfrat.admin_commands import PlayerEntry
from wolfrat.auto_balance_panel import AutoBalancePanel
from tests.test_coop_guard import AAS, COOP, ButtonServer


def _tab(qtbot, tmp_path, players=(), game_type=None, with_panel=True):
    from wolfrat.app import PlayersTab
    server = ButtonServer(False)
    server.players = list(players)
    tab = PlayersTab(server)
    qtbot.addWidget(tab)
    panel = None
    if with_panel:
        panel = AutoBalancePanel(str(tmp_path), say=lambda _t: None, move=lambda *_a: None,
                                 set_jo_balance=lambda _on: None)
        panel.game_type_source = lambda: game_type
        panel.current_map_source = lambda: "AAS-Doslin.bms"
        tab.balance_layout.addWidget(panel)
    return tab, server, panel


def _side(team, count, kills=0, first=10):
    return [{"id": str(first + i), "name": f"T{team}P{i}", "team": str(team), "kills": str(kills)}
            for i in range(count)]


# ---- 62 / B15: the line above the buttons -----------------------------------------------------------

def test_the_line_judges_the_numbers_not_the_kills(qtbot, tmp_path):
    tab, _server, _panel = _tab(qtbot, tmp_path, game_type=AAS)
    tab.update_players(_side(1, 8, kills=10) + _side(2, 8, kills=12, first=50))      # 80 to 96 kills, 8 v 8
    assert "UNEVEN" not in tab.balance_label.text() and "UNBALANCED" not in tab.balance_label.text()
    assert tab.balance_label.text().startswith("Joint Ops: 8 players (80 kills)  |  Rebels: 8 players (96 kills)")
    tab.update_players(_side(1, 5) + _side(2, 3, first=50))
    assert tab.balance_label.text().endswith("UNEVEN NUMBERS")


def test_the_line_says_no_players_co_op_and_not_a_team_game(qtbot, tmp_path):
    tab, _server, _panel = _tab(qtbot, tmp_path, game_type=AAS)
    tab.update_players([])
    assert tab.balance_label.text() == "No players"
    tab, _server, _panel = _tab(qtbot, tmp_path, game_type=COOP)
    tab.update_players(_side(1, 8))
    assert tab.balance_label.text() == "Co-op map: 8 players against the bots"
    tab, _server, _panel = _tab(qtbot, tmp_path, game_type=0x00000)                 # deathmatch
    tab.update_players(_side(1, 3))
    assert tab.balance_label.text() == "Not a team game: 3 players"


def test_king_of_the_hill_shows_its_two_teams(qtbot, tmp_path):
    tab, _server, _panel = _tab(qtbot, tmp_path, game_type=0x00001)                 # Dale: two teams
    tab.update_players(_side(1, 3) + _side(2, 3, first=50))
    assert tab.balance_label.text().startswith("Joint Ops: 3 players")


def test_the_line_shows_a_four_team_game_and_does_not_call_it_uneven(qtbot, tmp_path):
    tab, _server, _panel = _tab(qtbot, tmp_path, game_type=0x10000)
    tab.update_players(_side(1, 2) + _side(2, 2, first=50) + _side(3, 6, first=70) + _side(4, 1, first=90))
    text = tab.balance_label.text()
    assert "Team 3: 6" in text and "Team 4: 1" in text and "four teams" in text and "UNEVEN" not in text


# ---- 64 / B17: Mix with too few, the answers to the owner -------------------------------------------

def test_mix_with_fewer_than_two_players_on_a_side_tells_the_owner_not_the_game(qtbot, tmp_path, monkeypatch):
    told, sent = [], []
    monkeypatch.setattr(QMessageBox, "information", lambda _w, title, text: told.append((title, text)))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytest.fail("should not ask"))
    tab, server, _panel = _tab(qtbot, tmp_path, players=[
        {"id": "7", "name": "Alice", "team": "1"}, {"id": "8", "name": "Spec", "team": "0"},
        {"id": "9", "name": "Spec2", "team": "0"}])
    server.send_chat = lambda *a, **k: sent.append(a)
    tab._shuffle_teams()
    assert sent == [] and told and told[0][0] == "Mix Teams" and "at least 2" in told[0][1]


def test_mix_question_counts_only_players_on_a_side(qtbot, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda _w, _t, text, *a, **k: asked.append(text) or QMessageBox.StandardButton.No)
    tab, _server, _panel = _tab(qtbot, tmp_path, players=_side(1, 2) + _side(2, 2, first=50)
                                + [{"id": "70", "name": "Spec", "team": "0"}])
    tab._shuffle_teams()
    assert "all 4 players" in asked[0]


# ---- 35 / B11: the automatic balance hears of a manual move -----------------------------------------

def test_a_finished_balance_tells_the_automatic_balance_who_moved(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: pytest.fail("nothing to tell"))
    tab, _server, panel = _tab(qtbot, tmp_path, game_type=AAS)
    tab._team_moves_done("Balance Teams", ("Swapping Alice", "Swapping Bob"))
    assert {"alice", "bob"} <= panel.balancer._moved and panel.balancer.state == "cooldown"


def test_a_refusal_or_a_failure_is_shown_to_the_owner(qtbot, tmp_path, monkeypatch):
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda _w, title, text: told.append((title, text)))
    tab, _server, panel = _tab(qtbot, tmp_path, game_type=AAS)
    tab._team_moves_done("Balance Teams", ("Teams are already balanced (within 1 player)",))
    tab._team_moves_failed("Mix Teams", "team plan is stale: Bob changed teams")
    assert told == [("Balance Teams", "Teams are already balanced (within 1 player)"),
                    ("Mix Teams", "The teams were not changed: team plan is stale: Bob changed teams")]
    assert panel.balancer.state == "idle"


# ---- 36 / B13: four teams at the server manager -----------------------------------------------------

def test_balance_and_mix_refuse_a_four_team_game():
    from dataclasses import replace
    from wolfrat.protocol import ServerManager
    from tests.test_server_manager import FakeSession
    manager = ServerManager(session_factory=FakeSession, verification_attempts=3, verification_delay=0)
    assert manager.connect("127.0.0.1", 4000, "admin", "pw")[0]
    session = manager._session
    session.snapshot = replace(session.snapshot, revision=8, players=(
        PlayerEntry(0, "host", 1, revision=8),
        PlayerEntry(7, "A", 1, revision=8), PlayerEntry(8, "B", 1, revision=8),
        PlayerEntry(9, "C", 1, revision=8), PlayerEntry(10, "D", 3, revision=8)))
    sent = len(session.specs)
    for workflow in (manager.mix_teams(), manager.shuffle_teams()):
        assert workflow.messages == (manager.FOUR_TEAM_REFUSAL,)
    assert len(session.specs) == sent                    # nothing sent to the server
    assert ab.extra_teams([{"id": "10", "team": "3"}]) == 1
