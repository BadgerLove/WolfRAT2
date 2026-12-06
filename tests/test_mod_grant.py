"""!mod / !unmod: the rules (wolfrat/mod_grant.py).  Plain Python, no Qt."""

import random

import pytest

from wolfrat import admin_commands, chat_markup
from wolfrat import mod_grant as g
from wolfrat.mod_ranks import ADMIN, MODERATOR, ModRoster

ON = ["FMJ-BadgerLove", "Astro Elk", "A-99", "andr3w-99", "OscarMike247", "Ham", "Hamster"]


# ---- who was meant ------------------------------------------------------------------

@pytest.mark.parametrize("typed, name", [
    ("FMJ-BadgerLove", "FMJ-BadgerLove"),       # the whole name
    ("fmj-badgerlove", "FMJ-BadgerLove"),       # any case
    ("fmjbadgerlove", "FMJ-BadgerLove"),        # without the dash
    ("FMJ", "FMJ-BadgerLove"),                  # the start
    ("Badger", "FMJ-BadgerLove"),               # the start of a piece (Dale's own example)
    ("badgerl", "FMJ-BadgerLove"),
    ("love", "FMJ-BadgerLove"),                 # a piece of it
    ("astro", "Astro Elk"),
    ("astro elk", "Astro Elk"),
    ("elk", "Astro Elk"),
    ("oscar", "OscarMike247"),
    ("mike", "OscarMike247"),
    ("247", "OscarMike247"),
    ("Ham", "Ham"),                             # the whole name wins over "Hamster"
    ("hams", "Hamster"),
    ("bager", "FMJ-BadgerLove"),                # near misses
    ("badgre", "FMJ-BadgerLove"),
    ("oscarmyke", "OscarMike247"),
    ("andrew", "andr3w-99"),
])
def test_the_name_is_found_from_what_was_typed(typed, name):
    assert g.match_name(typed, ON) == g.NameMatch(name)


def test_two_players_who_fit_are_both_named_and_none_is_picked():
    match = g.match_name("99", ON)
    assert match.name is None and set(match.choices) == {"A-99", "andr3w-99"}
    match = g.match_name("ha", ON)
    assert match.name is None and set(match.choices) == {"Ham", "Hamster"}
    twins = g.match_name("badgr", ["Badger1", "Badger2", "Ham"])       # near misses, equally near
    assert twins.name is None and set(twins.choices) == {"Badger1", "Badger2"}


def test_nobody_fits():
    for typed in ("zzz", "x", "", "   ", "qwertyuiop"):
        assert g.match_name(typed, ON) == g.NameMatch(None), typed
    assert g.match_name("badger", []) == g.NameMatch(None)
    assert g.match_name("bz", ["Baz"]).name is None        # two letters are no near miss


def test_the_same_name_listed_twice_is_one_player():
    assert g.match_name("ham", ["Ham", "ham ", " HAM"]) == g.NameMatch("Ham")


# ---- what was typed --------------------------------------------------------------------

RANKS = [ADMIN, MODERATOR, "Super Moderator", "Trial"]


@pytest.mark.parametrize("words, player, rank", [
    (["Badger", "Moderator"], "Badger", MODERATOR),          # Dale's example
    (["Badger"], "Badger", None),                            # no rank typed
    (["Badger", "moderator"], "Badger", MODERATOR),
    (["Badger", "mod"], "Badger", MODERATOR),                # the start of one rank's name
    (["Badger", "Super", "Moderator"], "Badger", "Super Moderator"),
    (["Badger", "super"], "Badger", "Super Moderator"),
    (["Badger", "trial"], "Badger", "Trial"),
    (["Badger", "Admin"], "Badger", ADMIN),
    (["Badger", "ADMIN"], "Badger", ADMIN),
    (["Astro", "Elk", "Trial"], "Astro Elk", "Trial"),
    (["Astro", "Elk"], "Astro Elk", None),                   # a name of two words
    (["Badger", "boss"], "Badger boss", None),               # not a rank: part of the name
    (["Badger", "mo"], "Badger mo", None),                   # two letters name no rank
    (["Moderator"], "Moderator", None),                      # one word is always the name
])
def test_the_last_word_is_the_rank_when_it_names_one(words, player, rank):
    assert g.read_request(words, RANKS) == g.Request(player, rank)


