"""review-1215 tabs-maps: Missions, Map Voting, Chat Bot / player commands, Weapons.

Each test names the review fault it pins (tmp/wolfrat-review-2026-12-15/reports
05-missions, 13-map-voting, 08-chat-bot, 07-weapons) and Dale's decisions of
2026-12-15 (SUMMARY section 3).
"""
import json
import time

import pytest

from wolfrat import app as app_module
from wolfrat import map_list_import, map_match, map_names, map_weapons as mw, mycmd, vote_pause
from wolfrat.admin_commands import AdminCommands, AvailableMission, MissionEntry, raw_command
from tests.command_rig import rig, rigs  # noqa: F401 - fixtures
from tests.test_preset_load_guard import OLD, PRESET, _tab, boxes  # noqa: F401 - fixtures

LONG = "AS-SurgaMountainOverwatchTAC.npj"          # 32: crashed the server 15 Nov and 5 Dec
SHORT = "AS-SurgaMountainOverwatchTA.npj"          # 31: fine


# ---- one 31-character check, every route (05 A1, 03-console 1) ---------------------------

def test_the_limit_counts_the_extension():
    assert len(LONG) == 32 and map_names.too_long(LONG)
    assert len(SHORT) == 31 and not map_names.too_long(SHORT)
    assert map_names.long_names([SHORT, LONG, LONG.lower()]) == [LONG]
    assert "31" in map_names.why(LONG) and "crashes the server" in map_names.why(LONG)
    assert len(map_names.CHAT_REFUSAL) <= 59


def test_the_command_builder_refuses_it_for_every_route():
    with pytest.raises(ValueError, match="crashes the server"):
        AdminCommands.add_mission(AvailableMission(1, LONG, "", revision=1))
    AdminCommands.add_mission(AvailableMission(1, SHORT, "", revision=1))    # fine
    with pytest.raises(ValueError, match="crashes the server"):
        AdminCommands.set_next_mission(MissionEntry(0, LONG, revision=1))   # a game.cfg row


def test_the_console_refuses_it_before_it_is_sent():
    with pytest.raises(ValueError, match="crashes the server"):
        raw_command(f"MISSION ADD {LONG}")
    raw_command(f"MISSION ADD {SHORT}")


