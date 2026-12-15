"""The owner's pick is kept by WHO it is across the 5 s refresh, and Ban /
Kick / Punt / Kill / Zero Score ask first, naming the player (review
2026-12-15, pattern 12; 04-players 6, 12-bans 3.4).

The table-level questions are answered by tests/conftest.py's stand-in:
``table_selection.ASKED`` lists what was asked, ``ANSWER`` is the reply.
"""
import os
import sys
from concurrent.futures import Future

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from wolfrat import table_selection  # noqa: E402
from wolfrat.bans_tab import BansTab  # noqa: E402
from wolfrat.jo_players import SlotInfo  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv[:1])


def players(*names):
    return [{"id": str(slot), "name": name, "team": "1", "class": "0",
             "kills": "0", "deaths": "0", "ping": "20", "revision": 3}
            for slot, name in names]


# ---- Players tab ------------------------------------------------------------------

class PlayerServer:
    def __init__(self):
        self.calls = []
        self.players = []

    def _log(self, msg):
        pass

    def refresh_players(self, *a, **k):
        pass

    def _done(self, *what):
        self.calls.append(what)
        future = Future()
        future.set_result(None)
        return future

    def punt_player(self, player, message=""):
        return self._done("punt", player.name)

    def kill_player(self, player):
        return self._done("kill", player.name)

    def zero_player(self, player):
        return self._done("zero", player.name)

    def warn_player(self, player, message=""):
        return self._done("warn", player.name)

    def send_chat(self, message):
        return self._done("chat", message)


@pytest.fixture
def ptab(qtbot, monkeypatch):
    from wolfrat.app import PlayersTab
    infos = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: infos.append(a[2]))
    server = PlayerServer()
    tab = PlayersTab(server)
    qtbot.addWidget(tab)
    tab.infos = infos
    return tab, server


def picked_name(tab):
    rows = tab.table.selectionModel().selectedRows()
    return tab.model.get_player_at(rows[0].row())["name"] if rows else None


def test_players_pick_follows_the_player_when_someone_joins(ptab):
    tab, server = ptab
    tab.update_players(players((3, "Alice"), (4, "Cheater"), (5, "Carol")))
    tab.table.selectRow(1)
    tab.update_players(players((3, "Alice"), (4, "Cheater"), (5, "Carol"), (6, "Eve")))
    assert picked_name(tab) == "Cheater"


def test_players_pick_never_lands_on_someone_else(ptab):
    """04-players 6: Alice leaves and Eve joins in one refresh: the row number
    used to point at Carol."""
    tab, server = ptab
    tab.update_players(players((3, "Alice"), (4, "Cheater"), (5, "Carol")))
    tab.table.selectRow(1)
    tab.update_players(players((4, "Cheater"), (5, "Carol"), (6, "Eve")))
    assert picked_name(tab) == "Cheater"
    tab.update_players(players((5, "Carol"), (6, "Eve"), (7, "Zed")))      # he left
    assert picked_name(tab) is None
    tab._admin_action("punt")
    assert server.calls == [] and tab.infos


def test_a_reused_slot_is_not_the_pick(ptab):
    tab, server = ptab
    tab.update_players(players((3, "Alice"), (4, "Cheater")))
    tab.table.selectRow(1)
    tab.update_players(players((3, "Alice"), (4, "Bob")))                   # slot 4, another player
    assert picked_name(tab) is None


def test_kick_ban_kill_zero_ask_first_and_name_the_player(ptab, monkeypatch):
    tab, server = ptab
    monkeypatch.setattr(tab.server, "_bans_tab", None, raising=False)
    tab.update_players(players((3, "Alice"), (4, "Cheater")))
    tab.table.selectRow(1)
    for action in ("punt", "ban", "kill", "zero"):
        tab._admin_action(action)
    assert [q for _t, q in table_selection.ASKED] == [
        "Kick Cheater off the server?",
        "Ban Cheater? Their name and address go on the ban list and they are removed from the server.",
        "Kill Cheater?",
        "Set Cheater's score to zero?",
    ]
    assert [c[:2] for c in server.calls if c[0] != "chat"] == [
        ("punt", "Cheater"), ("punt", "Cheater"), ("kill", "Cheater"), ("zero", "Cheater")]


