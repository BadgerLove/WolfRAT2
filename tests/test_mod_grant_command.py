"""!mod and !unmod typed in the game and on the phone page, on the real Mods
tab (tests/command_rig.py): who gets a rank, who may give it, what is said and
when the lightning cracks.

The rig's moderators: Dale (Admin) and Ham (Moderator), in a mods file from
before Admin became an ordinary rank.  On the server: Ham, Dale and Griefer."""

import json
import random

from tests.command_rig import rig, rigs  # noqa: F401  (fixtures)
from wolfrat import admin_commands, chat_markup
from wolfrat import mod_grant
from wolfrat.mod_ranks import ADMIN, MODERATOR

LINE = "Griefer has been granted Moderator powers!"


def switch_on(rig, **settings):
    """The owner ticks '!mod / !unmod' for the Admin rank on the Ranks page
    (and sets what the test needs in the announcement box)."""
    ranks_page = rig.tab.ranks_panel
    ranks_page.rank_list.setCurrentRow(rig.tab.roster.rank_names().index(ADMIN))
    ranks_page._perm_boxes["mod"].setChecked(True)
    panel = rig.tab.grant_panel
    for key, value in settings.items():
        getattr(panel, f"{key}_cb").setChecked(value)
    panel._rng = random.Random(1)
    return panel


def ranks(rig):
    return dict(rig.tab.roster.members())


def saved(rig):
    with open(rig.rt.path("wolfrat_mods.json")) as handle:
        return json.load(handle)["mod_ranks"]


# The rig is a stock server (no long chat patch): the plain words are sent.
PLAIN_SAYINGS = [chat_markup.visible(row) for row in mod_grant.DEFAULT_SAYINGS]


def said_a_saying(lines):
    return len(lines) == 2 and lines[1] in PLAIN_SAYINGS


# ---- off until the owner ticks it for a rank ---------------------------------------------

def test_off_by_default_even_for_an_admin(rig):
    """One lock: the Ranks page's tick-box.  No rank has it after the update,
    Admin neither."""
    assert rig.tab.roster.ranks_allowing("!mod") == []
    rig.game("Dale", "!mod Griefer Moderator")
    assert rig.server.chat == ["!mod is not allowed for Admin."]
    assert "Griefer" not in ranks(rig) and rig.memory.flashes == []
    rig.game("Dale", "!unmod Ham")
    assert rig.server.chat == ["!unmod is not allowed for Admin."] and ranks(rig)["Ham"] == MODERATOR
    assert "not allowed for that rank" in rig.last_log()
    assert "No rank may type !mod or !unmod yet" in rig.tab.grant_panel.who_lbl.text()
    assert not hasattr(rig.tab.grant_panel, "enabled_cb")          # no second switch


def test_the_tick_on_the_ranks_page_is_the_only_switch(rig):
    switch_on(rig)
    assert rig.tab.roster.ranks_allowing("!mod") == [ADMIN]
    assert "can be typed by: Admin." in rig.tab.grant_panel.who_lbl.text()
    assert "mod" in {rank["name"]: rank["permissions"] for rank in json.load(
        open(rig.rt.path("wolfrat_mods.json")))["ranks"]}[ADMIN]
    rig.game("Ham", "!mod Griefer")                      # a Moderator: not in his rank
    assert rig.server.chat == ["!mod is not allowed for Moderator."]
    assert "Griefer" not in ranks(rig)
    rig.game("Griefer", "!mod Griefer Admin")            # not a moderator at all: ignored
    assert rig.server.chat == [] and "Griefer" not in ranks(rig)


# ---- !mod ---------------------------------------------------------------------------------

def test_mod_gives_the_rank_with_lightning_the_line_and_a_saying(rig):
    switch_on(rig)
    rig.game("Dale", "!mod Griefer Moderator")
    assert ranks(rig)["Griefer"] == MODERATOR and saved(rig)["Griefer"] == MODERATOR
    assert rig.memory.flashes == ["flash"]                # the crack of lightning
    assert rig.server.chat[0] == LINE and said_a_saying(rig.server.chat)
    assert "Dale gave Griefer the rank Moderator" in rig.tab.mod_log.item(
        rig.tab.mod_log.count() - 2).text()
    # He is a moderator at once: his own commands run now.
    rig.game("Griefer", "!next")
    assert rig.server.names() == ["cycle_mission"]
    # ...and the People page shows him.
    people = rig.tab.ranks_panel
    assert any("Griefer" in people.people_table.item(row, 0).text()
               for row in range(people.people_table.rowCount()))


