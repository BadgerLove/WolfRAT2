"""Review 2026-12-15, report 14 (Weather / Sky / Wildlife): one test or more
per fault fixed on fix/review-1215-tabs-chat-weather."""

import json
import os
import warnings
from pathlib import Path

import pytest

from tests.test_sky import FakeSkyServer, make_page, settle
from wolfrat import map_timeline as tl
from wolfrat import sky
from wolfrat import weather_dynamic as d

ROOT = Path(__file__).resolve().parent.parent
LIVE_MAPS = [line.strip().lstrip(chr(0xFEFF)) for line in
             (ROOT / "tests" / "data" / "live_map_names_2026-12-15.txt").read_text(
                 encoding="utf-8").splitlines() if line.strip()]


# ---- the invalid escape in weather_tab.py ---------------------------------

def test_no_invalid_escape_sequences_in_wolfrat():
    bad = []
    for path in sorted((ROOT / "wolfrat").glob("*.py")):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        bad += [f"{path.name}:{w.lineno}" for w in caught if "escape" in str(w.message)]
    assert bad == []


# ---- 14 #4: map-by-map settings match the exact map ------------------------

def _distinct_maps():
    by_name = {}
    for name in LIVE_MAPS:
        by_name.setdefault(d.exact_name(name), name)        # x.bms and x.mis = one map
    return list(by_name.values())


def test_no_rule_reaches_a_look_alike_among_the_live_maps():
    """The reviewer's p1_map_rules.py on the real list: 44 pairs before."""
    maps = _distinct_maps()
    assert len(maps) > 150
    leaks = [(a, b) for a in maps for b in maps
             if a is not b and d.map_rule_for(b, {a: d.MAP_NONE}, maps) == d.MAP_NONE]
    assert leaks == []
    # ... and with no map list known yet (WolfRAT just started)
    leaks = [(a, b) for a in maps for b in maps
             if a is not b and d.map_rule_for(b, {a: d.MAP_NONE}) == d.MAP_NONE]
    assert leaks == []
    # every map still finds its own rule, whatever the case / extension
    for a in maps:
        assert d.map_rule_for(a.upper(), {a: d.MAP_NONE}, maps) == d.MAP_NONE
        assert d.map_rule_for(os.path.splitext(a)[0], {a: d.MAP_NONE}, maps) == d.MAP_NONE


@pytest.mark.parametrize("a, b", [("MegaCity.bms", "MegaCity2.bms"),
                                  ("TK-AQUA.bms", "AD-Aquaduct.bms"),
                                  ("MegaCity.bms", "MegaCityNoHeli.bms")])
def test_setting_one_map_keeps_the_look_alikes_rule_dynamic_page(qtbot, tmp_path, a, b):
    from tests.test_weather import FakeServer
    from tests.test_weather_dynamic_tab import make
    import tests.test_weather_dynamic_tab as dt
    old_maps = dt.MAPS
    dt.MAPS = [(a, a), (b, b), ("TD-Adale.bms", "Adale")]
    try:
        tab, _, _ = make(qtbot, tmp_path, FakeServer())
    finally:
        dt.MAPS = old_maps
    page = tab.dynamic_page

    def pick(name, rule):
        page.map_search.setText("")
        page.map_table.clearSelection()
        for row in range(page.map_table.rowCount()):
            if page.map_table.item(row, 0).data(256) == name:          # UserRole
                page.map_table.selectRow(row)
        page._set_rule(rule)

    pick(a, d.MAP_NONE)
    pick(b, d.MAP_SNOW)
    assert page.config().map_rules == {a: d.MAP_NONE, b: d.MAP_SNOW}
    assert page.rule_for(a) == d.MAP_NONE and page.rule_for(b) == d.MAP_SNOW
    pick(b, d.MAP_NORMAL)                                 # back to Auto: a keeps its rule
    assert page.config().map_rules == {a: d.MAP_NONE}
    assert page.rule_for(b) == d.MAP_NORMAL


