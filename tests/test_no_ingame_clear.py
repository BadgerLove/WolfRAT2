"""No MISSION CLEAR while a map plays (Dale, 2026-11-28).

His server, 28 Nov: after Load Preset -> Replace the first map change went
wrong three times (18:04, 20:20, 21:34). The vote winner and a mod's !map
were thrown away, the old second map played and then repeated, the list's
first map was removed, its last map was lost and the one before it showed
twice.

Retail: in game, MISSION CLEAR frees the map queue. The next MISSION ADD
builds a new one with the playing cursor at -1, and the map change
(MissionList_GetCurrentEntry @0x4FC540) has no cursor < 0 test: it reads the
next-map word as a one-shot flag (OpenNova novaworld-net-re.md 5.70.1,
"Retail defects in the list ops"). ``Engine`` below is that routine, as far
as these tests need it; its first test replays the 21:34 change.

So WolfRAT empties the list with MISSION REMOVE, every row but the map being
played, and takes that row off after the next map change.
"""

import json
from concurrent.futures import Future

import pytest

from wolfrat import app as app_module
from wolfrat.admin_commands import AvailableMission, MissionEntry
from wolfrat.admin_session import CommandResult
from wolfrat.app import MissionsStore, MissionsTab
from wolfrat.runtime import DesktopRuntime


class Engine:
    """The retail map queue: rows, the playing cursor and the next cursor."""

    def __init__(self, rows, cursor=0):
        self.rows = list(rows)
        self.cursor = cursor
        self.alt = -1
        self.capacity = len(self.rows)
        self.null = False

    def clear(self):                      # MissionList_FreeBuffer @0x4FC480
        self.rows, self.null = [], True

    def append(self, name):               # MissionRotation_Append @0x5019D0
        if self.null:                     # MissionRotation_Alloc(1) @0x501960
            self.null, self.capacity = False, 1
            self.cursor, self.alt = -1, 0
        if len(self.rows) >= self.capacity:
            self.capacity += 5
            self.alt = -1                 # the regrow drops the next cursor
        self.rows.append(name)

    def remove(self, index):              # MissionList_RemoveEntry @0x4FC6C0
        del self.rows[index]
        if self.cursor > index:
            self.cursor -= 1
        if self.alt > index:
            self.alt -= 1

    def set_next(self, index):            # MissionList_SetAltCursor @0x4FC730
        if 0 <= index < len(self.rows):
            self.alt = index

    def advance(self):                    # MissionList_GetCurrentEntry @0x4FC540
        """A map change. Returns the map the server loads."""
        count = len(self.rows)
        assert count >= 2
        if self.cursor >= count:
            self.cursor = 0
        # Cursor -1: the "entry" read is the header, its flag = the next cursor.
        flagged = self.alt != 0 if self.cursor < 0 else False
        if not flagged:
            self.cursor = self.cursor + 1 if self.alt == -1 else self.alt
            self.alt = -1
        else:
            # The one-shot removal, one entry short, slides the list down one
            # over the header: cursor = the first map's catalog number (past
            # the count, so it wraps to 0), next cursor = that map's flag (0).
            old = self.rows
            self.rows = old[1:count - 1] + [old[count - 2]]
            self.cursor, self.alt = 0, 0
        if self.cursor >= len(self.rows):
            self.cursor = 0
        if self.alt >= len(self.rows):
            self.alt = -1
        return self.rows[self.cursor]

    def entries(self):
        playing = (
            self.rows[self.cursor].casefold()
            if 0 <= self.cursor < len(self.rows) else None
        )
        return tuple(
            MissionEntry(
                queue_index=i, filename=name, revision=1,
                is_current=name.casefold() == playing, is_next=i == self.alt,
            )
            for i, name in enumerate(self.rows)
        )


def _done(value):
    future = Future()
    future.set_result(value)
    return future


def _ok(operation):
    return CommandResult(
        operation=operation, replies=("OK",), accepted=True, verified=True
    )


