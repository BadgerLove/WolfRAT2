"""Killing sprees, spree ended and lead lines in colour (Dale, 2026-11-29)."""

import json
import sys

import pytest

from wolfrat import announce_lines as al
from wolfrat import chat_markup

LONG = "A" * 31                         # the longest name a slot holds (32 bytes with the 0)


# ---- the lines ---------------------------------------------------------------------

DALE = {   # Dale's own steps on the live server (wolfrat_sprees.json, 2026-11-29)
    3: ">>>{player} is on a KILLING SPREE! (3 Kills)",
    5: ">>>{player} is on a RAMPAGE! (5 Kills)",
    7: ">>>{player} is UNSTOPPABLE!  (7 Kills)",
    10: ">>>{player} is RELENTLESS (10 Kills)",
    15: ">>>{player} is LEGENDARY!  (15 Kills)",
    20: ">>>{player} is GODLIKE! (20 Kills)",
    25: ">>>{player} has a NUKE!! (25 Kills)",
}


def test_spree_lines_keep_their_words_without_the_arrows():
    for step, (kills, template) in enumerate(sorted(al.SPREE_DEFAULTS.items())):
        words = template.replace(">>> ", "").replace(" <<<", "")
        assert chat_markup.visible(al.auto_spree(template, step)) == words
    assert chat_markup.visible(al.auto_spree(DALE[25], 6)) == "{player} has a NUKE!! (25 Kills)"


def test_the_spree_word_climbs_through_the_colours():
    lines = [al.auto_spree(t, i) for i, (_k, t) in enumerate(sorted(DALE.items()))]
    assert lines[0] == "<cc0c0c0>{player} is on a <c00ff00>KILLING SPREE!<cc0c0c0> (3 Kills)"
    assert "<cffff00>RAMPAGE!" in lines[1] and "<cff8000>UNSTOPPABLE!" in lines[2]
    assert "<cff3030>RELENTLESS" in lines[3] and "<c00ffff>NUKE!!" in lines[6]
    assert "Kills" in chat_markup.visible(lines[0]) and "<c00ff00>K" not in lines[0].split("(")[1]


def test_a_line_with_its_own_codes_goes_out_as_written():
    mine = "<cff0000>{player} <c00ff00>wins"
    assert al.auto_spree(mine, 3) == mine and al.auto_lead(mine) == mine


def test_no_stray_angle_brackets_after_colouring():
    lines = ([al.auto_spree(t, i) for i, t in enumerate(DALE.values())]
             + [al.auto_lead(t) for t in [al.SPREE_END_WITH_KILLER, al.SPREE_END_WITHOUT,
                                          al.ZONE_LINE_PLAYER, al.ZONE_LINE_TEAM] + al.LEAD_LINES])
    for line in lines:
        assert chat_markup.tag_problem(line) is None, line


def test_lead_lines_colour_scores_zones_and_callouts():
    assert al.tidy(al.auto_lead("Lead change! {team} hold {owned} of {total}")) == \
        "<cff8000>Lead change!<cc0c0c0> {team} hold <cffff00>{owned} of {total}"
    assert al.tidy(al.auto_lead("{player} takes {zone} for the {team} - first zone!")) == \
        "<cc0c0c0>{player} takes <cffff00>{zone}<cc0c0c0> for the {team} - <cff8000>first zone!"
    assert al.tidy(al.auto_lead("{player}'s {kills}-kill spree is over")) == \
        "<cc0c0c0>{player}'s <cff3030>{kills}-kill spree<cc0c0c0> is over"


def test_names_take_the_team_colour_and_the_words_go_back():
    line = al.fill(al.auto_spree(al.SPREE_DEFAULTS[5], 1), {"player": "Badger"}, {"player": al.team_colour(1)})
    assert al.tidy(line) == "<c40c0ff>Badger<cc0c0c0> is on a <cffff00>RAMPAGE!<cc0c0c0> (5 Kills)"


def test_a_plain_template_is_not_coloured_by_fill():
    assert al.fill("{player} is on fire", {"player": "Ham"}, {"player": "ff3030"}) == "Ham is on fire"


