"""Mods tab with ranks: real widgets, real chat gate, fake server."""
import json
import os
import sys

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QComboBox

from wolfrat.app import DesktopRuntime, MissionsStore, ModsTab
from wolfrat.mod_ranks import ADMIN, MODERATOR

_app = QApplication.instance() or QApplication(sys.argv[:1])


class FakeServer:
    def __init__(self):
        self.players = [
            {"name": name, "id": number, "team": 1, "revision": 7}
            for number, name in enumerate(("Ham", "Dale", "Griefer"), 3)
        ]
        self.missions = []
        self.mission_entries = []

    def _log(self, msg):
        pass

    def send_chat(self, msg):
        pass


class Rig:
    def __init__(self, folder, mods_file=None):
        self.rt = DesktopRuntime.isolated(folder)
        self.path = str(self.rt.path("wolfrat_mods.json"))
        if mods_file is not None:
            with open(self.path, "w") as f:
                json.dump(mods_file, f)
        self.tab = self.build()

    def build(self):
        tab = ModsTab(FakeServer(), MissionsStore(self.rt), self.rt)
        self.said, self.actions = [], []
        tab._send_mod_chat = lambda msg, ctx="": self.said.append(msg)
        tab._submit_mod_action = lambda op, **kw: self.actions.append(kw["context"])
        panel = tab.ranks_panel
        self.warned, self.answers = [], []
        panel._warn = self.warned.append
        panel._ask_name = lambda *a: self.answers.pop(0)
        return tab

    def saved(self):
        with open(self.path) as f:
            return json.load(f)

    def who_column(self, command):
        table = self.tab.cmd_table
        for row in range(table.rowCount()):
            if table.item(row, 0).text().startswith(command):
                return table.item(row, 1).text().rpartition("Ranks: ")[2]
        raise AssertionError(command)


def test_upgrade_keeps_old_mods_as_moderators_and_their_vote_settings(tmp_path):
    rig = Rig(tmp_path, {"mods": ["Ham", "Dale"], "vote_enabled": False, "vote_threshold": 70})
    assert rig.tab.roster.members() == [("Dale", MODERATOR), ("Ham", MODERATOR)]
    assert rig.tab._vote_enabled is False and rig.tab._vote_threshold == 70
    assert rig.tab.ranks_panel.people_table.rowCount() == 2


def test_gate_moderator_can_kick_but_not_ban_and_is_told_why(tmp_path):
    rig = Rig(tmp_path, {"mods": ["Ham"]})
    rig.tab._check_mod_command("Ham: !kick Griefer")
    assert rig.actions == ["Kick Griefer"]
    rig.tab._check_mod_command("Ham: !ban Griefer")
    assert rig.actions == ["Kick Griefer"]
    assert rig.said == ["!ban is not allowed for Moderator."]
    assert "not allowed" in rig.tab.mod_log.item(rig.tab.mod_log.count() - 1).text()
    # strangers are still ignored silently, web admin still does everything
    rig.tab._check_mod_command("Griefer: !ban Ham")
    assert len(rig.said) == 1 and len(rig.actions) == 1
    # ...but only from the phone page, never from a chat line that says so
    rig.tab._check_mod_command("[ADMIN] !ban Griefer")
    assert len(rig.actions) == 1
    assert rig.tab.run_web_command("!ban Griefer") == {"ok": True, "command": "!ban"}
    assert rig.actions[-1] == "Ban Griefer"


def test_promote_to_admin_from_the_people_page_saves_and_unlocks_ban(tmp_path):
    rig = Rig(tmp_path, {"mods": ["Dale", "Ham"]})
    table = rig.tab.ranks_panel.people_table
    assert table.item(0, 0).text() == "Dale"
    combo = table.cellWidget(0, 1)
    assert isinstance(combo, QComboBox)
    combo.setCurrentText(ADMIN)

    assert rig.saved()["mod_ranks"] == {"Dale": ADMIN, "Ham": MODERATOR}
    assert rig.saved()["mods"] == ["Dale", "Ham"]
    rig.tab._check_mod_command("Dale: !ban Griefer")
    assert rig.actions == ["Ban Griefer"]
    assert rig.tab.ranks_panel.rank_list.item(0).text() == "Admin  (1)"

    again = Rig(tmp_path)  # restart
    assert again.tab.roster.rank_of("dale").name == ADMIN