def test_no_means_nothing_happens(ptab):
    tab, server = ptab
    tab.update_players(players((3, "Alice"), (4, "Cheater")))
    tab.table.selectRow(1)
    table_selection.ANSWER = False
    tab._admin_action("punt")
    assert server.calls == []


def test_player_who_left_while_the_question_was_open_is_not_touched(ptab, monkeypatch):
    tab, server = ptab
    tab.update_players(players((3, "Alice"), (4, "Cheater")))
    tab.table.selectRow(1)

    def answer_after_a_refresh(parent, title, question):
        tab.update_players(players((3, "Alice"), (5, "Bob")))              # poll lands meanwhile
        return True

    monkeypatch.setattr(table_selection, "confirm", answer_after_a_refresh)
    tab._admin_action("kill")
    assert server.calls == []
    assert tab.infos and "has left" in tab.infos[-1]


def test_warn_does_not_ask(ptab):
    tab, server = ptab
    tab.update_players(players((3, "Alice")))
    tab.table.selectRow(0)
    tab._admin_action("warn")
    assert table_selection.ASKED == [] and server.calls[0][:2] == ("warn", "Alice")


# ---- Bans tab "On the server now" ----------------------------------------------------

class FakeReader:
    def __init__(self):
        self.slots, self.status, self.available = [], "fake", True

    def read(self):
        return self.slots


class BansRig:
    def __init__(self, folder):
        self.now = 1_800_000_000.0
        self.punts, self.logged = [], []
        self.reader = FakeReader()
        self.tab = BansTab(str(folder), punt=lambda p, why: self.punts.append(p["name"]),
                           announce=lambda *_: None, log=self.logged.append, reader=self.reader,
                           clock=lambda: self.now, admin_name="Dale")

    def poll(self, *online):
        self.now += 5
        self.reader.slots = [SlotInfo(0, "Host", "")] + [
            SlotInfo(slot, n, ip) for slot, n, ip in online]
        self.tab.on_players([{"id": str(slot), "name": n} for slot, n, _ip in online])


def test_bans_pick_survives_a_refresh_and_the_right_player_is_banned(tmp_path):
    """12-bans 3.4 (probe2 F): Troll picked, Alice leaves, the ban hit Bob."""
    rig = BansRig(tmp_path)
    rig.poll((1, "Alice", "1.1.1.1"), (2, "Troll", "6.6.6.6"), (3, "Bob", "2.2.2.2"))
    rig.tab.online_table.selectRow(1)
    rig.poll((2, "Troll", "6.6.6.6"), (3, "Bob", "2.2.2.2"))
    rig.tab._ban_selected("both")
    assert [(e.kind, e.value) for e in rig.tab.bans.entries] == [("name", "Troll"), ("ip", "6.6.6.6")]
    assert rig.punts == ["Troll"]
    assert table_selection.ASKED[-1][1].startswith("Ban Troll?")


def test_bans_pick_cleared_when_the_player_leaves(tmp_path):
    rig = BansRig(tmp_path)
    rig.poll((1, "Alice", "1.1.1.1"), (2, "Troll", "6.6.6.6"))
    rig.tab.online_table.selectRow(1)
    rig.poll((1, "Alice", "1.1.1.1"), (3, "Bob", "2.2.2.2"))
    rig.tab._ban_selected("both")
    assert rig.tab.bans.entries == [] and rig.punts == []


def test_bans_no_means_no_ban(tmp_path):
    rig = BansRig(tmp_path)
    rig.poll((1, "Troll", "6.6.6.6"))
    rig.tab.online_table.selectRow(0)
    table_selection.ANSWER = False
    rig.tab._ban_selected(br_kind := "name")
    assert rig.tab.bans.entries == [] and br_kind == "name"


def test_ban_list_remove_keeps_its_pick_when_a_new_ban_is_added(tmp_path):
    rig = BansRig(tmp_path)
    rig.tab.ban_now("Old", reason="x", kind="name")
    rig.now += 10
    rig.tab.ban_now("Older", reason="y", kind="name")
    rows = {rig.tab.ban_table.item(r, 1).text(): r for r in range(rig.tab.ban_table.rowCount())}
    rig.tab.ban_table.selectRow(rows["Old"])
    rig.now += 10
    rig.tab.ban_now("Newest", reason="z", kind="name")            # drawn on top: rows move down
    assert rig.tab._selected_entry().value == "Old"
