"""Team play in the rating (mmr_teamplay.py), maps left out of it, the link history, and the two
small windows of the Match records box (Dale 2026-12-11)."""

import json
import os
import sys

import pytest

from wolfrat import mmr_alts as ma
from wolfrat import mmr_collector as mc
from wolfrat import mmr_core, mmr_rating as mr, mmr_teamplay as tp
from wolfrat.mmr_rating import Ratings

AAS, DM = 0x10010, 0x0


def records(tmp_path=None):
    return mmr_core.open_db(":memory:" if tmp_path is None else str(tmp_path / mc.DATABASE_FILE))


def a_round(db, rid, mission="AS-Test.npj", game=AAS):
    db.execute("INSERT INTO rounds (id, started, mission, game_type, mode) VALUES (?, ?, ?, ?, ?)",
               (rid, 1000.0 * rid, mission, game, mmr_core.MODES.get(game, "?")))


def span(db, rid, name, seconds, revives=0, captures=0, team=1):
    counters = [0] * 42
    counters[tp.REVIVES_INDEX], counters[tp.CAPTURES_INDEX] = revives, captures
    db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, counters_json) VALUES (?,?,?,?,?,?)",
               (rid, name.lower(), name, team, seconds, json.dumps(counters)))
    db.execute("INSERT INTO players VALUES (?,?,?,?) ON CONFLICT(name_lower) DO NOTHING", (name.lower(), name, 0, 0))


def duels(db, rid, killer, victim, n):
    db.executemany("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (?, 1.0, 'kill', ?, ?)",
                   [(rid, killer.lower(), victim.lower())] * n)


# ---- what is counted -----------------------------------------------------------------------------

def test_revives_and_captures_are_added_up_per_player_in_team_games_only():
    db = records()
    a_round(db, 1)
    a_round(db, 2, "DM-Nuke130.bms", DM)
    span(db, 1, "Medic", 3600, revives=12, captures=3)
    span(db, 1, "Medic", 1800, revives=6, captures=1, team=2)         # changed side: both spans count
    span(db, 1, "Rifle", 3600, revives=0, captures=5)
    span(db, 2, "Medic", 3600, revives=50, captures=50)               # deathmatch: not counted

    stats = tp.load(db)

    assert stats == {"medic": [5400.0, 18, 4], "rifle": [3600.0, 0, 5]}
    assert tp.averages(stats) == (pytest.approx(7.2), pytest.approx(3.6))


def test_linked_names_are_one_player_and_a_left_out_map_is_not_counted():
    db = records()
    a_round(db, 1)
    a_round(db, 2, "AS-KnifeOnly.npj")
    span(db, 1, "Main", 3600, revives=4)
    span(db, 1, "Alt", 3600, revives=6)
    span(db, 2, "Main", 3600, revives=40)

    assert tp.load(db, {"main": "main", "alt": "main"}) == {"main": [10800.0, 50, 0]}
    assert tp.load(db, {"main": "main", "alt": "main"}, ["as-knifeonly.NPJ"]) == {"main": [7200.0, 10, 0]}


def test_a_span_with_no_counters_counts_its_time_and_nothing_else():
    db = records()
    a_round(db, 1)
    db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, counters_json) VALUES (1,'old','Old',1,600,NULL)")
    db.execute("INSERT INTO round_spans (round_id, name_lower, name, team, seconds, counters_json) VALUES (1,'bad','Bad',1,600,'[1,2')")

    assert tp.load(db) == {"old": [600.0, 0, 0], "bad": [600.0, 0, 0]}


# ---- how it is scored ----------------------------------------------------------------------------

def test_four_points_for_each_revive_or_capture_an_hour_above_the_average():
    stats = {"medic": [36000.0, 100, 40], "rifle": [36000.0, 20, 40], "mid": [36000.0, 60, 40]}    # 10 h each

    points = tp.points(stats)

    assert tp.averages(stats) == (pytest.approx(6.0), pytest.approx(4.0))
    # medic: 10 an hour, pulled a little to the average by the made-up hour: (100 + 6) / 11 = 9.64
    assert points["medic"] == pytest.approx(4 * (106 / 11 - 6))
    assert points["rifle"] == pytest.approx(-points["medic"])
    assert points["mid"] == pytest.approx(0)