def test_the_console_warns_before_sending(qtbot, monkeypatch):
    class Server:
        is_connected = True
        sent = []

        def execute_raw(self, text):
            self.sent.append(text)

    warned = []
    monkeypatch.setattr(app_module.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    tab = app_module.ConsoleTab(Server())
    qtbot.addWidget(tab)
    tab.cmd_input.setText(f"MISSION ADD {LONG}")
    tab._send_command()
    assert tab.server.sent == [] and warned and "crashes the server" in warned[0]


def test_import_leaves_out_long_names_comments_and_setting_lines():
    text = "\n".join([SHORT, LONG, "# TD-Old.bms", "; AS-Gone.npj", "Map1=TD-X.bms", "x" * 5000 + ".bms"])
    imported = map_list_import.parse_map_list(text, "list")
    assert [m["file"] for m in imported.maps] == [SHORT]
    reasons = " | ".join(why for _n, _l, why in imported.left_out)
    assert "crash the server" in reasons and "comment" in reasons and "setting line" in reasons
    assert all(len(line) <= 80 for _n, line, _why in imported.left_out)


def test_add_refuses_a_long_name_with_a_box_and_sends_nothing(qtbot, tmp_path, boxes):
    tab, server = _tab(qtbot, tmp_path)
    tab._add_map_to_rotation(LONG)
    assert server.calls == []
    assert boxes and "crashes the server" in boxes[-1][1]


def test_load_leaves_a_long_name_out_and_keeps_it_in_the_saved_list(qtbot, tmp_path, monkeypatch, boxes):
    preset = PRESET + [{"file": LONG, "count": 1}]
    tab, server = _tab(qtbot, tmp_path, queue=[], presets={"1-coop": preset})
    tab._load_preset()
    qtbot.waitUntil(lambda: not tab._feed_active and len(server.calls) == 3, timeout=3000)
    assert ("ADD", LONG) not in server.calls
    assert [c for c in server.calls if c[0] == "ADD"] == [("ADD", "A.bms"), ("ADD", "B.bms"), ("ADD", "C.bms")]
    assert any("crashes the server" in text for _kind, text in boxes)
    assert tab._presets["1-coop"] == preset


def test_the_phone_load_leaves_it_out_too(qtbot, tmp_path, monkeypatch, boxes):
    tab, server = _tab(qtbot, tmp_path, queue=[], presets={"1-coop": PRESET + [{"file": LONG, "count": 1}]})
    started, text, _status = tab.phone_load_list("1-coop", replace=False)
    assert started and "file name over 31 characters" in text
    qtbot.waitUntil(lambda: not tab._feed_active, timeout=3000)
    assert ("ADD", LONG) not in server.calls


# ---- the load lock (05 A3) ---------------------------------------------------------------

def test_load_takes_the_lock_at_the_press(qtbot, tmp_path, monkeypatch, boxes):
    tab, server = _tab(qtbot, tmp_path)
    seen = []
    monkeypatch.setattr(tab, "_ask_replace_or_add",
                        lambda name, count: seen.append(tab._feed_busy_text()) or None)
    tab._load_preset()
    qtbot.waitUntil(lambda: bool(seen), timeout=3000)
    qtbot.wait(20)
    assert seen and "waiting for an answer" in seen[0]        # held while the box was open
    assert tab._feed is None                                   # Cancel let it go


def test_a_load_cannot_start_over_another(qtbot, tmp_path, monkeypatch, boxes):
    tab, server = _tab(qtbot, tmp_path)
    server.hold_adds = True
    monkeypatch.setattr(tab, "_ask_replace_or_add", lambda name, count: "add")
    tab._load_preset()                                         # running, its first add held
    qtbot.waitUntil(lambda: bool(server.held), timeout=3000)
    assert tab._run_feed([{"file": "A.bms", "count": 1}], "second", replace=False) is False
    assert any("still putting maps" in text for _kind, text in boxes)
    started, text, status = tab.phone_load_list("1-coop", replace=False)
    assert not started and status == 409


def test_edit_order_checks_the_lock_after_the_editor_closes(qtbot, tmp_path, monkeypatch, boxes):
    tab, server = _tab(qtbot, tmp_path)

    def editor(entries):
        tab._reserve_feed("loading 'phone'")                   # the phone started meanwhile
        return list(reversed(entries))

    monkeypatch.setattr(tab, "_run_order_dialog", editor)
    tab._open_order_editor()
    assert server.calls == []
    assert any("about to put maps" in text for _kind, text in boxes)


# ---- 'before last change' (05 A4), Add All (05 A6), saved lists (05 A16 / A9) -------------

def test_replace_keeps_the_old_cycle_as_a_saved_list(qtbot, tmp_path, monkeypatch, boxes):
    tab, server = _tab(qtbot, tmp_path)
    monkeypatch.setattr(tab, "_ask_replace_or_add", lambda name, count: "replace")
    tab._load_preset()
    qtbot.waitUntil(lambda: tab.BACKUP_LIST in tab._presets, timeout=3000)
    backup = tab._presets[tab.BACKUP_LIST]
    assert [m["file"] for m in backup] == OLD
    assert tab.preset_combo.findText(tab.BACKUP_LIST) >= 0


def test_add_all_asks_with_the_count_and_goes_through_the_feed(qtbot, tmp_path, monkeypatch, boxes):
    tab, server = _tab(qtbot, tmp_path, queue=["A.bms"])
    asked = []
    monkeypatch.setattr(app_module.QMessageBox, "question",
                        lambda *a, **k: asked.append(a[2]) or app_module.QMessageBox.StandardButton.No)
    tab._all_maps = [{"file": f, "desc": ""} for f in OLD + ["A.bms", "B.bms", "C.bms"]]
    tab._populate_available_table()
    tab._rotation_maps = ["A.bms"]
    tab._add_all_visible()
    assert asked and "Add 5 maps to the end of the rotation?" in asked[0]
    assert "1 already in the rotation" in asked[0]
    assert server.calls == []                                   # No = nothing sent


def test_rename_and_delete_a_saved_list(qtbot, tmp_path, monkeypatch, boxes):
    tab, server = _tab(qtbot, tmp_path)
    from PyQt6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("weekend", True)))
    tab._rename_preset()
    assert "weekend" in tab._presets and "1-coop" not in tab._presets
    monkeypatch.setattr(app_module.QMessageBox, "question",
                        lambda *a, **k: app_module.QMessageBox.StandardButton.Yes)
    tab.preset_combo.setCurrentText("weekend")
    tab._delete_preset()
    assert "weekend" not in tab._presets
    on_disk = json.loads((tmp_path / "wolfrat_rotations.json").read_text(encoding="utf-8"))
    assert "weekend" not in on_disk and "1-coop" not in on_disk