def test_three_letters_that_start_one_rank_name_are_enough_two_are_not():
    assert g.read_request(["Badger", "adm"], RANKS) == g.Request("Badger", ADMIN)
    assert g.read_request(["Badger", "tri"], RANKS) == g.Request("Badger", "Trial")
    assert g.read_request(["Badger", "ad"], RANKS) == g.Request("Badger ad", None)
    assert g.read_rank("admin", RANKS) == ADMIN and g.read_rank("owner", RANKS) is None
    # The owner's own rank names work the same way.
    own = ["Server Owner", "Senior Mod", "Helper"]
    assert g.read_request(["Badger", "Server", "Owner"], own) == g.Request("Badger", "Server Owner")
    assert g.read_request(["Badger", "help"], own) == g.Request("Badger", "Helper")
    assert g.read_request(["Badger", "se"], own) == g.Request("Badger se", None)
    assert g.read_request(["Badger", "ser"], own) == g.Request("Badger", "Server Owner")


def test_letters_that_start_two_ranks_name_neither():
    ranks = [ADMIN, MODERATOR, "Mod Lite"]
    assert g.read_request(["Badger", "mod"], ranks) == g.Request("Badger mod", None)
    assert g.read_request(["Badger", "Mod", "Lite"], ranks) == g.Request("Badger", "Mod Lite")


def test_no_words_is_no_request():
    assert g.read_request([], RANKS) is None and g.read_request(["", ""], RANKS) is None


# ---- who may do what -------------------------------------------------------------------

def roster():
    made = ModRoster()
    made.set_permission(ADMIN, "mod", True)             # the owner ticked it for both
    made.set_permission(MODERATOR, "mod", True)
    made.add_rank("Trial", copy_from=MODERATOR)
    for key in ("kick", "kill", "swap", "mixteams", "balanceteams", "mod"):
        made.set_permission("Trial", key, False)
    made.add_rank("Recruiter", copy_from="Trial")
    made.set_permission("Recruiter", "mod", True)
    made.add_member("Dale", ADMIN)
    made.add_member("Ham", MODERATOR)
    made.add_member("Newbie", "Trial")
    made.add_member("Rec", "Recruiter")
    return made


def test_nobody_hands_out_more_than_they_hold():
    made = roster()
    assert g.give_problem(made, "dale", "Griefer", ADMIN) is None            # an Admin: anything
    assert g.give_problem(made, "ham", "Griefer", MODERATOR) is None         # their own rank
    assert g.give_problem(made, "ham", "Griefer", "Trial") is None           # a lesser one
    assert g.give_problem(made, "ham", "Griefer", ADMIN) == \
        "You can't give Admin: it has commands you don't."
    assert g.give_problem(made, "ham", "Ham", ADMIN) is not None             # nor to themselves
    assert g.give_problem(made, "rec", "Griefer", MODERATOR) == \
        "You can't give Moderator: it has commands you don't."
    assert g.give_problem(made, "rec", "Griefer", "Trial") is None
    assert g.give_problem(made, None, "Griefer", ADMIN) is None              # the owner (phone)
    assert g.give_problem(made, "ham", "Griefer", "Wizard") == "No rank called Wizard."
    assert g.give_problem(made, "nobody", "Griefer", "Trial") is not None    # holds no rank at all


def test_a_moderator_above_you_cannot_be_changed_or_removed():
    made = roster()
    assert g.take_problem(made, "ham", "Dale") == "Dale is Admin: above your rank."
    assert g.give_problem(made, "ham", "Dale", "Trial") == "Dale is Admin: above your rank."
    assert g.take_problem(made, "rec", "Ham") == "Ham is Moderator: above your rank."
    assert g.take_problem(made, "ham", "Newbie") is None
    assert g.take_problem(made, "ham", "Ham") is None                        # your own rank: yes
    assert g.take_problem(made, "dale", "Ham") is None
    assert g.take_problem(made, None, "Dale") is None                        # the owner
    assert g.take_problem(made, "ham", "Stranger") is None                   # holds no rank


# ---- what is said -----------------------------------------------------------------------