def test_timed_steps_editor_keeps_look_alikes_apart(qtbot, tmp_path):
    from tests.test_weather import FakeServer
    from tests.test_weather_dynamic_tab import make
    import tests.test_weather_dynamic_tab as dt
    old_maps = dt.MAPS
    dt.MAPS = [("MegaCity.bms", ""), ("MegaCity2.bms", ""), ("MegaCityNoHeli.bms", "")]
    try:
        tab, _, _ = make(qtbot, tmp_path, FakeServer())
    finally:
        dt.MAPS = old_maps
    page = tab.dynamic_page
    page._timelines = {"MegaCity.bms": [tl.TimedStep(10, "fog", 80)]}
    page._timeline_map = "MegaCity2.bms"
    page._show_timeline()
    assert page.step_table.rowCount() == 0                 # not MegaCity's steps
    page.step_minutes.setValue(5)
    page.step_weather.setCurrentIndex(page.step_weather.findData("rain"))
    page._add_step()
    assert [s.minutes_left for s in page._timelines["MegaCity.bms"]] == [10]
    assert [s.minutes_left for s in page._timelines["MegaCity2.bms"]] == [5]
    assert [s.minutes_left for s in page.steps_for("MegaCity.bms")] == [10]
    assert [s.minutes_left for s in page.steps_for("megacity2.BMS")] == [5]
    assert page.steps_for("MegaCityNoHeli.bms") == []


def test_typed_names_still_work_but_only_when_they_fit_one_map():
    known = ["MegaCity.bms", "MegaCity2.bms", "TD-COD4_KillHouse.bms", "TD-Adale.bms"]
    # an old typed rule still finds its one map ...
    assert d.map_rule_for("TD-COD4_KillHouse.bms", {"cod kill house": d.MAP_SNOW}, known) == d.MAP_SNOW
    # ... but a typed name that fits two maps steers neither
    assert d.map_rule_for("MegaCity2.bms", {"megacity": d.MAP_SNOW}, known) == d.MAP_NORMAL
    # the exact name wins over a typed one
    rules = {"cod kill house": d.MAP_SNOW, "TD-COD4_KillHouse.bms": d.MAP_NONE}
    assert d.map_rule_for("TD-COD4_KillHouse.bms", rules, known) == d.MAP_NONE
    # setting a map replaces only its exact key (never the typed one: no loose delete)
    assert d.same_map_keys("td-cod4_killhouse.BMS", rules) == ["TD-COD4_KillHouse.bms"]


def test_sky_map_rules_keep_look_alikes_apart(qtbot, tmp_path):
    page, server, said, _, now = make_page(qtbot, tmp_path)
    page._maps = [("MegaCity.bms", ""), ("MegaCity2.bms", ""), ("TK-AQUA.bms", ""),
                  ("AD-Aquaduct.bms", "")]
    page._fill_maps()

    def give(name, key=None):
        page.map_search.setText("")
        page.map_table.clearSelection()
        for row in range(page.map_table.rowCount()):
            if page.map_table.item(row, 0).data(256) == name:
                page.map_table.selectRow(row)
        if key is None:
            page._set_rule(clear=True)
        else:
            page.rule_combo.setCurrentIndex(page.rule_combo.findData(key))
            page._set_rule()

    give("MegaCity.bms", "zombie")
    give("MegaCity2.bms", "toxic")
    give("TK-AQUA.bms", "arctic")
    assert page.map_scene("MegaCity.bms").key == "zombie"
    assert page.map_scene("MegaCity2.bms").key == "toxic"
    assert page.map_scene("AD-Aquaduct.bms") is None
    give("MegaCity2.bms")                                  # Normal sky: MegaCity keeps Zombie
    assert page._map_rules == {"MegaCity.bms": "zombie", "TK-AQUA.bms": "arctic"}
    assert page.map_scene("MegaCity2.bms") is None