def test_name_first_in_a_template_goes_back_to_normal():
    out = al.colour_names("{player}<cffff00> wins", {"player": "00ffff"})
    assert out == "<c00ffff>{player}<co><cffff00> wins"
    assert al.tidy(out.replace("{player}", "X")) == "<c00ffff>X<cffff00> wins"


def test_angle_brackets_in_a_name_cannot_make_a_code():
    line = al.fill(al.auto_spree(al.SPREE_DEFAULTS[3]), {"player": "<cff0000>Evil"}, {"player": "40c0ff"})
    assert "(cff0000)Evil" in line and chat_markup.tag_problem(line) is None


def test_team_colours():
    assert al.team_colour(1) == "40c0ff" and al.team_colour("2") == "ff3030"
    assert al.team_colour(None) == al.team_colour(0) == al.team_colour("x") == al.NO_TEAM


def test_every_spree_line_fits_118_with_the_longest_name_and_keeps_its_words():
    templates = [al.auto_spree(t, i) for i, t in enumerate(DALE.values())]
    templates.append(al.auto_lead(al.SPREE_END_WITHOUT))
    for template in templates:
        line = al.fill(template, {"player": LONG, "kills": 99}, {"player": "40c0ff"})
        sent = al.render(line, al.HELPER_LIMIT, True)
        assert len(sent) <= al.HELPER_LIMIT
        assert chat_markup.visible(sent) == chat_markup.visible(line)      # only codes may go


def test_two_long_names_lose_colour_codes_from_the_end_not_words():
    line = al.fill(al.auto_lead(al.SPREE_END_WITH_KILLER),
                   {"player": LONG, "killer": "B" * 31, "kills": 12},
                   {"player": "40c0ff", "killer": "ff3030"})
    sent = al.fit(line, al.HELPER_LIMIT)
    assert len(sent) <= al.HELPER_LIMIT
    assert chat_markup.visible(sent) == chat_markup.visible(line)
    assert sent.startswith("<cff3030>BBB")                                # the first colours stay


def test_fit_cuts_the_words_only_when_no_code_is_left():
    assert al.fit("<cffff00>" + "x" * 130, 118) == "x" * 118


def test_stock_server_gets_the_plain_words_cut_to_59():
    line = al.fill(al.auto_spree(DALE[3]), {"player": "Badger"}, {"player": "40c0ff"})
    assert al.render(line, 59, False) == "Badger is on a KILLING SPREE! (3 Kills)"
    long_line = al.fill(al.auto_spree(DALE[3]), {"player": LONG}, {"player": "40c0ff"})
    assert len(al.render(long_line, 59, False)) <= 59


def test_choose_prefers_a_line_that_fits_whole():
    import random
    lines = ["<cffff00>" + "x" * 115, "<cffff00>short"]
    assert al.choose(lines, 118, True, random.Random(1)) == "<cffff00>short"
    assert al.choose([], 118, True) == ""


# ---- the Sprees tab ----------------------------------------------------------------

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

import wolfrat.app as app_module  # noqa: E402
from wolfrat import admin_commands, score_lead as sl, zone_rules  # noqa: E402,F401
from wolfrat.runtime import DesktopRuntime  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv[:1])


class Server:
    players = []
    is_connected = True

    def _log(self, msg):
        pass

    def send_chat(self, msg):
        pass

    def refresh_players(self, quiet=False):
        pass


class Messages:
    _kd_enabled = False


def make_tab(qtbot, folder, monkeypatch, said):
    def submit(owner, op, on_success=None, context="", *a, **k):
        said.append(op.__defaults__[0])
        if on_success is not None:
            on_success(None)

    monkeypatch.setattr(app_module, "submit_admin", submit)
    tab = app_module.SpreeTab(Server(), Messages(), DesktopRuntime.isolated(folder))
    qtbot.addWidget(tab)
    tab._stop_end_watch()                    # never read a real server from a test
    tab._first_blood_enabled = False
    tab.helper = []
    return tab