def test_the_line_names_the_player_and_the_rank_and_fits_one_chat_line():
    assert g.render_line(g.DEFAULT_LINE, "Badger", MODERATOR, limit=59) == \
        "Badger has been granted Moderator powers!"
    long_name = "TheVeryLongestPlayerName"
    text = g.render_line(g.DEFAULT_LINE, long_name, "Super Moderator", limit=59)
    assert text == "TheVeryLongestPlayerName is now Super Moderator." and len(text) <= 59
    assert g.render_line("", "Badger", MODERATOR, limit=59).startswith("Badger has been granted")
    assert len(g.render_line("x " * 40 + "{player}", "Badger", MODERATOR, limit=118)) <= 118


def test_every_standard_saying_fits_a_stock_chat_line():
    assert len(g.DEFAULT_SAYINGS) >= 5
    for saying in g.DEFAULT_SAYINGS:
        assert g.saying_problem(saying, limit=59) is None, saying
    assert g.line_problem(g.DEFAULT_LINE, limit=59) is None


# ---- colour (Dale, 2026-12-06: "these messages need colour ... never white") --------------

def never_white(text):
    """Every word has a colour of its own, none of it white, and nothing goes
    back to the normal (white) chat colour."""
    parts = [(colour, chunk) for colour, chunk in chat_markup.segments(text) if chunk.strip()]
    return (bool(parts) and "<co>" not in text.lower()
            and all(colour is not None and colour.lower() != "ffffff" for colour, _chunk in parts))


def test_the_standard_line_and_sayings_are_in_colour_never_white():
    assert never_white(g.DEFAULT_LINE) and never_white(g.SHORT_LINE) and never_white(g.GONE_LINE)
    assert len(g.DEFAULT_SAYINGS) == 10
    for saying in g.DEFAULT_SAYINGS:
        assert never_white(saying), saying
        assert chat_markup.tag_problem(saying) is None, saying
    assert chat_markup.visible(g.DEFAULT_LINE) == g.PLAIN_LINE
    assert [chat_markup.visible(row) for row in g.DEFAULT_SAYINGS[:7]] == [
        "UNLIMITED POWER!", *g.PLAIN_SAYINGS[1:]]


def test_with_the_long_chat_patch_they_go_out_in_colour_within_118():
    line = g.render_line(g.DEFAULT_LINE, "FMJ-BadgerLove", MODERATOR, limit=118, colour=True)
    assert line == ("<cFFFF00>FMJ-BadgerLove <c00FFFF>has been granted "
                    "<cFF8000>Moderator <c00FFFF>powers!")
    assert never_white(line) and len(line) <= 118
    worst = g.render_line(g.DEFAULT_LINE, "x" * 24, "Super Moderator", limit=118, colour=True)
    assert never_white(worst) and len(worst) <= 118 and "has been granted" in worst
    assert g.line_problem(g.DEFAULT_LINE, longest_name=24, longest_rank=15, limit=118,
                          colour=True) is None
    for saying in g.DEFAULT_SAYINGS:
        assert g.saying_problem(saying, limit=118, colour=True) is None, saying
    rng = random.Random(5)
    for _ in range(30):
        picked = g.pick_saying(g.DEFAULT_SAYINGS, rng, limit=118, colour=True)
        assert picked in g.DEFAULT_SAYINGS and never_white(picked)
    # The short lines too: a name too long for the full line, the plain result, !unmod.
    short = g.render_line("<cFFFF00>{player} " + "x" * 110, "Badger", MODERATOR, limit=118, colour=True)
    assert short == "<cFFFF00>Badger <c00FFFF>is now <cFF8000>Moderator." and never_white(short)
    assert g.now_line("Badger", MODERATOR, limit=118, colour=True) == short
    gone = g.gone_line("Badger", MODERATOR, limit=118, colour=True)
    assert gone == "<cFFFF00>Badger <c00FFFF>is no longer <cFF8000>Moderator." and never_white(gone)


def test_a_stock_server_gets_the_plain_words_and_they_fit_59():
    """Colour codes only show with the long chat patch, and they would count
    towards the 59 characters: there the words are sent without them."""
    line = g.render_line(g.DEFAULT_LINE, "FMJ-BadgerLove", MODERATOR, limit=59, colour=False)
    assert line == "FMJ-BadgerLove has been granted Moderator powers!" and len(line) <= 59
    assert g.line_problem(g.DEFAULT_LINE, limit=59, colour=False) is None
    rng = random.Random(5)
    seen = {g.pick_saying(g.DEFAULT_SAYINGS, rng, limit=59, colour=False) for _ in range(200)}
    assert seen == {chat_markup.visible(row) for row in g.DEFAULT_SAYINGS}      # every one fits
    assert all("<" not in row and len(row) <= 59 for row in seen)
    assert g.now_line("Badger", MODERATOR, limit=59, colour=False) == "Badger is now Moderator."
    assert g.gone_line("Badger", MODERATOR, limit=59, colour=False) == "Badger is no longer Moderator."