def test_old_saved_files_keep_working(qtbot, tmp_path):
    """Keys saved by 2.10.44 (file names picked from the list, or a typed
    name) are found by their exact key first."""
    (tmp_path / "wolfrat_sky.json").write_text(json.dumps(
        {"maps": {"MegaCity.bms": "zombie", "zed valley": "toxic"}}), encoding="utf-8")
    page, *_ = make_page(qtbot, tmp_path)
    assert page.map_scene("megacity.bms").key == "zombie"
    assert page.map_scene("MegaCity2.bms") is None
    assert page.map_scene("Zed Valley") .key == "toxic"
    assert page.map_scene("AS-ZedValley.npj").key == "toxic"     # typed, fits one map


# ---- 14 #3: Install never deletes the rest of server.wac ------------------

OWNER_TAIL = "// my own script\r\nif eq(G11, 1) then\r\nset(G11, 0)\r\nendif\r\n"


@pytest.mark.parametrize("begin", [sky.BEGIN, "// >>> Sky colour TEST", "// >>> Fog colour TEST"])
def test_install_refuses_a_begin_line_without_its_end(tmp_path, begin):
    wac = tmp_path / "server.wac"
    original = ("// top\r\n" + begin + "\r\nfogcolor(1, 2, 3)\r\n" + OWNER_TAIL).encode("latin-1")
    wac.write_bytes(original)
    with pytest.raises(sky.SkyError) as caught:
        sky.install_block(tmp_path)
    assert "line 2" in str(caught.value) and "no end line" in str(caught.value)
    assert wac.read_bytes() == original                      # nothing changed
    with pytest.raises(sky.SkyError):
        sky.install_block(tmp_path, remove=True)
    assert wac.read_bytes() == original
    assert not (tmp_path / "server.wac.wolfrat-new").exists()


def test_a_whole_block_still_installs_and_updates_keeping_the_owners_lines(tmp_path):
    wac = tmp_path / "server.wac"
    wac.write_bytes(("// top\r\n// >>> Sky colour TEST\r\nfog(1)\r\n// <<< Sky colour TEST\r\n"
                     + OWNER_TAIL).encode("latin-1"))
    assert sky.install_block(tmp_path) in ("installed", "updated")
    text = wac.read_text(encoding="latin-1")
    assert sky.BEGIN in text and sky.END in text and "my own script" in text
    assert "Sky colour TEST" not in text


def test_every_change_writes_a_fresh_dated_backup(tmp_path, monkeypatch):
    wac = tmp_path / "server.wac"
    wac.write_bytes(OWNER_TAIL.encode("latin-1"))
    stamps = iter(["20261216-010000", "20261216-010500", "20261216-011000"])
    monkeypatch.setattr(sky.time, "strftime", lambda _fmt: next(stamps))
    sky.install_block(tmp_path)                                  # install
    first = (tmp_path / "server.wac.bak-wolfrat-sky").read_bytes()
    assert first == OWNER_TAIL.encode("latin-1")
    after_install = wac.read_bytes()
    sky.install_block(tmp_path, remove=True)                     # remove
    dated = sorted(p.name for p in tmp_path.iterdir() if ".bak-wolfrat-sky-" in p.name)
    assert dated == ["server.wac.bak-wolfrat-sky-20261216-010000",
                     "server.wac.bak-wolfrat-sky-20261216-010500"]
    assert (tmp_path / dated[1]).read_bytes() == after_install  # the copy just before removing
    assert (tmp_path / "server.wac.bak-wolfrat-sky").read_bytes() == first   # first kept


def test_install_button_shows_the_refusal(qtbot, tmp_path):
    page, server, said, logged, now = make_page(qtbot, tmp_path, installed=False)
    wac = tmp_path / "server" / "server.wac"
    wac.write_bytes((sky.BEGIN + "\r\n" + OWNER_TAIL).encode("latin-1"))
    page._install()
    assert "no end line" in page.server_lbl.text()
    assert "my own script" in wac.read_text(encoding="latin-1")