@pytest.fixture
def sprees(qtbot, tmp_path, monkeypatch):
    said = []
    tab = make_tab(qtbot, tmp_path, monkeypatch, said)
    tab.said, tab.folder = said, tmp_path
    yield tab
    admin_commands.set_extended_chat(False)


def with_helper(tab):
    tab.broadcast_ready = lambda: True
    tab.broadcast_line = lambda name, text: tab.helper.append((name, text)) or True


def p(pid, name, kills, deaths=0, team=1):
    return {"id": str(pid), "name": name, "kills": str(kills), "deaths": str(deaths), "team": str(team)}


def streak(tab, kills, name="Badger", team=1):
    tab.check_sprees([p(3, name, 0, team=team), p(4, "Ham", 0, team=2)])
    tab.check_sprees([p(3, name, kills, team=team), p(4, "Ham", 0, kills, team=2)])


def test_spree_through_the_helper_in_colour_to_everyone(sprees):
    with_helper(sprees)
    streak(sprees, 5)
    assert sprees.said == []                                   # no CHAT SEND
    (anchor, text), = sprees.helper
    assert anchor == "Badger"
    assert text == "<c40c0ff>Badger<cc0c0c0> is on a <cffff00>RAMPAGE!<cc0c0c0> (5 Kills)"
    assert "RAMPAGE! (5 Kills)" in sprees.log_text.toPlainText()
    assert "<c" not in sprees.log_text.toPlainText()


def test_rebels_name_is_red(sprees):
    with_helper(sprees)
    streak(sprees, 3, name="Spaghetti", team=2)
    assert sprees.helper[0][1].startswith("<cff3030>Spaghetti<cc0c0c0>")


def test_helper_not_loaded_on_a_stock_server_sends_the_plain_words(sprees):
    streak(sprees, 5)
    assert sprees.said == ["Badger is on a RAMPAGE! (5 Kills)"]


def test_helper_not_loaded_on_a_long_chat_server_sends_colour(sprees):
    admin_commands.set_extended_chat(True)
    streak(sprees, 7)
    assert sprees.said == ["<c40c0ff>Badger<cc0c0c0> is <cff8000>UNSTOPPABLE!<cc0c0c0> (7 Kills)"]


def test_helper_refusing_falls_back_to_chat_send(sprees):
    sprees.broadcast_ready = lambda: True
    sprees.broadcast_line = lambda name, text: False           # player not found / queue full
    streak(sprees, 3)
    assert sprees.said == ["Badger is on a KILLING SPREE! (3 Kills)"]


def test_spree_ended_without_a_killer(sprees):
    with_helper(sprees)
    streak(sprees, 6)
    sprees.helper.clear()
    sprees.check_sprees([p(3, "Badger", 6, 1), p(4, "Ham", 0, 6, team=2)])
    (_anchor, text), = sprees.helper
    assert chat_markup.visible(text) == "Badger's 6-kill spree is over"


def test_spree_ended_with_the_killer_from_memory(sprees):
    with_helper(sprees)
    streak(sprees, 6)
    sprees.helper.clear()
    # Who ended it comes from the server's memory (the kill feed's death event);
    # the list path never knows the killer (the dead _recent_killers is gone, 10 #21).
    sprees._announce_spree_end("Badger", 6, "Ham")
    (_anchor, text), = sprees.helper
    assert chat_markup.visible(text) == "Ham ended Badger's 6-kill spree"
    assert text.startswith("<cff3030>Ham<cc0c0c0> ended <c40c0ff>Badger<cc0c0c0>'s <cff3030>6-kill")


def test_spree_ended_can_be_turned_off_and_has_a_minimum(sprees):
    with_helper(sprees)
    sprees.spree_end_checkbox.setChecked(False)
    streak(sprees, 6)
    sprees.helper.clear()
    sprees.check_sprees([p(3, "Badger", 6, 1), p(4, "Ham", 0, 6, team=2)])
    assert sprees.helper == []
    sprees.spree_end_checkbox.setChecked(True)
    sprees._stop_end_watch()
    sprees.spree_end_min_spin.setValue(8)
    streak(sprees, 6)                                          # a new 6 streak (deaths went back)
    sprees.helper.clear()
    sprees.check_sprees([p(3, "Badger", 6, 2), p(4, "Ham", 0, 6, team=2)])
    assert sprees.helper == []