def test_save_asks_when_the_same_count_holds_other_maps(qtbot, tmp_path, monkeypatch, boxes):
    tab, server = _tab(qtbot, tmp_path, presets={"weekend": [{"file": f, "count": 1} for f in "WXY"]})
    asked = []
    monkeypatch.setattr(tab, "_ask_preset_name", lambda suggestion="": "weekend")
    monkeypatch.setattr(tab, "_confirm_overwrite", lambda *a: asked.append(a) or False)
    tab.update_missions([])
    tab._save_preset()
    assert asked                                               # 3 maps over 3 others: asked


def test_the_kept_row_note_survives_a_restart(qtbot, tmp_path, boxes):
    tab, server = _tab(qtbot, tmp_path)
    tab._leftover = {"file": "old1.bms", "name": "OLD1.bms", "rows": 1, "after": None, "tries": 0}
    tab._leftover_settle()
    again, _ = _tab(qtbot, tmp_path)
    assert again._leftover is not None and again._leftover["file"] == "old1.bms"


def test_the_tac_tick_is_remembered(qtbot, tmp_path, boxes):
    tab, server = _tab(qtbot, tmp_path)
    tab.tac_fuzzy_cb.setChecked(False)
    again, _ = _tab(qtbot, tmp_path)
    assert not again.tac_fuzzy_cb.isChecked()


def test_the_mode_filter_comes_from_the_titles(qtbot, tmp_path, boxes):
    tab, server = _tab(qtbot, tmp_path)
    tab._all_maps = [{"file": "TDX-Thing.bms", "desc": "TD - Thing"},
                     {"file": "Thing2.bms", "desc": "AS - Thing Two"},
                     {"file": "TDH-Other.bms", "desc": "TDH - Other"}]
    tab._populate_available_table()
    modes = [tab.mode_filter.itemText(i) for i in range(tab.mode_filter.count())]
    assert modes == ["All Modes", "AS", "TD", "TDH"]
    tab.mode_filter.setCurrentText("TD")
    assert tab.available_table.rowCount() == 1                  # TDH no longer counts as TD


# ---- Map Weapons (07, 05 B1-B4, B15) -------------------------------------------------------

ROWS = ["0: TD-A.bms - (2x) () () <> <CURRENT MISSION>", "1: TD-B.bms - () () <>"]