def test_custom_rank_gets_some_admin_commands(tmp_path):
    rig = Rig(tmp_path, {"mods": ["Ham"]})
    panel = rig.tab.ranks_panel
    rig.answers = ["Super Moderator"]
    panel._new_rank()
    assert panel.rank_list.currentItem().text() == "Super Moderator  (0)"
    assert panel._perm_boxes["kick"].isChecked()      # copy of Moderator
    assert not panel._perm_boxes["ban"].isChecked()
    panel._perm_boxes["ban"].setChecked(True)
    assert rig.who_column("!ban") == "Admin, Super Moderator"

    panel.people_table.cellWidget(0, 1).setCurrentText("Super Moderator")
    rig.tab._check_mod_command("Ham: !ban Griefer")
    rig.tab._check_mod_command("Ham: !map crossroads")
    assert rig.actions == ["Ban Griefer"]
    assert rig.said == ["!map is not allowed for Super Moderator."]

    again = Rig(tmp_path)
    assert again.tab.roster.allows("ham", "!ban")
    assert not again.tab.roster.allows("ham", "!map")


def test_admin_is_an_ordinary_rank_it_can_be_unticked_renamed_and_deleted(tmp_path):
    """Dale, 2026-12-06: ranks are the server owner's to set up; Admin is there
    to start with, but it is custom and can be changed or renamed."""
    rig = Rig(tmp_path, {"mods": ["Dale", "Ham"], "mod_ranks": {"Dale": "Admin"}})
    panel = rig.tab.ranks_panel
    panel.rank_list.setCurrentRow(0)
    boxes = panel._perm_boxes
    assert all(box.isEnabled() for box in boxes.values())
    # On a server from before, Admin still has everything it had; !mod is new and off.
    # commands added after Admin stopped being built in start unticked, for Admin too
    later = ("mod", "autobalance", "mmrbalance", "reload")
    assert all(box.isChecked() for key, box in boxes.items() if key not in later)
    assert not any(boxes[key].isChecked() for key in later)
    assert not boxes["mod"].isChecked()
    assert panel.rename_rank_btn.isEnabled() and panel.delete_rank_btn.isEnabled()
    assert "always has every command" not in panel.rank_hint.text()
    assert "Tick the commands a Admin may type" in panel.rank_hint.text()

    boxes["ban"].setChecked(False)                     # an Admin without every power
    assert rig.who_column("!kick") == "Admin, Moderator"
    rig.tab._check_mod_command("Dale: !ban Griefer")
    assert rig.actions == [] and rig.said == ["!ban is not allowed for Admin."]
    saved = {rank["name"]: rank["permissions"] for rank in rig.saved()["ranks"]}
    assert "ban" not in saved[ADMIN] and "kick" in saved[ADMIN]
    assert rig.saved()["ranks_version"] == 2

    rig.answers = ["Server Owner"]
    panel._rename_rank()
    assert rig.tab.roster.rank_names() == ["Server Owner", MODERATOR]
    assert rig.tab.roster.rank_of("dale").name == "Server Owner"
    assert panel.rank_list.currentItem().text() == "Server Owner  (1)"

    again = Rig(tmp_path)                              # restart: as the owner left it
    assert again.tab.roster.rank_names() == ["Server Owner", MODERATOR]
    assert not again.tab.roster.allows("dale", "!ban") and again.tab.roster.allows("dale", "!kick")

    panel = again.tab.ranks_panel
    panel.people_table.cellWidget(0, 1).setCurrentText(MODERATOR)     # Dale moves down
    panel.rank_list.setCurrentRow(0)
    panel._delete_rank()
    assert again.tab.roster.rank_names() == [MODERATOR] and again.warned == []
    assert not panel.delete_rank_btn.isEnabled()       # the last rank stays
    assert panel.new_rank_combo.currentText() == MODERATOR


