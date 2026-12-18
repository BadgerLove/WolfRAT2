"""Moderator ranks: permissions, migration from a flat mods list, rank edits."""
import json

import pytest

from wolfrat import weather
from wolfrat.mod_ranks import (
    ADMIN, ALL_PERMISSIONS, DEFAULT_ADMIN, DEFAULT_MODERATOR, LEGACY_ADMIN, MODERATOR,
    RANKS_VERSION, ModRoster, RankError, permission_for,
)

GUARDED = {
    '!warn', '!kick', '!ban', '!swap', '!kill', '!next', '!map', '!setnext', '!add',
    '!remove', '!startvote', '!startgame', '!mixteams', '!balanceteams', '!time',
    '!gametime', *weather.CHAT_COMMANDS,
}


def test_every_mod_command_has_a_permission_and_nothing_else_does():
    assert all(permission_for(cmd) for cmd in GUARDED)
    for everyone in ('!kd', '!ping', '!list', '!vote', '!skip', '!yes', '!1', '!switch'):
        assert permission_for(everyone) is None


def test_old_flat_mods_list_becomes_moderators():
    roster = ModRoster.from_config({"mods": ["BadgerLove", "Hamshop"], "vote_enabled": True})
    assert roster.members() == [("BadgerLove", MODERATOR), ("Hamshop", MODERATOR)]
    assert roster.names() == {"badgerlove": "BadgerLove", "hamshop": "Hamshop"}
    assert roster.allows("badgerlove", "!kick")
    assert not roster.allows("badgerlove", "!ban")
    assert not roster.allows("badgerlove", "!map")
    assert not roster.allows("stranger", "!warn")


def test_on_a_server_from_before_admin_keeps_every_command_it_had():
    """Up to 2.10.38 Admin was built in, held everything and was not in the
    file.  Updating changes nothing for those Admins."""
    roster = ModRoster.from_config({"mods": ["Dale"], "mod_ranks": {"Dale": "Admin"},
                                    "ranks": [{"name": "Moderator", "permissions": ["kick"]}]})
    assert roster.rank_names() == [ADMIN, MODERATOR]
    assert all(roster.allows("DALE", cmd) for cmd in GUARDED)
    # commands added since are off for every rank until the owner ticks them
    assert LEGACY_ADMIN == frozenset(ALL_PERMISSIONS) - {"mod", "autobalance", "mmrbalance", "reload"}
    # ...and the new !mod / !unmod is not handed out by an update.
    assert not roster.allows("dale", "!mod") and not roster.allows("dale", "!unmod")
    # an old file edited by hand could never trim Admin, and still cannot
    sneaky = ModRoster.from_config({
        "mods": ["Dale"], "mod_ranks": {"Dale": "Admin"},
        "ranks": [{"name": "admin", "permissions": []}],
    })
    assert sneaky.allows("dale", "!ban")


def test_a_new_install_starts_with_admin_and_moderator_and_nobody_has_mod():
    roster = ModRoster()
    assert roster.rank_names() == [ADMIN, MODERATOR]
    admin, moderator = roster.ranks()
    assert admin.permissions == DEFAULT_ADMIN == LEGACY_ADMIN
    assert moderator.permissions == DEFAULT_MODERATOR
    assert roster.ranks_allowing("!mod") == [] and roster.ranks_allowing("!unmod") == []


def test_admin_is_the_owners_own_rank_it_can_be_trimmed_renamed_and_deleted():
    """Dale, 2026-12-06: "Ranks should be set up by the WolfRAT server owner.
    New owners can have the admin rank in there by default but it's custom and
    can be changed or renamed.\""""
    roster = ModRoster.from_config({"mods": ["Dale", "Ham"], "mod_ranks": {"Dale": "Admin"}})
    roster.set_permission(ADMIN, "ban", False)                  # an Admin without every power
    roster.set_permission(ADMIN, "mod", True)
    assert not roster.allows("dale", "!ban") and roster.allows("dale", "!mod")
    owner = roster.add_rank("Server Owner", copy_from=ADMIN)
    for key in ALL_PERMISSIONS:
        roster.set_permission("Server Owner", key, True)       # the main rank, with everything
    assert owner.permissions == frozenset(ALL_PERMISSIONS)
    roster.rename_rank(ADMIN, "Senior Mod")
    assert roster.rank_of("dale").name == "Senior Mod"

    saved = json.loads(json.dumps(roster.to_config()))
    assert saved["ranks_version"] == RANKS_VERSION
    assert [rank["name"] for rank in saved["ranks"]] == ["Senior Mod", MODERATOR, "Server Owner"]
    again = ModRoster.from_config(saved)
    assert again.rank_names() == ["Senior Mod", MODERATOR, "Server Owner"]     # no Admin put back
    assert not again.allows("dale", "!ban") and again.allows("dale", "!mod")
    assert again.rank_of("dale").name == "Senior Mod"

    again.set_member_rank("Dale", MODERATOR)
    again.delete_rank("Senior Mod")
    again.delete_rank("Server Owner")
    assert ModRoster.from_config(again.to_config()).rank_names() == [MODERATOR]


def test_no_rank_has_to_hold_everything():
    roster = ModRoster()
    for key in ALL_PERMISSIONS:
        roster.set_permission(ADMIN, key, False)
    again = ModRoster.from_config(roster.to_config())
    assert again.ranks()[0].permissions == frozenset()
    assert not any(again.ranks_allowing(cmd) == [ADMIN] for cmd in GUARDED)


def test_a_command_from_a_later_release_is_off_for_every_saved_rank():
    roster = ModRoster()
    saved = roster.to_config()
    saved["ranks"][0]["permissions"].append("something_new")    # not known here: dropped
    again = ModRoster.from_config(saved)
    assert again.ranks()[0].permissions == DEFAULT_ADMIN
    assert "mod" not in again.ranks()[0].permissions            # saved without it: stays off


