"""The Now Playing tab (Dale, 2026-12-01): it only looks, it reads the server
once a second and only while it is the tab showing, and it fits the tab area a
1024x768 desktop leaves (about 1004 x 557)."""

import os
import sys

import pytest

from wolfrat import now_playing as n
from wolfrat.now_playing import Flag, Hill, Player, Snapshot, TeamScore, Zone

keep_alive = []


@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    keep_alive.append(app)
    return app


def settle(app):
    for _ in range(20):
        app.processEvents()


def as_snapshot(players=()):
    zones = tuple(Zone(number, 1 if number <= 3 else 2, 1.0 if number != 3 else 0.5, 40.0,
                       2 if number == 3 else 0, 3 if number == 3 else 0, (200.0 * number, 150.0 * number, 20.0))
                  for number in range(1, 7))
    return Snapshot(game_type=n.GAME_AAS, mission="AS-Test.npj", seconds_left=754.0, limit_min=30,
                    zones=zones, teams={1: TeamScore(kills=12), 2: TeamScore(kills=9)}, players=tuple(players))


def squad(count=9):
    return [Player(f"{'J' if team == 1 else 'R'}{i}", team, pos=(600.0 + i, 450.0, 20.0), kills=i, health=80,
                   weapon="M4") for team in (1, 2) for i in range(count)]


class Reader:
    """Stands in for the Bans tab's reader: a handle, or none with a reason."""

    def __init__(self, handle=None, status="The game server is not on this PC."):
        self._handle, self.status, self.asked = handle, status, 0

    def handle(self):
        self.asked += 1
        return self._handle


class Match:
    def __init__(self, snapshot):
        self.snapshot, self.reads = snapshot, 0

    def read(self, _handle):
        self.reads += 1
        return self.snapshot


def make_tab(qapp, **kwargs):
    from wolfrat.app import DARK_STYLE
    from wolfrat.now_playing_tab import NowPlayingTab
    qapp.setStyleSheet(DARK_STYLE)
    tab = NowPlayingTab(**kwargs)
    keep_alive.append(tab)
    return tab


def test_the_tab_fits_1024x768_and_both_player_lists_keep_their_rows(qapp):
    tab = make_tab(qapp)
    tab.resize(1004, 557)
    tab.show()
    tab._timer.stop()
    tab.show_snapshot(as_snapshot(squad()), {"map_title": "AS Test", "next_title": "TK Next", "connected": True})
    settle(qapp)
    hint = tab.minimumSizeHint()
    assert hint.width() <= 1004 and hint.height() <= 557, (hint.width(), hint.height())
    for part in (tab.strip, tab.panel, tab.diagram, tab.feed_list, *tab.tables):
        assert part.height() >= part.minimumSizeHint().height(), (type(part).__name__, part.height())
    for table in tab.tables:
        assert table.rowCount() == 9
        assert table.viewport().height() // table.verticalHeader().defaultSectionSize() >= 6
    assert tab.map_lbl.text() == "AS Test" and tab.next_lbl.text() == "TK Next"
    assert tab.time_lbl.text() == "12:34" and tab.type_lbl.text() == "ADVANCE AND SECURE"
    assert [cap.text() for cap in tab.list_caps] == ["JOINT OPS (9)", "REBELS (9)"]
    tab.hide()


def test_it_reads_only_while_it_is_the_tab_showing(qapp):
    match = Match(as_snapshot())
    reader = Reader(handle=object())
    tab = make_tab(qapp, reader=reader, server_info=lambda: {"connected": True}, match_reader=match)
    settle(qapp)
    assert match.reads == 0 and reader.asked == 0 and not tab._timer.isActive()      # never shown: never read
    tab.show()
    settle(qapp)
    assert match.reads == 1 and tab._timer.isActive() and tab._timer.interval() == 1000
    assert tab.status_lbl.text().startswith("Live from the game server")
    tab.hide()
    settle(qapp)
    assert not tab._timer.isActive()


def test_without_the_server_on_this_pc_it_shows_the_admin_ports_players(qapp):
    tab = make_tab(qapp, reader=Reader(), server_info=lambda: {"connected": True, "map_title": "AS Test",
                                                               "left_min": 12, "limit_min": 30})
    tab.on_players([{"name": "Mako", "team": "1", "kills": "7", "deaths": "2", "ping": "44"},
                    {"name": "Hex", "team": "2", "kills": "3", "deaths": "1", "ping": "80"}])
    tab.refresh()
    assert tab.snapshot.from_memory is False
    assert tab.status_lbl.text() == "From the admin port only. The game server is not on this PC."
    assert tab.time_lbl.text() == "12 min" and tab.map_lbl.text() == "AS Test"
    assert tab.tables[0].item(0, 0).text() == "Mako" and tab.tables[1].item(0, 1).text() == "3"
    assert tab.tables[0].item(0, 5).text() == "-" and tab.tables[0].item(0, 7).text() == ""   # no health, no place


def test_not_connected_shows_nothing_from_an_old_match(qapp):
    match = Match(as_snapshot(squad(2)))
    tab = make_tab(qapp, reader=Reader(handle=object()), server_info=lambda: {"connected": False},
                   match_reader=match)
    tab.show_snapshot(as_snapshot(squad(2)), {"connected": True})
    tab.refresh()
    assert match.reads == 0 and tab.snapshot is None
    assert tab.status_lbl.text() == "Not connected to a game server."
    assert all(table.rowCount() == 0 for table in tab.tables)