def test_a_few_good_minutes_say_little_and_the_part_is_limited():
    stats = {"new": [600.0, 10, 0], "rest": [360000.0, 400, 300]}         # 60 revives an hour for ten minutes
    points = tp.points(stats)
    assert 0 < points["new"] < 35

    huge = tp.points({"farm": [36000.0, 5000, 0], "rest": [3600000.0, 4000, 3000]})
    assert huge["farm"] == tp.LIMIT
    low = tp.points({"none": [360000.0, 0, 0], "a": [36000.0, 2000, 2000], "b": [36000.0, 2000, 2000]})
    assert low["none"] == -tp.LIMIT


def test_nothing_played_means_no_points():
    assert tp.points({}) == {} and tp.averages({}) == (0.0, 0.0)
    assert tp.points({"x": [0.0, 0, 0]}) == {"x": 0.0}


# ---- in the rating ---------------------------------------------------------------------------------

def test_the_number_is_the_duel_part_plus_the_team_part():
    raw = {("medic", "rifle"): 100, ("rifle", "medic"): 100}
    plain = Ratings.from_duels(raw)
    ratings = Ratings.from_duels(raw, team={"medic": 30.4, "rifle": -12.0, "ghost": 20})

    assert plain.value("medic") == plain.value("rifle") == 1000 and plain.parts_text("medic") is None
    assert (ratings.combat("medic"), ratings.team("medic"), ratings.value("Medic")) == (1000, 30, 1030)
    assert ratings.value("rifle") == 988 and ratings.text("rifle") == "988"
    assert ratings.parts_text("medic") == "combat 1000, team play +30"
    assert ratings.parts_text("rifle") == "combat 1000, team play -12"
    assert ratings.balance("medic") == 1030                             # the balance uses the whole number
    assert [name for _p, name, _d in ratings.table()] == ["medic", "rifle"]
    assert ratings.raw("ghost") == 1020 and ratings.text("ghost") == "NEW" and ratings.parts_text("ghost") is None
    assert sorted(ratings.players()) == ["medic", "rifle"]


def test_a_map_left_out_does_not_count_for_the_rating():
    db = records()
    a_round(db, 1)
    a_round(db, 2, "AS-KnifeOnly.npj")
    duels(db, 1, "a", "b", 5)
    duels(db, 2, "b", "a", 50)

    assert mr.load_duels(db) == {("a", "b"): 5, ("b", "a"): 50}
    assert mr.load_duels(db, ["as-knifeonly.npj"]) == {("a", "b"): 5}
    assert mr.load_duels(db, ["AS-KNIFEONLY.NPJ", " "]) == {("a", "b"): 5}
    assert mr.load_duels(db, ["as-knifeonly"]) == {("a", "b"): 5}            # the name without its ending
    assert mr.maps_clause([]) == ("", [])


def test_the_mmr_leaves_out_deathmatch_coop_redneck_and_kills_between_rounds_and_counts_the_rest():
    """Dale 2026-12-15: the local MMR leaves out ONLY deathmatch, co-op, Redneck Christmas, AI
    kills and kills outside a round (game_modes, the same as the hub); every other mode counts."""
    db = records()
    counted = {1: ("TDM-A.bms", 0x10000), 2: ("KOTH-A.bms", 0x1), 3: ("SD-A.bms", 0x90002), 4: ("FM-A.bms", 0x8),
               5: ("AS-A.npj", AAS), 6: ("X-A.bms", 0x77777)}
    out = {11: ("DM-Nuke.bms", DM), 12: ("CO-Op.npj", 0x10020), 13: ("CO-Op2.npj", 0x30020),
           14: ("TDM-Redneck_Christmas.bms", 0x10000), 15: ("DM-RedneckChristmas.npj", DM)}
    for rid, (mission, game) in list(counted.items()) + list(out.items()):
        a_round(db, rid, mission, game)
        duels(db, rid, "a", "b", 1)
    db.execute("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (NULL, 1.0, 'kill', 'a', 'b')")
    db.execute("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (1, 1.0, 'ai', 'ai', 'b')")

    assert mr.load_duels(db) == {("a", "b"): len(counted)}