class FakeServer:
    def __init__(self, engine, catalog):
        self.is_connected = True
        self.engine = engine
        self.available_mission_entries = tuple(
            AvailableMission(catalog_index=i, filename=f, description=f, revision=1)
            for i, f in enumerate(catalog, start=1)
        )
        self.calls = []
        self.logs = []

    @property
    def mission_entries(self):
        return self.engine.entries()

    def _log(self, message, *args, **kwargs):
        self.logs.append(message)

    def refresh_available_maps(self, quiet=False):
        return _done(CommandResult(
            operation="MISSION AVAILABLE", replies=(), accepted=True,
            value=self.available_mission_entries,
        ))

    def refresh_missions(self, quiet=False):
        return _done(None)

    def refresh_game_state(self, quiet=False):
        return _done(None)

    def clear_missions(self):
        self.calls.append(("CLEAR",))
        self.engine.clear()
        return _done(_ok("MISSION CLEAR"))

    def add_mission(self, filename, auto_switch_sides=False):
        self.calls.append(("ADD", filename))
        self.engine.append(filename)
        return _done(_ok("MISSION ADD"))

    def remove_mission(self, mission):
        self.calls.append(("REMOVE", mission.queue_index, mission.filename))
        self.engine.remove(mission.queue_index)
        return _done(_ok("MISSION REMOVE"))

    def set_next_mission(self, mission, add_if_missing=False):
        self.calls.append(("SETNEXT", mission.queue_index, mission.filename))
        self.engine.set_next(mission.queue_index)
        return _done(_ok("MISSION SETNEXT"))


# Dale's list of 28 Nov, 21:04, and the map that was on.
LIST = [
    "esc-the_warehouse_AAS.bms", "AS-KutuArmsMarketTAC.npj",
    "AS-KendariAirportTAC.npj", "AS-BanyanForestTAC.npj",
    "AS-SungaiLumbermillTAC.npj", "TK-AlQurnahBasin.npj", "AS-WetLands.npj",
    "TD-UpheavalInBrava.bms", "TD-THIS-SACRAMENT.bms", "FB-DeadlyDiamond.bms",
]
PRESET = [{"file": name, "count": 1} for name in LIST]
OLD = ["AS-KutuArmsMarketTAC.npj", "AS-KendariAirportTAC.npj",
       "AS-BanyanForestTAC.npj", "OLD-Last.bms"]
PLAYING = "AS-BanyanForestTAC.npj"
MEAT = "TK-MeatGrinder.bms"


@pytest.fixture(autouse=True)
def boxes(monkeypatch):
    shown = []
    for kind in ("information", "warning"):
        monkeypatch.setattr(
            app_module.QMessageBox, kind,
            lambda *args, _kind=kind, **kwargs: shown.append((_kind, args[2])),
        )
    monkeypatch.setattr(
        app_module.QMessageBox, "question",
        lambda *args, **kwargs: app_module.QMessageBox.StandardButton.Yes,
    )
    return shown


def _tab(qtbot, tmp_path, rows=OLD, cursor=2, presets=None):
    rt = DesktopRuntime.isolated(tmp_path)
    (tmp_path / "wolfrat_rotations.json").write_text(
        json.dumps(presets if presets is not None else {"tonight": PRESET}),
        encoding="utf-8",
    )
    engine = Engine(rows, cursor)
    server = FakeServer(engine, sorted(set(LIST + OLD + [MEAT])))
    tab = MissionsTab(server, MissionsStore(rt), rt)
    qtbot.addWidget(tab)
    tab.preset_combo.setCurrentText("tonight")
    return tab, server, engine


def _replace(qtbot, monkeypatch, tab):
    monkeypatch.setattr(tab, "_ask_replace_or_add", lambda name, count: "replace")

    def loads():
        return sum(
            m.startswith("Preset 'tonight' loaded") for m in tab.server.logs
        )

    before = loads()
    tab._load_preset()   # reads the server's map list first, then feeds
    qtbot.waitUntil(
        lambda: not tab._feed_active and loads() == before + 1, timeout=3000
    )


def _poll(tab):
    """The 5 s mission poll arriving."""
    tab.update_missions([])


# ---- the fault itself --------------------------------------------------

def test_engine_replays_the_2134_map_change():
    """MISSION CLEAR + the adds + SETNEXT 10: the server loads row 1, drops
    row 0 and the last row, doubles the one before it (wire log 21:34-21:35)."""
    engine = Engine(OLD, cursor=2)
    engine.clear()
    for name in LIST:
        engine.append(name)
    assert not any(m.is_current for m in engine.entries())
    engine.append(MEAT)
    engine.set_next(10)
    assert engine.advance() == "AS-KutuArmsMarketTAC.npj"
    assert engine.rows == LIST[1:] + ["FB-DeadlyDiamond.bms"]
    rows = engine.entries()
    assert rows[0].is_current and rows[0].is_next   # so it plays again