def test_delete_rank_with_people_in_it_is_refused_in_plain_words(tmp_path):
    rig = Rig(tmp_path, {"mods": ["Ham"]})
    panel = rig.tab.ranks_panel
    rig.answers = ["Trial", "admin"]
    panel._new_rank()
    panel.people_table.cellWidget(0, 1).setCurrentText("Trial")
    panel._delete_rank()
    assert "Move them to another rank first" in rig.warned[0]
    panel._new_rank()  # name clash with a built-in
    assert "already a rank" in rig.warned[1]
    panel.people_table.cellWidget(0, 1).setCurrentText(MODERATOR)
    panel.rank_list.setCurrentRow(2)
    panel._delete_rank()
    assert rig.tab.roster.rank_names() == [ADMIN, MODERATOR]
    assert [r["name"] for r in rig.saved()["ranks"]] == [ADMIN, MODERATOR]


def test_add_and_remove_people(tmp_path):
    rig = Rig(tmp_path)
    panel = rig.tab.ranks_panel
    panel.set_online_players(["Ham", "", "Dale"])
    assert panel.player_combo.count() == 2
    panel.player_combo.setCurrentText("Dale")
    panel.new_rank_combo.setCurrentText(ADMIN)
    panel._add_online()
    panel.mod_input.setText("  Ham ")
    panel.new_rank_combo.setCurrentText(MODERATOR)
    panel._add_typed()
    panel._add_typed()  # empty box: told, nothing added
    assert rig.warned == ["Type the player's name in the box first."]
    assert rig.saved()["mod_ranks"] == {"Dale": ADMIN, "Ham": MODERATOR}
    assert rig.tab.mods == {"dale": "Dale", "ham": "Ham"}  # entrance panel still fed
    panel.people_table.selectRow(1)
    panel._remove_selected()
    assert rig.saved()["mods"] == ["Dale"]


def test_quick_add_says_why_when_it_cannot_add(tmp_path):
    """Up to 2.8.8 +Add did nothing at all with no player picked (the box
    still reads 'Select online player...'), nobody online, or someone
    already on the list - an admin took it for a broken button."""
    rig = Rig(tmp_path, {"mods": ["Ham"]})
    panel = rig.tab.ranks_panel
    panel._add_online()
    assert "Nobody is online" in rig.warned[-1]

    panel.set_online_players(["JustAPlayer", "Ham"])
    assert panel.player_combo.currentIndex() == -1
    panel._add_online()
    assert rig.warned[-1] == "Pick a player from the Quick add list first."

    panel.player_combo.setCurrentText("Ham")
    panel._add_online()
    assert rig.warned[-1].startswith("Ham is already on the list as Moderator.")
    panel.mod_input.setText("ham")
    panel._add_typed()
    assert rig.warned[-1].startswith("ham is already on the list as Moderator.")
    assert panel.mod_input.text() == "ham"  # kept so they can fix it

    panel.player_combo.setCurrentText("JustAPlayer")
    panel._add_online()
    assert len(rig.warned) == 4
    assert rig.tab.roster.rank_of("justaplayer").name == MODERATOR


def test_rank_column_is_wide_enough_for_the_longest_rank_name(tmp_path):
    """2.6.6 as first released sized the column once, to its heading: on a
    fresh install the drop-down was clipped to 'Admi', and a long custom rank
    name was cut off."""
    rig = Rig(tmp_path)
    panel = rig.tab.ranks_panel
    rig.tab.resize(1200, 700)
    rig.tab.show()
    _app.processEvents()
    panel.mod_input.setText("Ham")
    panel._add_typed()
    rig.answers = ["Senior Super Moderator"]
    panel._new_rank()
    _app.processEvents()
    table = panel.people_table
    combo = table.cellWidget(0, 1)
    text = combo.fontMetrics().horizontalAdvance("Senior Super Moderator")
    assert table.columnWidth(1) >= text + 40
    assert combo.width() >= text + 40
    rig.tab.hide()