def test_part_of_the_name_is_enough_and_no_rank_means_moderator(rig):
    switch_on(rig)
    for typed in ("!mod grief", "!MOD GRIEFER", "!mod iefer", "!mod greifer", "!mod Griefer mod"):
        rig.tab.roster.remove_member("Griefer")
        rig.game("Dale", typed)
        assert ranks(rig).get("Griefer") == MODERATOR, typed
        assert rig.server.chat[0] == LINE, typed


def test_a_custom_rank_of_two_words(rig):
    switch_on(rig)
    rig.tab.roster.add_rank("Super Moderator")
    rig.game("Dale", "!mod Griefer Super Moderator")
    assert ranks(rig)["Griefer"] == "Super Moderator"
    assert rig.server.chat[0] == "Griefer has been granted Super Moderator powers!"
    rig.game("Dale", "!mod Griefer Moderator")           # a moderator already: the rank changes
    assert ranks(rig)["Griefer"] == MODERATOR
    assert "was Super Moderator" in rig.tab.mod_log.item(rig.tab.mod_log.count() - 2).text()
    rig.game("Dale", "!mod Griefer Moderator")
    assert rig.server.chat == ["Griefer is already Moderator."]


def test_nobody_fits_or_two_do_and_nothing_is_done(rig):
    switch_on(rig)
    before = ranks(rig)
    rig.game("Dale", "!mod Nobody Moderator")
    assert rig.server.chat == ["Player not found: Nobody"]
    rig.server.players.append({"name": "Grieferson", "id": 9, "team": 2, "revision": 7, "ping": "40"})
    rig.game("Dale", "!mod grie")
    assert rig.server.chat == ["Which one: Griefer, Grieferson?"]
    rig.game("Dale", "!mod")
    assert rig.server.chat == ["Usage: !mod <player> [rank]"]
    assert ranks(rig) == before and rig.memory.flashes == []
    rig.game("Dale", "!mod Griefer")                     # the whole name settles it
    assert ranks(rig)["Griefer"] == MODERATOR


def test_a_name_whose_last_word_looks_like_a_rank(rig):
    switch_on(rig)
    rig.server.players.append({"name": "Big Mod", "id": 9, "team": 2, "revision": 7, "ping": "40"})
    rig.game("Dale", "!mod Big Mod")
    assert ranks(rig)["Big Mod"] == MODERATOR
    assert rig.server.chat[0] == "Big Mod has been granted Moderator powers!"


def test_nobody_hands_out_more_than_they_hold(rig):
    switch_on(rig)
    rig.tab.roster.set_permission(MODERATOR, "mod", True)          # the owner ticks it for Moderators
    rig.game("Ham", "!mod Griefer Admin")
    assert rig.server.chat == ["You can't give Admin: it has commands you don't."]
    assert "Griefer" not in ranks(rig) and rig.memory.flashes == []
    rig.game("Ham", "!mod Ham Admin")                    # nor to himself
    assert ranks(rig)["Ham"] == MODERATOR
    rig.game("Ham", "!mod Dale Moderator")               # an Admin is above him
    assert rig.server.chat == ["Dale is Admin: above your rank."] and ranks(rig)["Dale"] == ADMIN
    rig.game("Ham", "!unmod Dale")
    assert rig.server.chat == ["Dale is Admin: above your rank."] and ranks(rig)["Dale"] == ADMIN
    rig.game("Ham", "!mod Griefer")                      # his own rank: yes
    assert ranks(rig)["Griefer"] == MODERATOR and rig.server.chat[0] == LINE
    assert "tried to give Griefer Admin" in "\n".join(
        rig.tab.mod_log.item(row).text() for row in range(rig.tab.mod_log.count()))