def test_x2_first_half_loads_the_same_map_next():
    assert mw.next_map_from_missions(ROWS) == "TD-A.bms"
    flipped = ["0: TD-A.bms - (2x) (IS FLIPPED) () <> <CURRENT MISSION>", "1: TD-B.bms - () () <>"]
    assert mw.next_map_from_missions(flipped) == "TD-B.bms"
    assert mw.next_map_from_missions(ROWS + ["2: TD-C.bms - () () <> <NEXT MISSION>"]) == "TD-C.bms"
    two = ["0: TD-A.bms - <CURRENT MISSION>", "1: TD-A.bms - <CURRENT MISSION>"]
    assert mw.next_map_from_missions(two) is None
    entries = [MissionEntry(0, "TD-A.bms", is_current=True, double_time=True, revision=1),
               MissionEntry(1, "TD-B.bms", revision=1)]
    assert mw.next_from_entries(entries) == "TD-A.bms"


def test_file_names_with_a_dash_stay_whole():
    line = "3: AS - Black Rock TAC.npj - () () <> <CURRENT MISSION>"
    assert mw.current_map_from_missions([line]) == "AS - Black Rock TAC.npj"


def test_rules_match_exact_file_names_only_and_npz():
    rules = [mw.MapRule(match="MegaCity.bms"), mw.MapRule(match="AS-Villa.bms"),
             mw.MapRule(match="DM-HeavenAndHellArena.npz")]
    assert mw.rule_for("MegaCity2.bms", rules) is None
    assert mw.rule_for("AAS-Villa.bms", rules) is None
    assert mw.rule_for("dm-heavenandhellarena", rules).match == "DM-HeavenAndHellArena.npz"
    assert not mw.rule_matches_a_map(rules[0], ["MegaCity2.bms"])


def test_saved_defaults_for_maps_without_a_rule():
    config = mw.MapWeaponsConfig(no_rule=mw.NO_RULE_DEFAULT, default={"WPN_M4": "NEVER"})
    assert mw.rule_or_default("TD-Unknown.bms", config).weapons == {"WPN_M4": "NEVER"}
    again = mw.MapWeaponsConfig.from_json(config.to_json())
    assert again.default == {"WPN_M4": "NEVER"} and again.no_rule == mw.NO_RULE_DEFAULT


# ---- chat !map (05 B5, B6, B13) --------------------------------------------------------------

def test_map_never_loads_on_a_dropped_first_word():
    entries = [map_match.MapEntry("TD - Downtown", "TD-Downtown.bms", "available")]
    assert map_match.find("old town", entries).entry is None


def test_the_exact_file_name_picks_one_of_two_same_titles():
    entries = [map_match.MapEntry("AS - Cargo Bridge", "AS-Cargo Bridge.npj", "available"),
               map_match.MapEntry("AS - Cargo Bridge", "AS-CargoBridge.npj", "available")]
    assert map_match.find("AS-CargoBridge.npj", entries).entry.file == "AS-CargoBridge.npj"
    lines = map_match.choices_lines("cargo", entries)
    assert "AS-CargoBridge.npj" in lines[0]


def test_which_one_lines_stay_within_59():
    names = [map_match.MapEntry(f"AS - The Very Long Named Operation {i}", f"f{i}.bms", "available")
             for i in range(6)]
    assert all(len(line) <= 59 for line in map_match.choices_lines("x", names))


# ---- players' !vote / !skip / !list (Dale 2026-12-15, 08 3.3, 3.4, 3.10-3.12) ---------------

def test_the_pause_is_kept_across_a_restart(tmp_path):
    clock = [1000.0]
    path = tmp_path / "pause.json"
    first = vote_pause.VotePause(path, clock=lambda: clock[0])
    first.start("1.2.3.4:4010", "vote")
    second = vote_pause.VotePause(path, clock=lambda: clock[0] + 60)
    assert second.left("1.2.3.4:4010", "vote") == 15 * 60 - 60
    assert second.left("5.6.7.8:4010", "vote") == 0                 # per server
    assert vote_pause.VotePause(path, clock=lambda: clock[0] + 901).left("1.2.3.4:4010", "vote") == 0