# ---- 14 #15: read-only server.wac -------------------------------------------

def _read_only(path):
    import stat
    os.chmod(path, stat.S_IREAD)


def _writable(path):
    import stat
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)


def test_sky_install_into_a_read_only_server_wac_says_so_and_leaves_no_temp(tmp_path):
    wac = tmp_path / "server.wac"
    wac.write_bytes(OWNER_TAIL.encode("latin-1"))
    _read_only(wac)
    try:
        with pytest.raises(sky.SkyError) as caught:
            sky.install_block(tmp_path)
    finally:
        _writable(wac)
    assert "read-only" in str(caught.value) and "administrator" not in str(caught.value)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["server.wac"]


def test_lightning_addon_into_a_read_only_server_wac(tmp_path):
    from wolfrat import weather
    wac = tmp_path / "server.wac"
    wac.write_bytes(OWNER_TAIL.encode("latin-1"))
    _read_only(wac)
    try:
        with pytest.raises(weather.WeatherError) as caught:
            weather.install_addon(tmp_path)
    finally:
        _writable(wac)
    assert "read-only" in str(caught.value)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["server.wac"]


def test_a_failed_swap_deletes_the_temp_file(tmp_path, monkeypatch):
    from wolfrat import weather

    def refuse(_src, _dst):
        raise PermissionError("Access is denied")

    monkeypatch.setattr(weather.os, "replace", refuse)
    with pytest.raises(weather.WeatherError) as caught:
        weather.install_addon(tmp_path)
    assert "administrator" in str(caught.value)              # not read-only: the old advice
    with pytest.raises(sky.SkyError):
        sky.install_block(tmp_path)
    assert not (tmp_path / "server.wac.wolfrat-new").exists()


# ---- 14 #7: no "Sky: Blood Moon." when nothing can show ----------------------

def _g_writes(server):
    return [n for n in range(214, 249) if server.g(n) not in (0,)]


@pytest.mark.parametrize("case", ["retail exe", "not installed", "script not loaded"])
def test_a_map_sky_is_not_announced_when_it_cannot_show(qtbot, tmp_path, case):
    server = FakeSkyServer(capable=case != "retail exe", script=case != "script not loaded")
    page, server, said, logged, now = make_page(qtbot, tmp_path, server=server,
                                                 installed=case != "not installed")
    page._map_rules["Map One"] = "bloodmoon"
    settle(page, server, now, seconds=20)                    # ping times out on 'not loaded'
    assert said == []
    assert server.applied == []
    assert page.keeper.active is None
    if case == "script not loaded":
        assert page._script == "no"
        page._scene_clicked("toxic")                         # the button refuses too
        assert said == [] and "next map load" in page.now_lbl.text()


def test_the_map_sky_is_announced_once_the_script_answers(qtbot, tmp_path):
    page, server, said, logged, now = make_page(qtbot, tmp_path)
    page._map_rules["Map One"] = "bloodmoon"
    page._pump()                                               # before the ping is answered
    assert said == []
    settle(page, server, now)
    assert said == ["Sky: Blood Moon."]
    assert server.held["fogcolor"] is not None


# ---- 14 #11: "Keep it for" is saved when changed -----------------------------

def test_sky_minutes_are_saved_when_changed(qtbot, tmp_path):
    page, *_ = make_page(qtbot, tmp_path)
    page.minutes_spin.setValue(17)
    saved = json.loads((tmp_path / "wolfrat_sky.json").read_text(encoding="utf-8"))
    assert saved["minutes"] == 17
    from wolfrat.sky_page import SkyPage
    reopened = SkyPage(tmp_path / "wolfrat_sky.json")
    qtbot.addWidget(reopened)
    reopened._timer.stop()
    assert reopened.minutes_spin.value() == 17


# ---- 14 #12: a coloured strike never gets stuck ------------------------------