def test_colour_follows_the_chat_tabs_long_chat_tick(monkeypatch):
    monkeypatch.setattr(admin_commands, "_extended_chat", False)
    assert "<c" not in g.render_line(g.DEFAULT_LINE, "Badger", MODERATOR)
    assert g.shown("<cFF8000>hi") == "hi"
    monkeypatch.setattr(admin_commands, "_extended_chat", True)
    assert g.render_line(g.DEFAULT_LINE, "Badger", MODERATOR).startswith("<cFFFF00>Badger ")
    assert g.shown("<cFF8000>hi") == "<cFF8000>hi"
    assert g.now_line("Badger", MODERATOR).startswith("<cFFFF00>")


def test_a_settings_file_with_the_first_plain_ones_gets_the_coloured_ones():
    old = {"enabled": True, "line": g.PLAIN_LINE, "sayings": list(g.PLAIN_SAYINGS)}
    loaded = g.GrantConfig.from_dict(old)
    assert loaded.line == g.DEFAULT_LINE and loaded.sayings == list(g.DEFAULT_SAYINGS)
    # Anything the owner wrote himself is kept as it is.
    own = {"line": "{player} is {rank} now", "sayings": ["Unlimited power!", "My own line"]}
    kept = g.GrantConfig.from_dict(own)
    assert kept.line == own["line"] and kept.sayings == own["sayings"]


def test_problems_with_a_line_are_said_in_plain_words():
    assert "No {player}" in g.line_problem("A new moderator!", limit=59)
    assert "Too long" in g.line_problem("{player} " + "x" * 60, limit=59)
    assert "Empty" in g.line_problem("   ", limit=59)
    assert "Too long" in g.saying_problem("x" * 60, limit=59)
    assert g.saying_problem("", limit=59) is None


def test_a_saying_is_picked_at_random_never_the_same_twice_running():
    rng = random.Random(3)
    sayings = ["one", "two", "three"]
    last, seen = None, set()
    for _ in range(40):
        picked = g.pick_saying(sayings, rng, last, limit=59)
        assert picked in sayings and picked != last
        last = picked
        seen.add(picked)
    assert seen == set(sayings)
    assert g.pick_saying(["only"], rng, "only", limit=59) == "only"
    assert g.pick_saying([], rng, limit=59) is None
    assert g.pick_saying(["x" * 80, "fits"], rng, limit=59) == "fits"       # too long: never said


def test_several_players_are_named_in_one_chat_line():
    assert g.choices_line(["Ham", "Hamster"], limit=59) == "Which one: Ham, Hamster?"
    many = [f"Player{number}Name" for number in range(9)]
    assert len(g.choices_line(many, limit=59)) <= 59 and g.choices_line(many, limit=59).endswith("...?")


# ---- the settings --------------------------------------------------------------------------

def test_the_settings_survive_a_save_and_there_is_no_switch_in_them():
    """Who may type !mod is the Ranks page's tick-box alone (mod_ranks.py)."""
    fresh = g.GrantConfig()
    assert fresh.announce is True and fresh.lightning is True
    assert fresh.line == g.DEFAULT_LINE and fresh.sayings == list(g.DEFAULT_SAYINGS)
    assert "enabled" not in fresh.to_dict()
    fresh.lightning = False
    fresh.line, fresh.sayings = "{player}: {rank}", ["Unlimited power!"]
    assert g.GrantConfig.from_dict(fresh.to_dict()) == fresh
    assert g.GrantConfig.from_dict({"sayings": []}).sayings == []            # none is a choice
    # The first test build's file had an "enabled" key: read past it.
    assert g.GrantConfig.from_dict({"enabled": True, "lightning": False}).lightning is False
    for damaged in (None, [], "x", {"line": "   ", "sayings": "no"}, {"enabled": None}):
        loaded = g.GrantConfig.from_dict(damaged)
        assert loaded.announce is True and loaded.line == g.DEFAULT_LINE
        assert loaded.sayings == list(g.DEFAULT_SAYINGS)