def test_a_failed_vote_pauses_the_next_one(rig):
    rig.game("Griefer", "!vote rapid strike")
    assert rig.tab._vote_active
    rig.tab._vote_timer.stop()
    rig.tab._vote_expired()
    assert any("Paused 15 min" in line for line in rig.server.chat)
    rig.game("Ham", "!vote rapid strike")
    assert rig.server.chat and rig.server.chat[0].startswith("Map votes paused - 1")
    assert not rig.tab._vote_active


def test_a_failed_skip_pauses_skips(rig):
    rig.server.players = rig.server.players + [
        {"name": f"P{i}", "id": 20 + i, "team": 1, "revision": 7, "ping": "40"} for i in range(4)]
    rig.game("Griefer", "!skip")
    assert rig.tab._skip_active
    rig.tab._skip_timer.stop()
    rig.tab._skip_expired()
    rig.game("Ham", "!skip")
    assert rig.server.chat[0].startswith("Skip votes paused - ")


def test_a_passed_vote_never_adds_a_map(rig):
    rig.game("Griefer", "!vote rapid strike")
    rig.tab._vote_timer.stop()
    rig.game("Dale", "!yes")                     # 2 of 3: passed (game() clears the calls first)
    switches = [c for c in rig.server.calls if c[0] == "switch_mission"]
    assert switches and switches[0][-1] == "add_if_missing=False"


def test_a_long_or_coop_rotation_map_cannot_be_voted(rig):
    rig.tab.missions_store._data["rotation"] += [{"name": LONG[:-4], "file": LONG},
                                                   {"name": "CP08", "file": "CP08.BMS"}]
    rig.server.mission_entries = rig.server.mission_entries + [MissionEntry(1, LONG), MissionEntry(2, "CP08.BMS")]
    rig.game("Griefer", f"!vote {LONG}")
    assert rig.server.chat == [map_names.CHAT_REFUSAL]
    rig.game("Griefer", "!vote cp08")
    assert rig.server.chat == ["No votes for co-op or training maps."]
    assert not rig.tab._vote_active


def test_one_vote_at_a_time_and_a_map_change_cancels_it(rig):
    rig.game("Griefer", "!vote rapid strike")
    rig.tab._vote_timer.stop()
    rig.game("Ham", "!skip")
    assert rig.server.chat == ["A vote is running - type !yes"]
    rig.server.mission_entries = [MissionEntry(0, "rapidstrike.bms", is_current=True)]
    rig.tab.on_missions_updated()
    rig.server.mission_entries = [MissionEntry(0, "crossroads.bms", is_current=True)]
    rig.forget()
    rig.tab.on_missions_updated()
    assert rig.server.chat == ["Vote cancelled: the map changed."] and not rig.tab._vote_active


def test_a_voter_who_left_does_not_count(rig):
    rig.server.players = rig.server.players + [
        {"name": f"P{i}", "id": 20 + i, "team": 1, "revision": 7, "ping": "40"} for i in range(3)]
    rig.game("Griefer", "!vote rapid strike")
    rig.tab._vote_timer.stop()
    rig.server.players = [p for p in rig.server.players if p["name"] != "Griefer"]
    assert rig.tab._on_server(rig.tab._vote_voters) == set()


def test_list_is_one_short_line_with_a_cooldown(rig):
    rig.tab.missions_store._data["rotation"] = [{"name": f"Map{i}", "file": f"m{i}.bms"} for i in range(39)]
    rig.game("Griefer", "!list")
    assert rig.server.chat == ["39 maps in the rotation."]
    rig.game("Griefer", "!list")
    assert rig.server.chat == []                                     # once a minute per player
    rig.game("Ham", "!list")
    assert rig.server.chat == []                                     # one public answer per 20 s


def test_list_goes_privately_through_the_helper(rig):
    rig.tab.missions_store._data["rotation"] = [{"name": f"Map{i}", "file": f"m{i}.bms"} for i in range(80)]
    private = []
    rig.tab.private_line = lambda name, line: private.append((name, line)) or True
    rig.game("Griefer", "!list")
    assert rig.server.chat == [] and 1 <= len(private) <= mycmd.MAX_LINES
    assert all(len(line) <= mycmd.LINE_LIMIT for _n, line in private)
    assert "more" in private[-1][1]