def test_a_strike_is_dropped_when_the_script_check_fails(qtbot, tmp_path):
    server = FakeSkyServer(script=False)
    page, server, said, logged, now = make_page(qtbot, tmp_path, server=server)
    assert page.coloured_strike("Mod", (255, 0, 0)) is None     # accepted while checking
    settle(page, server, now, seconds=20)
    assert page._script == "no"
    assert page._strike is None
    assert all(c.code != sky.CMD_LIGHTNING for c in page.sender.queued())
    assert any("strike dropped" in line for line in logged)
    # the next one gets the real reason, not 'wait for the last strike'
    assert "wait for the last strike" not in (page.coloured_strike("Mod", (0, 0, 255)) or "")


def test_a_strike_is_dropped_after_15_seconds_with_nobody_to_run_the_script(qtbot, tmp_path):
    server = FakeSkyServer()
    server.players = 0                                        # the script sits still
    page, server, said, logged, now = make_page(qtbot, tmp_path, server=server)
    page.server_tick(server, True, "Map One", 0, True)
    assert page.coloured_strike("Mod", (255, 0, 0)) is None
    settle(page, server, now, seconds=10)
    assert page._strike is not None                           # still waiting
    settle(page, server, now, seconds=8)
    assert page._strike is None
    assert page.coloured_strike("Mod", (0, 255, 0)) is None   # a new one is taken


# ---- 14 #13 and #6: chat lines fit, coloured ---------------------------------

def test_sky_list_lines_keep_one_spare_for_the_comma():
    import random
    rng = random.Random(7)
    worst = 0
    for _ in range(3000):
        names = ["".join(rng.choice("abcdefghij") for _ in range(rng.randint(3, 24)))
                 for _ in range(rng.randint(1, 30))]
        lines = sky.chat_lines("Skies:", names)
        worst = max([worst] + [len(line) for line in lines])
        assert "".join(lines).replace(",", "").replace(" ", "").replace("Skies:", "") == \
            "".join(names)                                     # nothing lost
    assert worst <= 59


def _sky_and_weather_lines():
    keeper = sky.SkyKeeper(clock=lambda: 0.0)
    lines = []
    long_name = sky.Scene("x" * 24, "X" * 24, sky.Look({"fog": (1, 2, 3)}), builtin=False)
    for scene in list(sky.BUILTIN_SCENES) + [long_name]:
        lines += [keeper.show(scene, "mod", 240).announce, keeper.show(scene, "mod").announce]
    lines += [keeper.off().announce, "Sky: back to normal for the last minute.",
              "Sky demo over: back to normal.", sky.CHAT_USAGE, sky.LIGHTNING_USAGE]
    lines += sky.chat_lines("Skies:", [s.key for s in sky.BUILTIN_SCENES] + ["x" * 24] * 3)
    lines += ["Weather: custom weather rolling in for 240 min.", "The weather is clearing.",
              "Clear skies for 240 min.", "Earthquake!", "The map's own weather is back.",
              "Weather: the sky is clouding over...", "Weather: blizzard moving in."]
    return [line for line in lines if line]


def test_every_weather_and_sky_line_goes_out_coloured_and_fits():
    """14 #6 (core-chat wired send_chat to app.say_public, tone INFO): each line
    gets a colour, and fits 59 on a stock server (the code is stripped there)
    and 118 on a long chat server (the code counts)."""
    from wolfrat import chat_markup, chat_out
    from wolfrat.protocol import split_chat
    for line in _sky_and_weather_lines():
        out = chat_out.coloured(line, chat_out.INFO)
        assert out.startswith("<c") and chat_out.has_colour(out)
        stock = chat_out.for_admin(out, extended=False)
        assert len(stock) <= 59 and not chat_out.has_colour(stock), line
        assert len(chat_out.for_admin(out, extended=True)) <= 118
        assert len(split_chat(stock)) == 1, line                 # never split into a stray word
        assert len(chat_markup.visible(out).split()) <= 23