def test_no_spree_ended_below_the_first_step(sprees):
    with_helper(sprees)
    streak(sprees, 2)
    sprees.check_sprees([p(3, "Badger", 2, 1), p(4, "Ham", 0, 2, team=2)])
    assert sprees.helper == []


def test_ctf_lead_line_in_colour_through_the_helper(sprees):
    with_helper(sprees)
    caps = {"now": {1: 0, 2: 0}}
    sprees.score_mode_source = lambda: sl.CTF
    sprees.team_caps_source = lambda: caps["now"]
    sprees.check_sprees([p(3, "Badger", 0), p(4, "Ham", 0, team=2)])
    sprees.score_tick([])
    caps["now"] = {1: 0, 2: 1}
    sprees.score_tick([])
    (anchor, text), = sprees.helper
    assert anchor == "Badger"                                 # any player carries an everyone line
    assert text == "<cff3030>Rebels<cc0c0c0> capture the <cff8000>first flag of the map!"


def test_zone_capture_in_colour(sprees):
    with_helper(sprees)
    sprees.check_sprees([p(3, "Dale", 0), p(4, "Ham", 0, team=2)])
    sprees.announce_zone_capture(zone_rules.CaptureEvent(2, 3, "Charlie", "Ham", True))
    (anchor, text), = sprees.helper
    assert anchor == "Ham"
    # Shorter default (10 #19): fits 59 with a 15-letter name on a stock server.
    assert chat_markup.visible(text) == "Ham takes Charlie for Rebels: first zone!"
    assert "<cff3030>Ham" in text and "<cffff00>Charlie" in text


def test_saved_lines_stay_plain_in_the_settings_file(qtbot, tmp_path, monkeypatch):
    # The file is shared with older WolfRATs, which send a line as typed: no
    # colour codes may be written into it for them (2026-11-29).
    (tmp_path / "wolfrat_sprees.json").write_text(json.dumps({
        "spree_thresholds": {str(k): v for k, v in DALE.items()},
        "lead_lines": al.LEAD_LINES,
    }))
    tab = make_tab(qtbot, tmp_path, monkeypatch, [])
    tab._save_config()
    text = (tmp_path / "wolfrat_sprees.json").read_text()
    assert "<c" not in text
    assert tab._spree_thresholds == DALE


def test_dales_own_steps_go_out_coloured(sprees):
    sprees._spree_thresholds = dict(DALE)
    with_helper(sprees)
    streak(sprees, 25)
    (_anchor, text), = sprees.helper
    assert text == "<c40c0ff>Badger<cc0c0c0> has a <c00ffff>NUKE!!<cc0c0c0> (25 Kills)"


def test_spree_ended_settings_saved(sprees, qtbot, monkeypatch):
    sprees.spree_end_min_spin.setValue(5)
    sprees.spree_end_checkbox.setChecked(False)
    saved = json.loads((sprees.folder / "wolfrat_sprees.json").read_text())
    assert saved["spree_end_enabled"] is False and saved["spree_end_min"] == 5
    again = make_tab(qtbot, sprees.folder, monkeypatch, [])
    assert not again.spree_end_checkbox.isChecked() and again.spree_end_min_spin.value() == 5


def test_previews_draw_the_colours(sprees):
    # 10 #19: connected to a stock server without the helper, the preview shows
    # what players get there: the plain words.
    html = sprees.spree_preview.text()
    assert "Badger is on a KILLING SPREE!" in html and "#40c0ff" not in html
    with_helper(sprees)
    sprees._show_spree_preview()
    sprees._show_spree_end_preview()
    html = sprees.spree_preview.text()
    assert "Badger" in html and "#40c0ff" in html and "#00ff00" in html
    assert "Spaghetti" in sprees.spree_end_preview.text()