def test_the_announcement_can_be_plain_or_quiet(rig):
    panel = switch_on(rig, lightning=False)
    rig.game("Dale", "!mod Griefer")
    assert rig.memory.flashes == [] and rig.server.chat[0] == LINE and said_a_saying(rig.server.chat)

    rig.tab.roster.remove_member("Griefer")
    panel.config.sayings = []                             # no saying after it
    panel.config.line = "All hail {player}, our new {rank}!"
    rig.game("Dale", "!mod Griefer")
    assert rig.server.chat == ["All hail Griefer, our new Moderator!"]

    rig.tab.roster.remove_member("Griefer")
    panel.lightning_cb.setChecked(True)
    panel.announce_cb.setChecked(False)                   # no announcement: one plain line
    rig.game("Dale", "!mod Griefer")
    assert rig.server.chat == ["Griefer is now Moderator."] and rig.memory.flashes == []


def test_the_lightning_comes_before_the_words(rig):
    panel = switch_on(rig)
    order = []
    panel._flash = lambda: order.append("lightning") or True
    panel._announce = lambda text: order.append(text)
    rig.game("Dale", "!mod Griefer")
    assert order[0] == "lightning" and order[1] == LINE and order[2] in PLAIN_SAYINGS


def test_with_the_long_chat_patch_everything_said_is_in_colour(rig, monkeypatch):
    """Dale, 2026-12-06: "these messages need colour ... never white"."""
    monkeypatch.setattr(admin_commands, "_extended_chat", True)       # the Chat tab's tick
    panel = switch_on(rig)

    def coloured(text):
        parts = [(colour, chunk) for colour, chunk in chat_markup.segments(text) if chunk.strip()]
        return parts and "<co>" not in text.lower() and all(
            colour is not None and colour.lower() != "ffffff" for colour, _chunk in parts)

    rig.game("Dale", "!mod Griefer")
    assert rig.server.chat[0] == ("<cFFFF00>Griefer <c00FFFF>has been granted "
                                  "<cFF8000>Moderator <c00FFFF>powers!")
    assert len(rig.server.chat) == 2 and rig.server.chat[1] in mod_grant.DEFAULT_SAYINGS
    assert all(coloured(line) and len(line) <= 118 for line in rig.server.chat)
    rig.game("Dale", "!unmod Griefer")
    assert rig.server.chat == ["<cFFFF00>Griefer <c00FFFF>is no longer <cFF8000>Moderator."]
    panel.announce_cb.setChecked(False)
    rig.game("Dale", "!mod Griefer")
    assert rig.server.chat == ["<cFFFF00>Griefer <c00FFFF>is now <cFF8000>Moderator."]
    assert all(coloured(line) for line in rig.server.chat)


def test_no_lightning_on_this_map_and_the_words_still_go_out(rigs):
    rig = rigs(local_server=False)                        # no game server on this PC
    switch_on(rig)
    rig.game("Dale", "!mod Griefer")
    assert ranks(rig)["Griefer"] == MODERATOR
    assert rig.server.chat[0] == LINE and said_a_saying(rig.server.chat)
    assert "no lightning" in rig.last_log()


# ---- !unmod -------------------------------------------------------------------------------

def test_unmod_takes_the_rank_away(rig):
    switch_on(rig)
    rig.game("Dale", "!unmod ham")
    assert "Ham" not in ranks(rig) and "Ham" not in saved(rig)
    assert rig.server.chat == ["Ham is no longer Moderator."] and rig.memory.flashes == []
    assert "Dale took Moderator away from Ham" in rig.last_log()
    rig.game("Ham", "!next")                              # his commands are gone at once
    assert rig.server.calls == []
    rig.game("Dale", "!unmod ham")
    assert rig.server.chat == ["ham is not a moderator."]
    rig.game("Dale", "!unmod")
    assert rig.server.chat == ["Usage: !unmod <player>"]


def test_unmod_finds_a_moderator_who_is_not_on_the_server(rig):
    switch_on(rig)
    rig.tab.roster.add_member("OscarMike247", MODERATOR)
    rig.game("Dale", "!unmod oscar")
    assert "OscarMike247" not in ranks(rig)
    assert rig.server.chat == ["OscarMike247 is no longer Moderator."]


def test_undoing_a_wrong_guess(rig):
    """Dale: if it picks the wrong player, !unmod puts it right."""
    switch_on(rig)
    rig.game("Dale", "!mod grief")
    assert ranks(rig)["Griefer"] == MODERATOR
    rig.game("Dale", "!unmod grief")
    assert "Griefer" not in ranks(rig) and ranks(rig) == {"Dale": ADMIN, "Ham": MODERATOR}


# ---- from the phone page ---------------------------------------------------------------------

