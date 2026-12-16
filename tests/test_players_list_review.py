"""review-1215 tabs-players: the Players list (04-players #8 Punt reason, #53 sorting)."""

from concurrent.futures import Future
from types import SimpleNamespace

from tests.test_table_selection import picked_name, players, ptab  # noqa: F401  (fixture)


def _accepting(server):
    """The rig's fake answers None; a real server's result is accepted + verified."""
    def done(*what):
        server.calls.append(what)
        future = Future()
        future.set_result(SimpleNamespace(accepted=True, verified=True, replies=()))
        return future
    server._done = done


def test_the_typed_reason_goes_with_the_kick(ptab, qtbot):
    tab, server = ptab
    _accepting(server)
    tab.update_players(players((3, "Alice"), (4, "Cheater")))
    tab.table.selectRow(1)
    tab.msg_input.setText("wall hack")
    tab._admin_action("punt")
    qtbot.waitUntil(lambda: ("chat", "Cheater has been kicked: wall hack") in server.calls, timeout=2000)


def test_no_reason_is_the_plain_line(ptab, qtbot):
    tab, server = ptab
    _accepting(server)
    tab.update_players(players((3, "Alice"), (4, "Cheater")))
    tab.table.selectRow(1)
    tab._admin_action("punt")
    qtbot.waitUntil(lambda: ("chat", "Cheater has been kicked") in server.calls, timeout=2000)


def _with(rows):
    out = players(*[(slot, name) for slot, name, _k in rows])
    for row, (_slot, _name, kills) in zip(out, rows):
        row["kills"] = str(kills)
    return out


def test_click_a_column_title_to_sort_and_the_pick_follows(ptab):
    tab, server = ptab
    tab.update_players(_with([(3, "Alice", 2), (4, "Cheater", 30), (5, "carol", 9)]))
    tab.table.selectRow(0)                              # Alice
    tab._sort_by(4)                                     # Kills: most first
    order = [tab.model.get_player_at(r)["name"] for r in range(3)]
    assert order == ["Cheater", "carol", "Alice"]
    assert picked_name(tab) == "Alice"
    tab._sort_by(4)                                     # again: the other way round
    assert [tab.model.get_player_at(r)["name"] for r in range(3)] == ["Alice", "carol", "Cheater"]
    tab._sort_by(1)                                     # Name, any case
    assert [tab.model.get_player_at(r)["name"] for r in range(3)] == ["Alice", "carol", "Cheater"]
    # a refresh keeps the order chosen
    tab.update_players(_with([(5, "carol", 9), (6, "Bob", 1), (4, "Cheater", 31), (3, "Alice", 2)]))
    assert [tab.model.get_player_at(r)["name"] for r in range(4)] == ["Alice", "Bob", "carol", "Cheater"]
    assert picked_name(tab) == "Alice"