# ---- Chat Bot filter and switch word (08 3.1, 3.2, 3.8) ---------------------------------------

@pytest.fixture
def chatbot(qtbot, tmp_path, monkeypatch):
    class Server:
        players = [{"name": "Bass", "id": 3, "team": 1, "revision": 7},
                   {"name": "Ham", "id": 4, "team": 1, "revision": 7}]
        swap_guard = None

        def __init__(self):
            self.calls = []

        def _log(self, *_a, **_k):
            pass

        def punt_player(self, player, why):
            self.calls.append(("punt", player.name, why))

        def ban_player(self, player, why):
            self.calls.append(("PLAYER BAN", player.name))

        def warn_player(self, player, why):
            self.calls.append(("warn", player.name))

        def swap_and_kill(self, player, name):
            self.calls.append(("swap", name))

        def send_chat(self, text):
            self.calls.append(("chat", text))

    def submit(owner, operation, on_success=None, context="", on_failure=None, **_kw):
        result = operation()
        if on_success is not None:
            on_success(result)

    monkeypatch.setattr(app_module, "submit_admin", submit)
    server = Server()
    tab = app_module.ChatBotTab(server, app_module.DesktopRuntime.isolated(tmp_path))
    qtbot.addWidget(tab)
    banned = []
    server._bans_tab = type("Bans", (), {"ban_now": lambda self, name, **kw: banned.append((name, kw)) or [name]})()
    tab.spam_cb.setChecked(False)
    return tab, server, banned


def line(speaker, said):
    return {"id": 1, "text": f"{speaker}: {said}", "speaker": speaker, "said": said}


def test_filter_whole_words_never_the_name(chatbot):
    tab, server, banned = chatbot
    tab.bad_words = {"ass": "Kick"}
    tab.update_chat([line("Bass", "hello all, nice pass, the assault went well")])
    assert server.calls == []


def test_ban_uses_wolfrats_list_and_the_strongest_action_once(chatbot):
    tab, server, banned = chatbot
    tab.bad_words = {"foo": "Warn", "bar": "Kick", "baz": "Ban"}
    tab.update_chat([line("Ham", "foo bar baz")])
    assert banned and banned[0][0] == "Ham" and banned[0][1]["kind"] == "both"
    assert ("PLAYER BAN", "Ham") not in server.calls               # JO's own ban bans nobody
    assert [c[0] for c in server.calls].count("punt") == 1
    assert not any(c[0] == "warn" for c in server.calls)
    assert ("chat", "Ham was banned for bad language") in server.calls


def test_switch_word_is_the_whole_message(chatbot):
    tab, server, banned = chatbot
    tab.update_chat([line("Ham", "never type !switch, it kills you")])
    assert server.calls == []
    tab.update_chat([line("Ham", "!switch")])
    assert server.calls == [("swap", "Ham")]


def test_a_command_cannot_be_the_switch_word(chatbot, monkeypatch):
    tab, server, banned = chatbot
    monkeypatch.setattr(app_module.QMessageBox, "warning", lambda *a, **k: None)
    tab.trigger_input.setText("!swap")
    tab._trigger_edited()
    assert tab.trigger_input.text() == "!switch"
    tab.trigger_input.setText("!team")
    tab._trigger_edited()
    assert tab.live_switch_word() == "!team"


def test_live_chat_shows_text_as_text(chatbot):
    tab, server, banned = chatbot
    tab.update_chat([{"id": 2, "text": "Ham: I <3 this <font size=40>map", "speaker": None}])
    assert "<3 this <font size=40>map" in tab.chat_display.toPlainText()


# ---- Map Voting (13) --------------------------------------------------------------------------