def test_the_weather_tab_is_wired_to_say_public_with_a_colour():
    """The wiring core-chat added in app.py (read from the source: the main
    window is too big to build here)."""
    text = (ROOT / "wolfrat" / "app.py").read_text(encoding="utf-8")
    start = text.index("self.weather_tab = WeatherTab(")
    block = text[start:start + 600]
    assert "say_public(" in block and "tone=chat_out.INFO" in block and "exempt=True" in block


# ---- 14 #9: the Wildlife attack-distance slider -------------------------------

def _wildlife_tab(qtbot, tmp_path):
    from tests.test_weather import FakeServer
    from tests.test_weather_tab import make
    from tests.test_wildlife import _table_with_no_sharks
    server = _table_with_no_sharks(FakeServer())
    tab, said, attaches = make(qtbot, tmp_path, server)
    return tab, server, said


def test_a_slider_drag_saves_logs_and_polls_once_on_release(qtbot, tmp_path):
    tab, server, _ = _wildlife_tab(qtbot, tmp_path)
    polls, saves = [], []
    real_poll, real_save = tab._poll, tab._save
    tab._poll = lambda: (polls.append(1), real_poll())
    tab._save = lambda *a: (saves.append(1), real_save())
    before = tab.log_list.count()
    slider = tab.wildlife_page.attack_slider
    slider.setSliderDown(True)                               # the owner holds the handle
    for value in range(11, 26):
        slider.setValue(value)
    assert (polls, saves) == ([], [])
    slider.setSliderDown(False)                              # Qt sends sliderReleased
    lines = [tab.log_list.item(i).text() for i in range(before, tab.log_list.count())]
    assert len(polls) == 1 and len(saves) == 1
    assert len(lines) == 1 and "Shark attack distance now 25 m" in lines[0]
    assert "switched off" not in lines[0]
    saved = json.loads((tmp_path / "wolfrat_weather.json").read_text(encoding="utf-8"))
    assert saved["wildlife"]["attack_m"] == 25


def test_arrow_keys_on_the_slider_send_one_change_after_they_stop(qtbot, tmp_path):
    tab, server, _ = _wildlife_tab(qtbot, tmp_path)
    before = tab.log_list.count()
    slider = tab.wildlife_page.attack_slider
    for value in (11, 12, 13):
        slider.setValue(value)
    assert tab.log_list.count() == before
    qtbot.waitUntil(lambda: tab.log_list.count() == before + 1, timeout=3000)
    assert "attack distance now 13 m" in tab.log_list.item(before).text()


def test_switching_hunting_on_still_says_switched_on(qtbot, tmp_path):
    tab, server, _ = _wildlife_tab(qtbot, tmp_path)
    before = tab.log_list.count()
    tab.wildlife_page.enabled_cb.setChecked(True)
    lines = [tab.log_list.item(i).text() for i in range(before, tab.log_list.count())]
    assert any("Hunting sharks switched on (attack distance 10 m)" in line for line in lines)


# ---- Wildlife on a retail / non-TAC server ----------------------------------

def test_wildlife_on_a_retail_server_writes_nothing_and_says_tac_only(qtbot, tmp_path):
    """Same exe build, no shark on the map (retail / another mod): the banner
    says TAC mod only, the status says no sharks, nothing is written - with
    hunting AND 'AI ignores sharks' switched on - and nothing raises."""
    from wolfrat import wildlife as wl
    tab, server, said = _wildlife_tab(qtbot, tmp_path)
    page = tab.wildlife_page
    page.enabled_cb.setChecked(True)
    page.ai_ignore_cb.setChecked(True)
    server.writes.clear()
    for _ in range(3):
        tab._poll()
    assert "TAC mod only" in page.banner_lbl.text()
    assert page.status_lbl.text().startswith("No sharks")
    from wolfrat import weather as w
    # the only write is the weather's own lightning add-on ping (G250), never a shark,
    # its AI or the berserk code
    assert set(server.writes) <= {w.ADDON_REQUEST}
    assert wl.KIN_LEG not in server.writes and wl.KIN_CAVE not in server.writes
    assert said == []