def test_the_last_rank_stays_and_a_damaged_list_gives_the_two_to_start_with():
    roster = ModRoster()
    roster.delete_rank(ADMIN)
    with pytest.raises(RankError, match="at least one rank"):
        roster.delete_rank(MODERATOR)
    for ranks in ([], None, ["junk"], [{"name": "  "}]):
        again = ModRoster.from_config({"ranks_version": RANKS_VERSION, "ranks": ranks})
        assert again.rank_names() == [ADMIN, MODERATOR]


def test_the_default_rank_is_moderator_or_the_least_of_them():
    roster = ModRoster()
    assert roster.default_rank().name == MODERATOR
    roster.rename_rank(MODERATOR, "Mod")
    assert roster.default_rank().name == "Mod"                  # fewer commands than Admin
    trial = roster.add_rank("Trial", copy_from="nothing")
    assert trial.permissions == frozenset() and roster.default_rank().name == "Trial"
    assert roster.add_rank("Copy").permissions == frozenset()   # a new rank copies the default
    roster.add_member("Ham")
    roster.add_member("Dale", "No Such Rank")
    assert roster.rank_of("ham").name == "Copy" == roster.rank_of("dale").name    # the later of two
    # A member whose rank is gone from the file lands on the default too.
    saved = roster.to_config()
    saved["mod_ranks"]["Ham"] = "Deleted Rank"
    assert ModRoster.from_config(saved).rank_of("ham").name == "Copy"


def test_custom_rank_with_some_admin_commands_round_trips():
    roster = ModRoster.from_config({"mods": ["Dale", "Ham"]})
    rank = roster.add_rank("Super Moderator")
    assert rank.permissions == DEFAULT_MODERATOR  # starts as a copy of Moderator
    roster.set_permission("Super Moderator", "ban", True)
    roster.set_permission("super moderator", "map", True)
    roster.set_member_rank("Ham", "Super Moderator")

    saved = json.loads(json.dumps(roster.to_config()))
    assert saved["mods"] == ["Dale", "Ham"]  # older WolfRAT still reads this
    again = ModRoster.from_config(saved)
    assert again.rank_of("ham").name == "Super Moderator"
    assert again.allows("ham", "!ban") and again.allows("ham", "!map")
    assert not again.allows("ham", "!gametime")
    assert not again.allows("dale", "!ban")
    assert again.ranks_allowing("!ban") == [ADMIN, "Super Moderator"]


def test_moderator_is_editable():
    roster = ModRoster.from_config({"mods": ["Ham"]})
    roster.set_permission(MODERATOR, "kick", False)
    roster.set_permission(MODERATOR, "ban", True)
    again = ModRoster.from_config(roster.to_config())
    assert not again.allows("ham", "!kick") and again.allows("ham", "!ban")


def test_weather_permissions_are_split():
    roster = ModRoster.from_config({"mods": ["Ham"]})
    roster.add_rank("Weatherman", copy_from="nothing")
    roster.set_permission("Weatherman", "weather", True)
    roster.set_member_rank("Ham", "Weatherman")
    assert roster.allows("ham", "!storm") and roster.allows("ham", "!clear")
    assert not roster.allows("ham", "!quake")
    assert not roster.allows("ham", "!weather")
    assert not roster.allows("ham", "!warn")


def test_rank_name_rules():
    roster = ModRoster()
    roster.add_rank("Trial Mod")
    for bad in ("", "   ", "admin", "MODERATOR", "trial  mod", "x" * 25):
        with pytest.raises(RankError):
            roster.add_rank(bad)


def test_rename_carries_members_and_the_first_two_ranks_can_be_renamed_too():
    roster = ModRoster.from_config({"mods": ["Ham"]})
    roster.add_rank("Trial")
    roster.set_member_rank("Ham", "Trial")
    roster.rename_rank("trial", "Trial Mod")
    assert roster.rank_of("ham").name == "Trial Mod"
    roster.rename_rank("Trial Mod", "TRIAL MOD")  # case-only rename is fine
    assert roster.rank_of("ham").name == "TRIAL MOD"
    roster.rename_rank(ADMIN, "Boss")
    roster.rename_rank(MODERATOR, "Helper")
    assert roster.rank_names() == ["Boss", "Helper", "TRIAL MOD"]
    with pytest.raises(RankError, match="already a rank"):
        roster.rename_rank("Boss", "helper")
    with pytest.raises(RankError, match="No rank called"):
        roster.rename_rank(ADMIN, "Chief")


def test_delete_refuses_while_people_hold_the_rank():
    roster = ModRoster.from_config({"mods": ["Ham"]})
    roster.add_rank("Trial")
    roster.set_member_rank("Ham", "Trial")
    with pytest.raises(RankError, match="1 person is still"):
        roster.delete_rank("Trial")
    roster.set_member_rank("Ham", MODERATOR)
    roster.delete_rank("Trial")
    assert roster.rank_names() == [ADMIN, MODERATOR]


def test_unknown_rank_or_permission_in_file_is_harmless():
    roster = ModRoster.from_config({
        "mods": ["Ham", "Ghost"],
        "mod_ranks": {"Ham": "Deleted Rank", "Nobody": "Admin"},
        "ranks": [{"name": "Odd", "permissions": ["ban", "launch_nukes"]}, "junk"],
    })
    assert roster.rank_of("ham").name == MODERATOR
    assert roster.rank_of("nobody") is None  # not on the mods list = not a mod
    assert roster.ranks()[-1].permissions == frozenset({"ban"})
    assert set(ALL_PERMISSIONS) >= DEFAULT_MODERATOR