class VoteServer:
    players = [{"name": "A"}, {"name": "B"}]
    player_entries = ()
    game_settings = None
    mission_entries = ()

    def _log(self, *_a, **_k):
        pass


class Missions:
    def __init__(self, files):
        self._rotation_maps = list(files)
        self.minutes_left = lambda: None

    def _find_display_name(self, f):
        return f

    def _mission_entry_at(self, i):
        return MissionEntry(i, self._rotation_maps[i], revision=1)

    def _kept_rows(self, entries=None):
        return 0


@pytest.fixture
def voting(qtbot, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(app_module, "wire_log", lambda *_: None)
    monkeypatch.setattr(app_module, "schedule_once", lambda owner, delay, fn: None)
    tab = app_module.MapVotingTab(VoteServer(), Missions(["TD-A.bms", "TD-B.bms", "TD-A.bms", LONG]),
                                  app_module.DesktopRuntime.isolated(tmp_path))
    qtbot.addWidget(tab)
    tab._tick_timer.stop()
    tab._send_vote_chat = lambda message, context="": sent.append(message)
    return tab, sent


def test_no_current_row_never_reads_the_next_row_as_a_new_map(voting):
    tab, sent = voting
    tab.on_missions_updated(["0: TD-A.bms - () () <> <CURRENT MISSION>"])
    tab._vote_stage = 'done'
    tab.on_missions_updated(["0: TD-A.bms - () () <>", "1: TD-B.bms - () () <> <NEXT MISSION>"])
    assert tab._vote_stage == 'done' and tab._current_map == "TD-A.bms"


def test_the_pool_offers_each_map_once_never_the_played_or_a_long_one(voting):
    tab, sent = voting
    tab._current_map = "TD-B.bms"
    assert [f for _m, f in tab._vote_pool()] == ["TD-A.bms"]


def test_zero_votes_leave_the_rotation_alone(voting):
    tab, sent = voting
    tab._current_map = "TD-X.bms"
    tab.choices_spin.setValue(2)
    assert tab._start_vote() is True
    called = []
    tab.server.set_next_mission = lambda *a, **k: called.append(a)
    tab._end_vote()
    assert called == [] and sent[-1] == "No votes - the rotation continues."
    assert tab._vote_done_map == "TD-X.bms"


def test_a_vote_is_cut_to_fit_the_time_left(voting):
    tab, sent = voting
    tab._current_map = "TD-X.bms"
    tab.duration_spin.setValue(2)
    tab.missions_tab.minutes_left = lambda: 1
    assert tab._start_vote() is True and tab._vote_seconds == 45
    tab._vote_active = False
    tab.missions_tab.minutes_left = lambda: 0
    assert tab._start_vote() is False


def test_a_restart_on_the_voted_map_runs_no_second_vote(qtbot, tmp_path, monkeypatch):
    (tmp_path / "wolfrat_recently_played.json").write_text(
        json.dumps({"current_map": "TD-A.bms", "vote_done_map": "TD-A.bms"}), encoding="utf-8")
    tab = app_module.MapVotingTab(VoteServer(), Missions(["TD-A.bms"]), app_module.DesktopRuntime.isolated(tmp_path))
    qtbot.addWidget(tab)
    tab._tick_timer.stop()
    assert tab._vote_stage == 'done'


def test_a_hand_queued_next_map_stops_the_automatic_vote(voting, monkeypatch):
    tab, sent = voting
    tab._current_map = "TD-A.bms"
    tab.enable_cb.setChecked(True)
    tab.min_players_spin.setValue(tab.min_players_spin.minimum())
    started = []
    monkeypatch.setattr(tab, "_start_vote", lambda: started.append(1) or True)
    tab.note_hand_queued("TD-B.bms", "The owner")
    from wolfrat import vote_rules
    assert tab._act_on_auto_decision(vote_rules.Decision(True, "due", "Status: due")) is False
    assert started == []