def test_a_map_name_with_an_accented_capital_can_be_left_out():
    db = records()
    a_round(db, 1, "DM-ÉCOLE.npj", 0x10000)
    a_round(db, 2)
    duels(db, 1, "a", "b", 7)
    duels(db, 2, "a", "b", 1)

    assert mr.load_duels(db, ["dm-école.npj"]) == {("a", "b"): 1}


def test_team_play_counts_king_of_the_hill_with_two_sides_and_never_coop_or_redneck():
    db = records()
    a_round(db, 1, "KOTH-A.bms", 0x1)                                   # two-team battle (Dale)
    span(db, 1, "Medic", 3600, revives=10)
    span(db, 1, "Rifle", 3600, revives=0, team=2)
    a_round(db, 2, "KOTH-B.bms", 0x1)                                   # everybody on team 1: no teams
    span(db, 2, "Medic", 3600, revives=99)
    a_round(db, 3, "CO-Op.npj", 0x30020)                                # co-op: out of the MMR
    span(db, 3, "Medic", 3600, revives=99)
    a_round(db, 4, "AS-RedneckChristmas.npj")                           # Redneck: out of the MMR
    span(db, 4, "Medic", 3600, revives=99)

    assert tp.load(db) == {"medic": [3600.0, 10, 0], "rifle": [3600.0, 0, 0]}


# ---- the collector ---------------------------------------------------------------------------------

def collector_for(tmp_path):
    from tests.test_mmr_collector import FakePlayers, FakeServer
    db = records(tmp_path)
    a_round(db, 1)
    a_round(db, 2, "AS-KnifeOnly.npj")
    span(db, 1, "Medic", 36000, revives=150, captures=30)
    span(db, 1, "Rifle", 36000, revives=10, captures=30, team=2)
    duels(db, 1, "Medic", "Rifle", 100)
    duels(db, 1, "Rifle", "Medic", 100)
    duels(db, 2, "Rifle", "Medic", 300)                                 # the knife map: Rifle wins everything
    db.commit()
    db.close()
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(FakeServer()))
    assert collector._open()
    return collector


def test_the_collector_counts_team_play_and_the_owner_can_turn_it_off(tmp_path):
    collector = collector_for(tmp_path)
    state = {'next_full': 0.0, 'game': 0}
    ratings = collector.ratings

    assert ratings.team("Medic") > 20 and ratings.team("Rifle") < -20
    assert collector.team_stats["medic"] == [36000.0, 150, 30]
    assert collector.map_kills == {"AS-Test.npj": 200, "AS-KnifeOnly.npj": 300}

    collector.configure(team_play=False)
    collector.step(5000.0, state)
    assert collector.ratings is not ratings and collector.ratings.team("Medic") == 0
    assert collector.team_stats["medic"] == [36000.0, 150, 30]          # still shown in the table
    collector._close()


def test_the_collector_leaves_a_map_out_when_told(tmp_path):
    collector = collector_for(tmp_path)
    state = {'next_full': 0.0, 'game': 0}
    assert collector.ratings.combat("Rifle") > collector.ratings.combat("Medic") + 100
    assert collector.ratings.duels("medic") == 500

    collector.configure(maps_out=["AS-KnifeOnly.npj"])
    collector.step(5000.0, state)

    assert collector.maps_out == frozenset({"as-knifeonly.npj"})
    assert collector.ratings.combat("Rifle") == collector.ratings.combat("Medic") == 1000
    assert collector.ratings.duels("medic") == 200
    assert collector.map_kills["AS-KnifeOnly.npj"] == 300               # the records still hold them
    collector.step(5001.0, state)
    collector._close()


# ---- the link history --------------------------------------------------------------------------------