# ---- Replace -----------------------------------------------------------

def test_replace_sends_no_clear_and_keeps_the_map_being_played(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    assert ("CLEAR",) not in server.calls
    # highest row first, the playing row (2) never
    assert [c for c in server.calls if c[0] == "REMOVE"] == [
        ("REMOVE", 3, "OLD-Last.bms"),
        ("REMOVE", 1, "AS-KendariAirportTAC.npj"),
        ("REMOVE", 0, "AS-KutuArmsMarketTAC.npj"),
    ]
    assert engine.rows == [PLAYING] + LIST
    assert engine.cursor == 0
    assert any("stays at the top until the next map starts" in m for m in server.logs)


def test_the_map_picked_after_a_replace_is_the_map_that_loads(qtbot, tmp_path, monkeypatch):
    """21:34 again, on the new WolfRAT: !map Meat Grinder loads Meat Grinder
    and the list is whole."""
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    engine.append(MEAT)
    engine.set_next(len(engine.rows) - 1)
    assert engine.advance() == MEAT
    _poll(tab)
    qtbot.waitUntil(lambda: tab._leftover is None, timeout=3000)
    assert engine.rows == LIST + [MEAT]
    assert engine.rows[engine.cursor] == MEAT


def test_the_kept_row_comes_off_after_the_next_map_change(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    _poll(tab)                                   # same map still on: stays
    assert engine.rows == [PLAYING] + LIST
    assert engine.advance() == LIST[0]           # round ends: top of the list
    _poll(tab)
    qtbot.waitUntil(lambda: tab._leftover is None, timeout=3000)
    assert engine.rows == LIST                   # exactly the saved list
    assert engine.rows[engine.cursor] == LIST[0]
    assert engine.advance() == LIST[1]           # and it carries on in order
    assert any("its old row is off the list" in m for m in server.logs)


def test_a_list_that_starts_with_the_map_being_played_does_not_add_it_twice(qtbot, tmp_path, monkeypatch):
    preset = [{"file": PLAYING, "count": 1}] + [e for e in PRESET if e["file"] != PLAYING]
    tab, server, engine = _tab(qtbot, tmp_path, presets={"tonight": preset})
    _replace(qtbot, monkeypatch, tab)
    assert engine.rows == [e["file"] for e in preset]
    assert tab._leftover is None
    assert engine.advance() == preset[1]["file"]   # not the same map again


def test_a_map_that_is_in_the_list_twice_keeps_both_rows_until_it_ends(qtbot, tmp_path, monkeypatch):
    rows = ["A.bms", PLAYING, "B.bms", PLAYING]
    tab, server, engine = _tab(qtbot, tmp_path, rows=rows, cursor=3)
    _replace(qtbot, monkeypatch, tab)
    assert engine.rows == [PLAYING, PLAYING] + LIST
    assert engine.cursor == 1
    assert engine.advance() == LIST[0]
    _poll(tab)
    qtbot.waitUntil(lambda: tab._leftover is not None and tab._leftover["rows"] == 1, timeout=3000)
    _poll(tab)
    qtbot.waitUntil(lambda: tab._leftover is None, timeout=3000)
    assert engine.rows == LIST
    assert engine.rows[engine.cursor] == LIST[0]


def test_the_kept_row_stays_when_it_is_picked_as_the_next_map(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    engine.advance()
    engine.set_next(0)
    _poll(tab)
    assert engine.rows == [PLAYING] + LIST


def test_the_kept_row_is_left_alone_when_somebody_changed_the_list(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    engine.advance()
    engine.remove(4)                       # an admin removed a map by hand
    before = list(engine.rows)
    _poll(tab)
    assert engine.rows == before
    assert tab._leftover is None


def test_manual_mode_does_not_take_the_kept_row_off(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    engine.advance()
    monkeypatch.setattr(app_module.manual_mode, "quiet", lambda: True)
    _poll(tab)
    assert engine.rows == [PLAYING] + LIST
    monkeypatch.setattr(app_module.manual_mode, "quiet", lambda: False)
    _poll(tab)
    qtbot.waitUntil(lambda: tab._leftover is None, timeout=3000)
    assert engine.rows == LIST


# ---- the kept row is not part of the list (Dale's test, 28 Nov 22:11) ----
# He loaded the list again on the same map, then saved it: the list had the
# map three times and the saved list had it twice.

def test_a_second_replace_on_the_same_map_keeps_one_row(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    _replace(qtbot, monkeypatch, tab)
    assert engine.rows == [PLAYING] + LIST      # not twice at the top
    assert engine.cursor == 0
    assert (("CLEAR",)) not in server.calls
    assert engine.advance() == LIST[0]
    _poll(tab)
    qtbot.waitUntil(lambda: tab._leftover is None, timeout=3000)
    assert engine.rows == LIST


def test_save_leaves_the_kept_row_out(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    _poll(tab)
    monkeypatch.setattr(tab, "_ask_preset_name", lambda suggestion="": "saved")
    tab._save_preset()
    assert [e["file"] for e in tab._presets["saved"]] == LIST
    assert any("Left out of 'saved'" in m for m in server.logs)


def test_edit_order_does_not_show_the_kept_row(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    assert [e.filename for e in tab._order_entries()] == LIST
    order = tab._order_entries()[::-1]
    tab._apply_order(order)
    qtbot.waitUntil(lambda: not tab._feed_active, timeout=3000)
    assert engine.rows == [PLAYING] + LIST[::-1]


def test_the_table_says_which_row_is_the_kept_one(qtbot, tmp_path, monkeypatch):
    tab, server, engine = _tab(qtbot, tmp_path)
    _replace(qtbot, monkeypatch, tab)
    _poll(tab)
    assert "old row: leaves the list when the next map starts" in (
        tab.rotation_table.item(0, 0).text()
    )
    assert "old row" not in tab.rotation_table.item(4, 0).text()   # the list's own copy
    assert tab.rotation_table.item(0, 2).text() == PLAYING


# ---- Edit Order and Clear ----------------------------------------------

def test_edit_order_puts_the_new_order_on_without_a_clear(qtbot, tmp_path):
    tab, server, engine = _tab(qtbot, tmp_path)
    order = [e for e in tab._order_entries()][::-1]      # reversed
    tab._apply_order(order)
    qtbot.waitUntil(lambda: not tab._feed_active, timeout=3000)
    wanted = OLD[::-1]
    assert ("CLEAR",) not in server.calls
    assert engine.rows == [PLAYING] + wanted
    assert engine.advance() == wanted[0]
    _poll(tab)
    qtbot.waitUntil(lambda: tab._leftover is None, timeout=3000)
    assert engine.rows == wanted


def test_the_clear_button_keeps_the_map_being_played(qtbot, tmp_path):
    tab, server, engine = _tab(qtbot, tmp_path)
    tab._clear_rotation()
    qtbot.waitUntil(lambda: not tab._feed_active, timeout=3000)
    assert ("CLEAR",) not in server.calls
    assert engine.rows == [PLAYING]
    assert engine.cursor == 0
    assert any(m == "Cleared mission rotation" for m in server.logs)


# ---- a list the server has already lost its place in --------------------

def test_a_list_with_no_playing_map_is_cleared_and_the_first_map_set_next(qtbot, tmp_path, monkeypatch):
    """A list cleared by an older WolfRAT: nothing to keep. The first map as
    next is the one choice retail gets right from there (flag word 0)."""
    tab, server, engine = _tab(qtbot, tmp_path)
    engine.clear()
    for name in OLD:
        engine.append(name)
    assert not any(m.is_current for m in engine.entries())
    _replace(qtbot, monkeypatch, tab)
    qtbot.waitUntil(lambda: any(c[0] == "SETNEXT" for c in server.calls), timeout=3000)
    assert server.calls[0] == ("CLEAR",)
    assert server.calls[-1] == ("SETNEXT", 0, LIST[0])
    assert engine.rows == LIST
    assert engine.advance() == LIST[0]
    assert engine.rows == LIST                   # nothing lost
    assert engine.advance() == LIST[1]


def test_taking_the_old_list_off_counts_towards_the_time_needed(qtbot, tmp_path):
    tab, server, engine = _tab(qtbot, tmp_path)
    tab.minutes_left = lambda: 2
    assert tab._feed_time_problem(10) is None
    assert tab._feed_time_problem(10, removing=200) is not None
