"""review-1215 tabs-players: the Mods tab (11-mods 3.4, 3.5, 3.9, 3.11, 3.12, 3.13).

The rig's server has Ham, Dale and Griefer on it (tests/command_rig.py)."""

import os

from tests.command_rig import rigs  # noqa: F401  (fixture)
from wolfrat import table_selection
from wolfrat.mod_activity import KEEP_ON_SCREEN, ModActivityLog


def _mods(rig, **ranks):
    """Dale = Admin (every command), Ham = Moderator with the player commands."""
    roster = rig.tab.roster
    names = [r.name for r in roster.ranks()]
    admin, moderator = names[0], names[-1]
    roster.add_member("Dale", admin)
    roster.add_member("Ham", moderator)
    for key in ("warn", "kick", "ban", "swap", "kill"):
        try:
            roster.set_permission(moderator, key, True)
        except Exception:
            pass
    return admin, moderator


def _allow_all(rig, monkeypatch):
    monkeypatch.setattr(rig.tab.roster, "allows", lambda *_a: True)


def test_lower_rank_cannot_kick_or_ban_a_higher_rank(rigs, monkeypatch):
    rig = rigs()
    _mods(rig)
    _allow_all(rig, monkeypatch)
    rank_of = rig.tab.roster.rank_of
    # Ham's rank holds fewer commands than Dale's: Dale is above him.
    monkeypatch.setattr("wolfrat.mod_grant._powers",
                        lambda roster, name: None if name is None else
                        (frozenset({"!kick"}) if name.lower() == "ham" else frozenset({"!kick", "!ban", "!x"})))
    monkeypatch.setattr(rig.tab.roster, "rank_of", lambda name: rank_of(name))
    for command in ("!kick Dale", "!ban Dale", "!kill Dale", "!swap Dale", "!warn Dale"):
        rig.game("Ham", command)
        assert not [c for c in rig.server.calls if c[0] in ("punt_player", "kill_player", "swap_and_kill",
                                                             "warn_player")], command
    assert "above your rank" in rig.last_log()


def test_one_letter_is_not_enough_and_two_fits_ask_which_one(rigs, monkeypatch):
    rig = rigs()
    _mods(rig)
    _allow_all(rig, monkeypatch)
    rig.game("Dale", "!ban e")
    assert rig.server.calls == []
    assert rig.server.chat and "Which one" in rig.server.chat[-1]  # Dale, Griefer
    rig.game("Dale", "!kick a")                         # Ham and Dale both have an 'a'
    assert rig.server.calls == []


def test_a_name_of_several_words_and_a_reason(rigs, monkeypatch):
    rig = rigs()
    _mods(rig)
    _allow_all(rig, monkeypatch)
    rig.server.players.append({"name": "Big Mod", "id": 9, "team": 1, "revision": 7, "ping": "40"})
    rig.game("Dale", "!kick Big Mod spamming")
    punts = [c for c in rig.server.calls if c[0] == "punt_player"]
    assert punts and punts[0][1].name == "Big Mod" and punts[0][2] == "spamming"
    rig.game("Dale", "!kick grief")                     # a part of 3+ letters, one fit
    punts = [c for c in rig.server.calls if c[0] == "punt_player"]
    assert punts and punts[0][1].name == "Griefer"


def test_unknown_command_never_repeats_the_text(rigs):
    rig = rigs()
    rig.game("Griefer", "!visit-cheats.example.com")
    assert all("cheats" not in line for line in rig.server.chat)


def test_gametime_superscript_digit_is_usage(rigs, monkeypatch):
    rig = rigs()
    _mods(rig)
    _allow_all(rig, monkeypatch)
    rig.game("Dale", "!gametime ²")
    assert rig.server.calls == []


def test_reference_lists_sky_and_votes_4_5(rigs):
    rig = rigs()
    commands = " ".join(c for _section, rows in rig.tab.COMMAND_REFERENCE for c, _d, _h in rows)
    assert "!sky" in commands and "!4" in commands and "!5" in commands


def test_mod_activity_goes_to_a_dated_file_and_is_trimmed(qtbot, tmp_path):
    log = ModActivityLog(folder=lambda: str(tmp_path))
    qtbot.addWidget(log)
    for n in range(KEEP_ON_SCREEN + 20):
        log.addItem(f"[12:00:00] Dale kicked P{n}")
    assert log.count() == KEEP_ON_SCREEN
    assert log.item(0).text() == "[12:00:00] Dale kicked P20"
    with open(log.path_for(), encoding="utf-8") as f:
        lines = f.read().splitlines()
    assert len(lines) == KEEP_ON_SCREEN + 20 and lines[0].endswith("Dale kicked P0")
    assert os.path.basename(log.path_for()).startswith("wolfrat_mod_activity_")


def test_clear_log_asks_first(rigs):
    rig = rigs()
    rig.tab.mod_log.addItem("[12:00:00] something")
    table_selection.ANSWER = False
    rig.tab._clear_mod_log()
    assert rig.tab.mod_log.count() == 1
    table_selection.ANSWER = True
    rig.tab._clear_mod_log()
    assert rig.tab.mod_log.count() == 0
