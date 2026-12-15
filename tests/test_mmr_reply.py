"""!mmr: a player's own rating, sent to that player only, in colour (Dale 2026-12-12:
"ok build it, send it privately")."""
import re
import time
import types

import pytest

from tests.test_mod_ranks_tab import Rig
from wolfrat import mmr_reply, mycmd
from wolfrat.mmr_rating import Ratings, fit

CODE = re.compile(r"<c[0-9a-f]{6}>")


def plain(line):
    return CODE.sub("", line)


def ratings():
    raw = {("ace", "mid"): 160, ("mid", "ace"): 80, ("mid", "low"): 150, ("low", "mid"): 90,
           ("fresh", "low"): 40, ("low", "fresh"): 28, ("alt", "low"): 5}
    strength, duels = fit({(("ace" if a == "alt" else a), b): n for (a, b), n in raw.items()})
    return Ratings(strength, duels, main={"ace": "ace", "alt": "ace"}, team={"ace": 31.6, "mid": -9.2})


# ---- the line ---------------------------------------------------------------------------------

def test_a_rated_player_gets_the_number_its_parts_and_the_place():
    r = ratings()
    lines = mmr_reply.reply(r, "Ace")

    assert len(lines) == 1 and len(lines[0]) <= mycmd.LINE_LIMIT
    assert plain(lines[0]) == "Your MMR: %d (combat %d, team play +32) - 1st of 3 rated players" % (
        r.value("ace"), r.combat("ace"))
    assert lines[0].startswith("<cffff00>Your MMR: <c00ff00>")          # never plain white
    assert plain(mmr_reply.reply(r, "mid")[0]).endswith("team play -9) - 2nd of 3 rated players")


def test_a_linked_name_gets_its_players_rating():
    r = ratings()
    assert mmr_reply.reply(r, "ALT") == mmr_reply.reply(r, "ace")


def test_a_team_play_part_of_zero_is_still_shown():
    # Dale 2026-12-13: with his team play at 0 the bracket vanished and the line looked broken.
    r = ratings()
    assert plain(mmr_reply.reply(r, "low")[0]) == "Your MMR: %d (combat %d, team play +0) - 3rd of 3 rated players" % (
        r.value("low"), r.combat("low"))


def test_with_team_play_switched_off_only_the_number_and_the_place_are_said():
    raw = {("ace", "mid"): 160, ("mid", "ace"): 80, ("mid", "low"): 150, ("low", "mid"): 90}
    strength, duels = fit(raw)
    r = Ratings(strength, duels)
    assert plain(mmr_reply.reply(r, "low")[0]) == "Your MMR: %d - 3rd of 3 rated players" % r.value("low")


def test_a_new_player_is_told_how_many_duels_are_left_to_fight():
    r = ratings()
    line = mmr_reply.reply(r, "Fresh")[0]

    assert plain(line) == "Your MMR: NEW - 68 of 100 duels fought. Your number shows at 100."
    assert "<cff8000>NEW" in line and str(r.raw("fresh")) not in line   # the unproven number is never shown
    assert plain(mmr_reply.reply(r, "Never Seen")[0]).startswith("Your MMR: NEW - 0 of 100 duels fought.")


def test_a_tight_line_drops_the_parts_first_then_the_place():
    r = ratings()
    full = mmr_reply.reply(r, "ace")[0]
    shorter = mmr_reply.reply(r, "ace", limit=len(full) - 1)[0]
    shortest = mmr_reply.reply(r, "ace", limit=45)[0]

    assert "combat" not in shorter and "1st of 3" in shorter and len(shorter) < len(full)
    assert plain(shortest) == "Your MMR: %d" % r.value("ace")