# ---- 14 #10: help text ------------------------------------------------------

def test_help_says_about_20_seconds_after_the_map_has_loaded():
    from wolfrat import weather_tab
    assert "within a few seconds" not in weather_tab._HELP
    assert "about 20 seconds after the map has loaded" in weather_tab._HELP.replace("20 \"\n", "20 ")
    assert weather_tab.WeatherTab.SETTLE_SECONDS == 20


# ---- 14 #8: after a WolfRAT restart mid-map ---------------------------------

def test_same_load_rule():
    from wolfrat import weather as w
    record = {"map": "TD-SulphurCreek.bms", "pid": 77, "end_at": 10_000.0}
    assert w.same_load(record, "td-sulphurcreek.BMS", 77, 10_060.0) is True
    assert w.same_load(record, "TD-SulphurCreek.bms", 77, 10_000.0 + 600) is False   # came round again
    assert w.same_load(record, "TD-SulphurCreek.bms", 78, 10_000.0) is False         # server restarted
    assert w.same_load(record, "TD-Adale.bms", 77, 10_000.0) is False
    assert w.same_load(record, "TD-SulphurCreek.bms", 77, None) is None               # no GameTime
    assert w.same_load(dict(record, end_at=None), "TD-SulphurCreek.bms", 77, 10_000.0) is None
    assert w.weather_from_json(w.weather_to_json(w.PRESETS["storm"])) == w.PRESETS["storm"]
    assert w.weather_from_json({"precip": "lots"}) is None


def _restart(qtbot, tmp_path, rig, minutes):
    """A second WolfRAT on the same settings folder and the same server."""
    from tests.test_weather_dynamic_tab import make
    tab, said, _ = make(qtbot, tmp_path, rig.server, context=lambda: dict(rig.where))
    tab._dynamic._clock = lambda: rig.clock[0]
    tab.sky_page.time_left = lambda: minutes
    tab.sky_page.last_minute_cb.setChecked(False)

    def poll(seconds=5):
        rig.clock[0] += seconds
        rig.server.tick(seconds)
        tab._poll()
    return tab, said, poll


def _rig(qtbot, tmp_path, monkeypatch):
    from tests.test_map_end import Rig
    return Rig(qtbot, tmp_path, monkeypatch, box=False)


def test_a_held_weather_is_taken_up_after_a_restart_on_the_same_map_load(qtbot, tmp_path,
                                                                         monkeypatch):
    from wolfrat import weather as w
    rig = _rig(qtbot, tmp_path, monkeypatch)
    assert rig.tab._start(w.PRESETS["storm"], "storm", 10, "WolfRAT")
    rig.poll()
    saved = json.loads((tmp_path / w.NOW_FILE).read_text(encoding="utf-8"))
    assert saved["map"] == "TD-SulphurCreek.bms" and saved["weather"]["precip"] == 100
    assert saved["end_at"] is not None and saved["pid"] == 77

    tab, said, poll = _restart(qtbot, tmp_path, rig, minutes=12)
    assert tab._schedule.active is None
    # the old record is kept while the new WolfRAT decides
    assert json.loads((tmp_path / w.NOW_FILE).read_text(encoding="utf-8"))["weather"]
    poll(30)
    assert tab._schedule.active == w.PRESETS["storm"]
    assert 500 < tab._schedule.seconds_left() <= 600
    assert "Holding" in tab.active_lbl.text()
    assert not any("rolling in" in line for line in said)          # nothing announced again
    logs = [tab.log_list.item(i).text() for i in range(tab.log_list.count())]
    assert any("picked up" in line for line in logs)