def test_every_link_made_and_undone_is_written_down_with_its_time(tmp_path):
    path = str(tmp_path / ma.SETTINGS_FILE)
    clock = [1000.0]
    book = ma.AltBook(path, clock=lambda: clock[0])
    weights = {"elk road": 100, "epste1n": 10, "rr": 5}
    auto = [("elk road", "epste1n"), ("elk road", "rr")]

    book.note(ma.build(weights, auto=auto))
    assert book.history() == [(1000.0, ma.H_AUTO, "rr", "elk road"), (1000.0, ma.H_AUTO, "epste1n", "elk road")]
    clock[0] = 2000.0
    book.note(ma.build(weights, auto=auto))                             # nothing new: nothing written
    assert len(book.history()) == 2 and book.version == 0

    book.separate("rr", "elk road")
    clock[0] = 3000.0
    book.note(ma.build(weights, auto=auto, apart=book.snapshot()[0]))
    book.forget("elk road", "rr")
    clock[0] = 4000.0
    book.note(ma.build(weights, auto=auto))                             # linked again: written again

    assert [(when, what) for when, what, _a, _b in book.history()] == [
        (4000.0, ma.H_AUTO), (3000.0, ma.H_BACK), (2000.0, ma.H_APART), (1000.0, ma.H_AUTO), (1000.0, ma.H_AUTO)]
    again = ma.AltBook(path)
    assert again.history() == book.history()
    again.note(ma.build(weights, auto=auto))                            # WolfRAT started again: not written twice
    assert len(again.history()) == 5
    again.link("solo", "elk road")
    assert again.history()[0][1:] == (ma.H_LINK, "elk road", "solo")


def test_the_collector_writes_the_automatic_links_down(tmp_path):
    from tests.test_mmr_alts import collector_with_history
    collector, _lines = collector_with_history(tmp_path)

    assert [(what, a, b) for _when, what, a, b in collector.alts.history()] == [(ma.H_AUTO, "alt", "main")]
    collector._close()


# ---- the windows ---------------------------------------------------------------------------------------

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from wolfrat.mmr_dialogs import HEADERS, MapsOutDialog, RatingsTableDialog, rating_rows
from wolfrat.mmr_panel import SETTINGS_FILE, MatchRecordsPanel

_app = QApplication.instance() or QApplication(sys.argv[:1])


class FakeCollector:
    def __init__(self):
        self.enabled, self.status = True, "Collecting: between rounds. 5 rounds kept so far."
        raw = {("medic", "rifle"): 120, ("rifle", "medic"): 80, ("fresh", "rifle"): 3, ("alt", "rifle"): 10}
        self.links = ma.build(mr.duel_counts(raw), auto=[("medic", "alt")])
        self.team_stats = {"medic": [36000.0, 150, 30], "rifle": [36000.0, 10, 30], "fresh": [300.0, 2, 0]}
        self.ratings = Ratings.from_duels(raw, main=self.links.main, team=tp.points(self.team_stats))
        self.names = {"medic": "Medic", "rifle": "Rifle", "fresh": "<cff0000>Fresh</>", "alt": "Alt"}
        self.map_kills = {"AS-Test.npj": 213, "DM-RedneckChristmas.npj": 87}
        self.alts = ma.AltBook()
        self.team_play, self.configured = True, []

    def configure(self, team_play=None, maps_out=None):
        self.configured.append((team_play, list(maps_out) if maps_out is not None else None))
        if team_play is not None:
            self.team_play = team_play

    def rating_text(self, name):
        return self.ratings.text(name)


def test_the_ratings_table_lists_everybody_with_what_the_number_is_made_of():
    collector = FakeCollector()
    rows = rating_rows(collector)
    ratings = collector.ratings

    assert [row[1] for row in rows] == ["Medic", "Rifle", "Fresh"]
    medic = rows[0]
    assert medic[0] == "1" and medic[2] == str(ratings.value("medic"))
    assert int(medic[3]) + int(medic[4]) == int(medic[2]) and medic[4].startswith("+")
    assert medic[5] == "210" and medic[6:] == ["15.0", "3.0", "Alt"]
    assert rows[2] == ["", "Fresh", "NEW", "", "", "3", "-", "-", ""]          # 5 minutes: no rate shown

    dialog = RatingsTableDialog(collector)
    assert dialog.table.rowCount() == 3 and dialog.table.columnCount() == len(HEADERS)
    assert dialog.table.item(0, 1).text() == "Medic"
    assert "Team play is counted: 4 points" in dialog.note_lbl.text()
    collector.team_play = False
    dialog.refresh()
    assert "Team play is not counted" in dialog.note_lbl.text()
    collector.ratings = None
    dialog.refresh()
    assert dialog.table.rowCount() == 0 and "No match records" in dialog.note_lbl.text()


