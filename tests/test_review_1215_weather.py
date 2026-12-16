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
LIVE_MAPS = [line.strip().lstrip("﻿") for line in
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