def test_the_objective_rows_by_game_type():
    from wolfrat.now_playing_tab import NEEDS_SERVER, objective_rows
    rows = objective_rows(as_snapshot())
    assert [row.badge for row in rows] == list("ABCDEF")
    c = rows[2]
    assert (c.bar, c.counts, c.note, c.tone) == (0.5, (2, 3), "Under attack", "hot")
    assert rows[0].title == "Nobody inside" and rows[0].counts is None and rows[3].note == "On the front line"

    hill = Snapshot(game_type=n.GAME_TKOTH, hill_limit_s=420, hills=(Hill((0.0, 0.0, 0.0), 8.0),),
                    teams={1: TeamScore(hold_s=210, holders=1), 2: TeamScore()},
                    players=(Player("Mako", 1, pos=(2.0, 1.0, 0.0)), Player("Hex", 2, pos=(60.0, 0.0, 0.0))))
    rows = objective_rows(hill)
    assert rows[0].title == "Joint Ops hold the hill"
    assert (rows[1].title, rows[1].bar, rows[1].note) == ("Mako", 0.5, "held 3:30")
    assert rows[2].title == "nobody on the hill" and rows[3].title == "The hill is 16 m across."

    ball = Snapshot(game_type=n.GAME_FB, flags=(Flag(0, (0.0, 0.0, 0.0), carrier="Hex", carrier_team=2),))
    assert (objective_rows(ball)[0].title, objective_rows(ball)[0].note) == ("The ball", "Carried by Hex")

    plain = n.plain_snapshot([{"name": "Mako", "team": "1", "kills": "7"}])
    assert objective_rows(plain)[-1].title == NEEDS_SERVER


def test_a_game_without_teams_lists_the_players_in_two_halves(qapp):
    tab = make_tab(qapp)
    players = tuple(Player(f"P{i}", 1, kills=i) for i in range(5))
    lists = tab.player_lists(Snapshot(game_type=n.GAME_DM, players=players))
    assert [caption for caption, _colour, _rows in lists] == ["PLAYERS 1 TO 3", "PLAYERS 4 TO 5"]
    assert [p.name for p in lists[0][2]] == ["P4", "P3", "P2"] and [p.name for p in lists[1][2]] == ["P1", "P0"]


def test_the_feed_and_the_graph_start_again_on_a_new_map(qapp):
    tab = make_tab(qapp)
    tab.show_snapshot(as_snapshot(), {})
    taken = as_snapshot()
    taken = Snapshot(**{**taken.__dict__, "zones": tuple(
        Zone(z.number, 1 if z.number <= 4 else 2, z.secure, z.radius, z.friends, z.enemies, z.pos)
        for z in taken.zones)})
    tab.show_snapshot(taken, {})
    assert tab.feed_list.count() == 1 and tab.feed_list.item(0).text() == "12:34  Joint Ops took zone D"
    assert len(tab._graph) == 1
    tab.show_snapshot(Snapshot(game_type=n.GAME_TDM, mission="TD-Next.bms"), {})
    assert tab.feed_list.item(0).text().endswith("New map: TD-Next.bms")


def test_co_op_gets_objectives_by_name_the_mission_time_and_one_player_list(qapp):
    from wolfrat.now_playing_tab import objective_rows
    snapshot = Snapshot(game_type=0x10020, mission="CO-Test.bms", coop=(1, 3), ai=(37, 84), running_s=754.0,
                        objectives=(n.Objective(1, "Eliminate all resistance", done=True),
                                    n.Objective(2, "Destroy radio equipment"),
                                    n.Objective(3, "Reach final waypoint", shown=False)),
                        failed=("Player dies",), bots=(n.Bot(2, (300.0, 40.0, 2.0)),),
                        players=(Player("Mako", 1, pos=(5.0, 5.0, 1.0), kills=4), Player("Hex", 1, kills=9)))
    rows = objective_rows(snapshot)
    assert [(row.badge, row.title, row.note) for row in rows[:3]] == [
        ("1", "Eliminate all resistance", "Done"), ("2", "Destroy radio equipment", "To do"),
        ("3", "Reach final waypoint", "Not given to the players yet")]
    assert rows[3].title == "Failed: Player dies" and rows[3].plain
    assert (rows[4].badge, rows[4].title, rows[4].bar) == ("37", "Enemies left: 37 of 84", 37 / 84)

    tab = make_tab(qapp)
    tab.resize(1004, 557)
    tab.show()
    tab._timer.stop()
    tab.show_snapshot(snapshot, {"map_title": "CO Test", "connected": True})
    settle(qapp)
    assert tab.time_lbl.text() == "12:34" and tab.time_cap.text() == "MISSION TIME, NO LIMIT"
    assert tab.list_caps[0].text() == "PLAYERS (2)" and tab.tables[0].item(0, 0).text() == "Hex"
    assert not tab.tables[1].isVisible() and tab.tables[0].width() > 900          # one list, the full width
    assert tab.diagram.bounds(snapshot) is not None                                # the bots are on the drawing
    tab.show_snapshot(as_snapshot(squad(2)), {"connected": True})                  # back to a team game
    settle(qapp)
    assert tab.tables[1].isVisible() and tab.tables[0].width() < 520
    tab.hide()