def test_the_maps_window_ticks_what_is_left_out():
    dialog = MapsOutDialog({"AS-Test.npj": 213, "DM-RedneckChristmas.npj": 87}, ["dm-redneckchristmas.npj", "gone.bms"])

    texts = [dialog.list.item(i).text() for i in range(dialog.list.count())]
    assert texts == ["AS-Test.npj   -   213 kills (71 % of all)",
                     "DM-RedneckChristmas.npj   -   87 kills (29 % of all)   -   always left out",
                     "gone.bms   -   0 kills (0 % of all)"]
    # Redneck Christmas is out by rule (Dale 2026-12-15): ticked, greyed, not in the owner's list
    redneck = dialog.list.item(1)
    assert redneck.checkState() == Qt.CheckState.Checked and not (redneck.flags() & Qt.ItemFlag.ItemIsEnabled)
    assert dialog.chosen() == ["gone.bms"]
    dialog.list.item(0).setCheckState(Qt.CheckState.Checked)
    dialog.list.item(2).setCheckState(Qt.CheckState.Unchecked)
    assert dialog.chosen() == ["as-test.npj"]


def test_a_map_not_played_yet_can_be_left_out_by_typing_it():
    dialog = MapsOutDialog({"AS-Test.npj": 10}, [])

    dialog.add_edit.setText("AS-KnifeOnly.npj")
    dialog.add_typed()
    dialog.add_edit.setText("as-test.npj")                              # one already listed: ticked
    dialog.add_typed()

    assert dialog.chosen() == ["as-knifeonly.npj", "as-test.npj"] and dialog.add_edit.text() == ""
    assert dialog.list.count() == 2


def test_the_box_remembers_team_play_and_the_maps_and_tells_the_collector(tmp_path):
    collector = FakeCollector()
    panel = MatchRecordsPanel(str(tmp_path), collector=collector)
    assert panel.team_box.isChecked() and collector.configured == [(True, [])]
    assert [panel.table_btn.text(), panel.maps_btn.text(), panel.links_btn.text()] == [
        "Ratings table...", "Maps left out...", "Linked names..."]
    assert panel.rating_parts("Medic") == collector.ratings.parts_text("medic") != None

    panel.team_box.setChecked(False)
    panel.set_maps_out(["DM-RedneckChristmas.npj"])

    assert collector.configured[-1] == (False, ["dm-redneckchristmas.npj"])
    with open(os.path.join(str(tmp_path), SETTINGS_FILE)) as f:
        assert json.load(f) == {"enabled": True, "team_play": False, "maps_out": ["dm-redneckchristmas.npj"]}
    assert panel.status_lbl.text().endswith("Left out of the rating: dm-redneckchristmas.npj.")

    again_collector = FakeCollector()
    again = MatchRecordsPanel(str(tmp_path), collector=again_collector)
    assert not again.team_box.isChecked() and again_collector.configured == [(False, ["dm-redneckchristmas.npj"])]


def test_the_linked_names_window_shows_the_history():
    from wolfrat.mmr_alts_dialog import LinkedNamesDialog
    collector = FakeCollector()
    collector.alts = ma.AltBook(clock=lambda: 1_800_000_000.0)
    collector.alts.note(collector.links)
    collector.alts.separate("alt", "medic")

    dialog = LinkedNamesDialog(collector)

    lines = [dialog.history_list.item(i).text() for i in range(dialog.history_list.count())]
    assert len(lines) == 2
    assert lines[0].endswith("Alt  and  Medic:  separated by you")
    assert lines[1].endswith("Alt  and  Medic:  linked automatically (same network)")