def test_another_load_of_the_same_map_is_not_taken_for_the_old_one(qtbot, tmp_path, monkeypatch):
    from wolfrat import weather as w
    rig = _rig(qtbot, tmp_path, monkeypatch)
    rig.tab._start(w.PRESETS["storm"], "storm", None, "WolfRAT")
    rig.poll()
    tab, said, poll = _restart(qtbot, tmp_path, rig, minutes=25)    # 13 min more left: new load
    poll(30)
    assert tab._schedule.active is None
    assert tab.active_lbl.text() == "No weather set by WolfRAT."


def test_no_gametime_after_a_restart_says_unknown(qtbot, tmp_path, monkeypatch):
    from wolfrat import weather as w
    rig = _rig(qtbot, tmp_path, monkeypatch)
    rig.tab._start(w.PRESETS["fog"], "fog", None, "WolfRAT")
    rig.poll()
    tab, said, poll = _restart(qtbot, tmp_path, rig, minutes=None)
    poll(30)
    assert tab._resume_pending                                     # waits for GameTime
    for _ in range(14):
        poll(5)
    assert not tab._resume_pending
    assert tab._schedule.active is None
    assert "Unknown after a restart" in tab.active_lbl.text()
    assert "map's own" not in tab.active_lbl.text()


def test_a_shown_sky_and_the_maps_own_lightning_survive_a_restart(qtbot, tmp_path, monkeypatch):
    rig = _rig(qtbot, tmp_path, monkeypatch)
    page = rig.page
    page.keeper.map_name = "TD-SulphurCreek.bms"
    page.keeper.show(page.scene("toxic"), "mod", 10, "Mod")
    page.keeper.homes["lightning"] = (85, 85, 90)          # read before WolfRAT changed it
    rig.poll()
    tab, said, poll = _restart(qtbot, tmp_path, rig, minutes=12)
    poll(30)
    keeper = tab.sky_page.keeper
    assert keeper.active is not None and keeper.active.scene.key == "toxic"
    assert keeper.active.source == "mod" and keeper.active.until is not None
    assert keeper.homes["lightning"] == (85, 85, 90)          # not the colour WolfRAT put on
    assert "Toxic" in tab.sky_page.now_lbl.text()
    assert "map's own" not in tab.sky_page.now_lbl.text()
    assert said == []


def test_a_sky_that_cannot_be_matched_to_the_load_is_unknown_not_the_maps_own(qtbot, tmp_path,
                                                                              monkeypatch):
    rig = _rig(qtbot, tmp_path, monkeypatch)
    page = rig.page
    page.keeper.map_name = "TD-SulphurCreek.bms"
    page.keeper.show(page.scene("bloodmoon"), "page", None)
    page.keeper.homes["lightning"] = (85, 85, 90)
    rig.poll()
    tab, said, poll = _restart(qtbot, tmp_path, rig, minutes=None)
    for _ in range(20):
        poll(5)
    keeper = tab.sky_page.keeper
    assert keeper.active is None and keeper.unknown
    assert "Unknown after a restart" in keeper.describe()
    assert keeper.homes["lightning"] == (85, 85, 90)
    # a map change makes it known again: the load put the map's own sky back
    keeper.tick(map_name="TD-Adale.bms", players=1, settled=False, map_scene=None)
    assert keeper.describe() == "The map's own sky."


@pytest.mark.parametrize("text", ['{"map": "TD-SulphurCreek.bms", "weather": {"precip"',
                                  '{"map": 5, "weather": "storm", "sky": [1], "end_at": "x"}'])
def test_a_damaged_record_never_stops_the_tab(qtbot, tmp_path, monkeypatch, text):
    from wolfrat import weather as w
    (tmp_path / w.NOW_FILE).write_text(text, encoding="utf-8")
    rig = _rig(qtbot, tmp_path, monkeypatch)                  # opens, settles, polls
    rig.poll(30)
    assert rig.tab._schedule.active is None
    assert not rig.tab._resume_pending