def test_places_and_ordinals():
    r = ratings()
    assert r.place("ace") == (1, 3) and r.place("alt") == (1, 3) and r.place("low") == (3, 3)
    assert r.place("fresh") is None and r.place("nobody") is None and r.min_duels == 100
    assert [mmr_reply.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101, 111)] == [
        "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "101st", "111th"]


# ---- the chat command ---------------------------------------------------------------------------

class MmrRig(Rig):
    def build(self):
        tab = super().build()
        self.private = []
        tab.private_line = lambda name, text: self.private.append((name, text)) or True
        self.ratings = ratings()
        tab.match_records_panel = types.SimpleNamespace(
            mmr_reply=lambda name: mmr_reply.reply(self.ratings, name) if self.ratings is not None else None)
        # A chat command counts only from a player on the server (review
        # 2026-12-15 pattern 11): the rated players are on it.
        tab.server.players.extend(
            {"name": name, "id": number, "team": 1, "revision": 7}
            for number, name in enumerate(("Mid", "Fresh", "Ace", "Low"), 10))
        return tab


def rig_for(tmp_path):
    return MmrRig(tmp_path, {"mods": ["Ace"], "mod_ranks": {}})


def test_the_answer_goes_to_the_one_player_only_and_nothing_public(tmp_path):
    rig = rig_for(tmp_path)
    rig.tab._check_mod_command("Mid: !mmr")

    assert rig.said == [] and rig.actions == []
    assert [name for name, _ in rig.private] == ["mid"]
    assert plain(rig.private[0][1]).startswith("Your MMR: %d (combat" % rig.ratings.value("mid"))


def test_anybody_may_ask_a_moderator_too_and_it_is_always_about_themselves(tmp_path):
    rig = rig_for(tmp_path)
    rig.tab._check_mod_command("Fresh: !MMR")
    rig.tab._check_mod_command("Ace: !mmr")
    rig.tab._check_mod_command("Low: !mmr ace")                         # a name after it changes nothing

    assert [name for name, _ in rig.private] == ["fresh", "ace", "low"]
    assert "NEW" in rig.private[0][1]
    assert plain(rig.private[2][1]).startswith("Your MMR: %d " % rig.ratings.value("low"))
    assert rig.said == []


def test_cooldown_per_player(tmp_path):
    rig = rig_for(tmp_path)
    rig.tab._check_mod_command("Mid: !mmr")
    rig.tab._check_mod_command("Mid: !mmr")
    assert len(rig.private) == 1
    rig.tab._check_mod_command("Low: !mmr")
    assert len(rig.private) == 2
    rig.tab._mmr_last["mid"] = time.time() - mmr_reply.COOLDOWN - 1
    rig.tab._check_mod_command("Mid: !mmr")
    assert len(rig.private) == 3


def test_no_ratings_or_no_private_chat_means_nothing_is_said(tmp_path):
    rig = rig_for(tmp_path)
    rig.ratings = None                                                   # WolfRAT is not on the server's PC
    rig.tab._check_mod_command("Mid: !mmr")
    rig.ratings = ratings()
    rig.tab.private_line = lambda name, text: False                      # the helper is not ready
    rig.tab._check_mod_command("Low: !mmr")
    rig.tab.private_line = None
    rig.tab._check_mod_command("Ace: !mmr")
    rig.tab.match_records_panel = None
    rig.tab._check_mod_command("Fresh: !mmr")

    assert rig.private == [] and rig.said == [] and rig.actions == []


def test_the_phone_is_told_it_is_for_players(tmp_path):
    rig = rig_for(tmp_path)
    answer = rig.tab.run_web_command("!mmr")

    assert answer == {"ok": False, "command": "!mmr", "error": "!mmr is for players in the game"}
    rig.tab._check_mod_command("!mmr", typed_on_phone=True)
    assert rig.private == [] and rig.said == []


def test_mmr_is_in_the_command_table_and_in_mycmd_when_there_are_ratings(tmp_path):
    rig = rig_for(tmp_path)
    table = rig.tab.cmd_table
    rows = [table.item(r, 0).text() for r in range(table.rowCount()) if table.item(r, 0)]
    assert "!mmr" in rows

    assert mycmd.player_commands(vote=False, skip=False, switch=None, mmr=True) == [
        "!stats", "!rank", "!mmr", "!ping", "!list", "!mycomp", "!mycmd"]
    assert "!mmr" not in mycmd.player_commands()
    line = mycmd.reply_lines(None, mycmd.player_commands(vote=False, skip=False, switch=None, mmr=True))[0]
    assert "<c40c0ff>!stats !rank !mmr !ping" in line


def test_the_match_records_box_gives_the_answer(tmp_path):
    pytest.importorskip("PyQt6")
    from wolfrat.mmr_panel import MatchRecordsPanel
    collector = types.SimpleNamespace(enabled=True, status="Collecting.", ratings=None,
                                      configure=lambda **kw: None, rating_text=lambda name: None)
    panel = MatchRecordsPanel(str(tmp_path), collector=collector)
    assert panel.mmr_reply("ace") is None and panel.has_ratings() is False

    collector.ratings = ratings()
    assert panel.has_ratings() is True
    assert panel.mmr_reply("Ace") == mmr_reply.reply(collector.ratings, "ace")