def test_the_owner_on_the_phone_may_give_any_rank(rig):
    """The phone page is the owner's: it needs no rank and no tick."""
    assert rig.tab.roster.ranks_allowing("!mod") == []
    assert rig.phone("!mod Griefer Admin") == {"ok": True, "command": "!mod"}
    assert ranks(rig)["Griefer"] == ADMIN
    assert rig.server.chat[0] == "Griefer has been granted Admin powers!"
    assert "Web Admin gave Griefer the rank Admin" in "\n".join(
        rig.tab.mod_log.item(row).text() for row in range(rig.tab.mod_log.count()))
    assert rig.phone("!unmod Griefer") == {"ok": True, "command": "!unmod"}
    assert "Griefer" not in ranks(rig)
    answer = rig.phone("!mod Nobody")
    assert answer["ok"] is False and rig.server.chat == []
    assert answer["error"] == "Player not found: Nobody (they must be on the server)"
    assert rig.phone("!mod")["error"] == "Usage: !mod <player> [rank]"


# ---- the settings box ----------------------------------------------------------------------------

def test_the_settings_are_kept_in_their_own_file(rig, qtbot):
    panel = switch_on(rig, lightning=False)
    panel.line_edit.setText("  {player}   is  {rank} now ")
    panel.line_edit.editingFinished.emit()
    with open(rig.rt.path("wolfrat_mod_grant.json"), encoding="utf-8") as handle:
        kept = json.load(handle)
    assert "enabled" not in kept and kept["lightning"] is False and kept["announce"] is True
    assert kept["line"] == "{player} is {rank} now" and kept["sayings"] == list(mod_grant.DEFAULT_SAYINGS)
    assert "Announced without lightning, then one of 10 sayings." in panel.status_lbl.text()
    assert "Ranks page" in panel.who_lbl.text()
    panel.line_edit.setText("A new moderator!")
    assert "No {player}" in panel.line_lbl.text()


def test_try_it_now_gives_nobody_a_rank(rig):
    panel = rig.tab.grant_panel                           # works while no rank may type !mod
    panel._rng = random.Random(1)
    before = ranks(rig)
    rig.forget()
    panel.try_btn.click()
    assert rig.server.chat[0] == "Badger has been granted Moderator powers!"
    assert said_a_saying(rig.server.chat) and rig.memory.flashes == ["flash"]
    assert ranks(rig) == before


def test_the_command_reference_and_the_ranks_page_list_it(rig):
    listed = {command: text for _section, commands in rig.tab.COMMAND_REFERENCE
              for command, text, _lit in commands}
    assert "!mod <player> [rank]" in listed and "!unmod <player>" in listed
    table = rig.tab.cmd_table

    def who():
        rows = [table.item(row, 1).text() for row in range(table.rowCount())
                if table.item(row, 0) and table.item(row, 0).text().startswith("!mod")]
        return rows[0].rpartition("Ranks: ")[2] if "Ranks: " in rows[0] else ""

    assert who() == ""                                      # no rank until one is ticked
    switch_on(rig)
    assert who() == "Admin"
    rig.tab.roster.set_permission(MODERATOR, "mod", True)
    rig.tab._roster_changed()
    assert who() == "Admin, Moderator"
    assert "can be typed by: Admin, Moderator." in rig.tab.grant_panel.who_lbl.text()
    # The Ranks page heading says what the tick is for.
    from wolfrat import mod_ranks
    assert ("Making moderators", "mod") in [(section, key) for section, perms in
                                             mod_ranks.PERMISSION_GROUPS for key, _l, _c in perms]


def test_the_map_database_box_is_gone_from_the_mods_tab(rig):
    """Dale, 2026-12-06: 'Refresh Maps from Server' is no longer needed (both
    map lists are read at every connect, the rotation every poll, and again
    after Rescan Maps)."""
    from PyQt6.QtWidgets import QGroupBox, QPushButton

    titles = [box.title() for box in rig.tab.findChildren(QGroupBox)]
    assert "Map Database" not in titles
    assert not any("Refresh Maps" in button.text() for button in rig.tab.findChildren(QPushButton))
    assert not hasattr(rig.tab, "_refresh_maps") and not hasattr(rig.tab, "maps_info")
    # !map still finds maps: the store is fed by the server's own lists.
    rig.game("Dale", "!map cross roads")
    assert rig.server.names() == ["switch_mission"]
