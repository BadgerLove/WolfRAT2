"""A player who is joining is put on the side that needs them (Dale 2026-12-12: "Balancing new
player inbound, switching over, do it silently").  The server gives a joining player a side on
numbers alone - with level teams always the Rebels - the moment they take a slot; while they are
still loading in, WolfRAT swaps them across when the other side is the fairer one.  The plain team
swap: nobody is killed and nothing is said."""

import json
import os
import random

import pytest

from wolfrat import auto_balance as ab
from wolfrat import mmr_core
from wolfrat.auto_balance import Balancer, Move, Note, Place, Say, Tell
from wolfrat.auto_balance_panel import SETTINGS_FILE, AutoBalancePanel
from tests.test_auto_balance import AAS, Clock
from tests.test_auto_balance_skill import lineup

LOADING = 2                     # any slot state but 6 (playing) and 7 (end board)
JO = {"Eve": 950, "Fay": 940}                          # average 945
REBELS = {"Ace": 1130, "Dee": 960}                     # average 1045


class Rig:
    """Two sides, and the players who have just joined: {name: (age, playing, key, state)}."""

    def __init__(self, one, two, **kw):
        self.clock = Clock()
        self.players, self.table = lineup(one, two)
        self.joins = {}
        self.balancer = Balancer(clock=self.clock, rng=random.Random(3), **kw)
        self.balancer.rating_of = self.table.get
        self.balancer.round_now = lambda: (7, 300.0)
        self.balancer.minutes_left = lambda: 20
        self.balancer.joining = lambda name: self.joins.get(name)

    def join(self, name, rating, team, age=4.0, playing=False, key=None, state=LOADING):
        row = str(80 + len(self.players))
        self.players.append({"id": row, "name": name, "team": str(team)})
        self.table[name] = rating
        # The records' slot key starts with the slot number = the player list's # (auto_balance.slot_of).
        self.joins[name] = (age, playing, key or f"{row}:{name}", 6 if playing else state)

    def slot(self, name):
        return next(p["id"] for p in self.players if p["name"] == name)

    def tick(self, seconds=0):
        self.clock.now += seconds
        return self.balancer.tick(self.players, True)

    def move(self, name, team):
        next(p for p in self.players if p["name"] == name)["team"] = str(team)


def placed(actions):
    return {a.player["name"]: a.to_team for a in actions if isinstance(a, Place)}


def notes(actions):
    return [a.text for a in actions if isinstance(a, Note)]


# ---- the arithmetic -----------------------------------------------------------------------------

def test_a_good_player_joining_goes_to_the_side_that_is_short_on_rating():
    side, scores = ab.join_side({1: [950, 940], 2: [1130, 960]}, 1100, on=2)
    assert side == 1
    assert scores[1] == pytest.approx(1.67, abs=0.01)            # Joint Ops 997 v 1045, plus 50 for the extra head
    assert scores[2] == pytest.approx(-168.33, abs=0.01)         # Rebels 1063 v 945, and the extra head


def test_a_weak_player_stays_with_the_weaker_side_when_that_is_fairer():
    side, scores = ab.join_side({1: [1130, 960], 2: [950, 940]}, 900, on=2)
    assert side == 2 and abs(scores[2]) < abs(scores[1])


def test_uneven_numbers_are_left_to_the_server():
    assert ab.join_side({1: [1000, 1000], 2: [1200]}, 1300, on=2) == (2, None)      # the short side, whatever the ratings
    assert ab.join_side({1: [900], 2: [1000, 1000]}, 1300, on=1) == (1, None)


def test_the_first_player_on_an_empty_server_is_left_alone():
    assert ab.join_side({1: [], 2: []}, 1100, on=2) == (2, None)


def test_a_close_call_goes_to_the_side_losing_the_round():
    level = {1: [1000, 1000], 2: [1000, 1000]}                   # +50 on one side, -50 on the other: the same
    assert ab.join_side(level, 1000, on=2, leader=2)[0] == 1     # the Rebels are winning: Joint Ops get them
    assert ab.join_side(level, 1000, on=2, leader=1)[0] == 2
    assert ab.join_side(level, 1000, on=2, leader=0)[0] == 2     # nobody clearly losing: where the server put them
    assert ab.join_side(level, 1000, on=1, leader=0)[0] == 1
    nearly = {1: [1000, 1000], 2: [1004, 1004]}                  # 46 against 54: inside JOIN_CLOSE
    assert ab.join_side(nearly, 1000, on=2, leader=1)[0] == 2


def test_a_clear_case_is_decided_by_the_score_whoever_is_winning():
    assert ab.join_side({1: [950, 940], 2: [1130, 960]}, 1100, on=2, leader=1)[0] == 1


# ---- the balancer ---------------------------------------------------------------------------------

def test_a_loading_player_is_swapped_across_without_a_word():
    rig = Rig(JO, REBELS)
    rig.join("Newman", 1100, team=2)
    actions = rig.tick()
    assert placed(actions) == {"Newman": 1}
    assert not [a for a in actions if isinstance(a, (Say, Tell, Move))]     # nothing said, nobody killed
    line = notes(actions)[0]
    assert line.startswith("Join: Newman (rating 1100, 4s after joining, state 2) put on Joint Ops while loading")
    assert "score -168 on Rebels, +2 on Joint Ops" in line
    assert rig.balancer.last_join == "Newman put on Joint Ops while loading in"
    assert "newman" in rig.balancer._moved                       # no later pick moves them again this round


def test_a_loading_player_on_the_fairer_side_is_left_there():
    rig = Rig(REBELS, JO)                                        # Joint Ops are the strong side now
    rig.join("Newman", 1100, team=2)
    actions = rig.tick()
    assert placed(actions) == {}
    assert notes(actions) == ["Join: Newman (rating 1100, 4s after joining, state 2) stays on Rebels - "
                              "score -2 on Rebels, +168 on Joint Ops"]


def test_each_join_is_decided_once():
    rig = Rig(JO, REBELS)
    rig.join("Newman", 1100, team=2)
    assert placed(rig.tick()) == {"Newman": 1}
    assert rig.tick(5) == []                                     # still on the Rebels in the list (the swap failed, say)
    rig.joins["Newman"] = (9.0, False, rig.slot("Newman") + ":rejoined", LOADING)    # the same name in a new slot is a new join
    assert placed(rig.tick(5)) == {"Newman": 1}


def test_never_once_they_are_playing_and_never_late():
    rig = Rig(JO, REBELS)
    rig.join("Quick", 1100, team=2, playing=True)
    actions = rig.tick()
    assert placed(actions) == {} and "already in the game - left on Rebels" in notes(actions)[0]
    assert "state 6" in notes(actions)[0]
    rig = Rig(JO, REBELS)
    rig.join("Slow", 1100, team=2, age=ab.JOIN_WINDOW + 1)
    actions = rig.tick()
    assert placed(actions) == {} and "seen too late" in notes(actions)[0]
    assert rig.tick(5) == []


def test_a_join_seen_in_its_first_moments_waits_for_the_next_look():
    rig = Rig(JO, REBELS)
    rig.join("Newman", 1100, team=2, age=0.4)
    assert rig.tick() == []
    rig.joins["Newman"] = (5.4, False, rig.slot("Newman") + ":Newman", LOADING)
    assert placed(rig.tick(5)) == {"Newman": 1}


def test_with_uneven_numbers_the_server_has_put_them_on_the_short_side():
    rig = Rig({"Eve": 950, "Fay": 940, "Gus": 930}, REBELS)
    rig.join("Newman", 1100, team=2)                             # 3 v 2 before: the Rebels were short
    actions = rig.tick()
    assert placed(actions) == {}
    assert notes(actions) == ["Join: Newman (rating 1100, 4s after joining, state 2) left on Rebels - "
                              "the numbers were 3 v 2"]


def test_a_map_loading_is_not_people_joining():
    rig = Rig(JO, REBELS)
    for name in ("One", "Two", "Three"):
        rig.join(name, 1100, team=2)
    actions = rig.tick()
    assert placed(actions) == {} and notes(actions) == ["Join: 3 players appeared at once - nobody placed"]
    assert rig.tick(5) == []


def test_two_joining_together_are_placed_one_look_apart():
    rig = Rig({"Eve": 950, "Fay": 940, "Gus": 930}, {"Ace": 1130, "Dee": 960})
    rig.join("First", 1100, team=2, age=6.0)                     # the server: 3 v 2, so the Rebels ...
    rig.join("Second", 1100, team=2, age=3.0)                    # ... then 3 v 3, so the Rebels again
    actions = rig.tick()
    assert placed(actions) == {"First": 1}                       # the one who has waited longest is weighed first,
    assert len(notes(actions)) == 1                              # against everybody else where the server put them
    rig.move("First", 1)
    actions = rig.tick(5)                                        # the other at the next look: 4 v 2 without them
    assert placed(actions) == {} and "left on Rebels - the numbers were 4 v 2" in notes(actions)[0]
    assert rig.tick(5) == []


def test_a_move_ends_the_look_and_the_others_are_weighed_against_the_new_teams():
    rig = Rig(JO, REBELS)
    rig.join("First", 1100, team=2, age=6.0)
    actions = rig.tick()
    assert placed(actions) == {"First": 1}
    rig.move("First", 1)
    rig.join("Second", 1100, team=2, age=3.0)   # 3 v 2 now: the Rebels are short, left there
    actions = rig.tick(5)
    assert placed(actions) == {} and "the numbers were 3 v 2" in notes(actions)[0]


def test_nothing_is_placed_with_the_feature_off_with_rating_balance_off_or_without_ratings():
    for change in ("place", "skill", "ratings", "allowed"):
        rig = Rig(JO, REBELS)
        rig.join("Newman", 1100, team=2)
        if change == "place":
            rig.balancer.place_on = False
        elif change == "skill":
            rig.balancer.skill_on = False
        elif change == "ratings":
            rig.balancer.rating_of = None
        actions = rig.balancer.tick(rig.players, change != "allowed")
        assert placed(actions) == {} and notes(actions) == [], change


def test_a_joining_source_that_fails_never_breaks_the_balance():
    rig = Rig(JO, REBELS)
    rig.join("Newman", 1100, team=2)

    def boom(_name):
        raise RuntimeError("no records")
    rig.balancer.joining = boom
    assert rig.tick() == []


def test_a_placed_player_is_not_picked_by_a_later_swap_in_the_round():
    rig = Rig(JO, REBELS)
    rig.join("Newman", 1100, team=2)
    rig.tick()
    rig.move("Newman", 1)
    sides = ab.teams(rig.players)
    ratings = ab.side_ratings(sides, rig.table.get)
    names = [sides[1][i]["name"] for i in rig.balancer._eligible(sides, ratings)[1]]
    assert "Newman" not in names


# ---- the panel --------------------------------------------------------------------------------------

class PanelRig:
    def __init__(self, folder, with_place=True):
        self.said, self.moved, self.placed, self.logged = [], [], [], []
        self.clock = Clock()
        self.folder = str(folder)
        self.players, self.table = lineup(JO, REBELS)
        self.joins = {}
        self.with_place = with_place
        self.panel = self.build()

    def build(self):
        extra = {"place": lambda p, team: self.placed.append((p["name"], team))} if self.with_place else {}
        panel = AutoBalancePanel(self.folder, say=self.said.append,
                                 move=lambda p, team: self.moved.append((p["name"], team)),
                                 set_jo_balance=lambda on: None, clock=self.clock, rng=random.Random(5),
                                 log=self.logged.append, **extra)
        panel.game_type_source = lambda: AAS
        panel.current_map_source = lambda: "AAS-Doslin.bms"
        panel.rating_source = self.table.get
        panel.round_source = lambda: (3, 300.0)
        panel.minutes_left_source = lambda: 20
        panel.joining_source = lambda name: self.joins.get(name)
        panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(ab.MODE_WOLFRAT))
        return panel

    def join(self, name, rating, team):
        self.players.append({"id": "90", "name": name, "team": str(team)})
        self.table[name] = rating
        self.joins[name] = (4.0, False, "90:123", LOADING)

    def poll(self, seconds=5):
        self.clock.now += seconds
        self.panel.on_players(self.players)

    def saved(self):
        with open(os.path.join(self.folder, SETTINGS_FILE)) as f:
            return json.load(f)


def test_panel_swaps_the_joining_player_the_plain_way_and_only_the_log_hears_of_it(qapp, tmp_path):
    rig = PanelRig(tmp_path)
    assert rig.panel.place_box.isChecked() and rig.panel.place_box.isEnabled()
    rig.join("Newman", 1100, team=2)
    rig.poll()
    assert rig.placed == [("Newman", 1)]
    assert rig.moved == [] and rig.said == []                    # not the kill-and-swap, and not a word in chat
    assert len(rig.logged) == 1 and rig.logged[0].startswith("Join: Newman (rating 1100")
    assert "Last join: Newman put on Joint Ops while loading in." in rig.panel.status_text()


def test_panel_tick_box_turns_it_off_and_is_remembered(qapp, tmp_path):
    rig = PanelRig(tmp_path)
    rig.panel.place_box.setChecked(False)
    assert rig.saved()["place"] is False
    rig.join("Newman", 1100, team=2)
    rig.poll()
    assert rig.placed == [] and rig.logged == []
    again = PanelRig(tmp_path)
    assert not again.panel.place_box.isChecked() and again.panel.balancer.place_on is False
    again.panel.place_box.setChecked(True)
    assert again.saved()["place"] is True and again.panel.balancer.place_on is True


def test_panel_follows_the_rating_balance_switch(qapp, tmp_path):
    rig = PanelRig(tmp_path)
    rig.panel.chat_switch("!mmrbalance", "off", "Dale")
    assert not rig.panel.place_box.isEnabled()
    rig.join("Newman", 1100, team=2)
    rig.poll()
    assert rig.placed == [] and rig.moved == []
    rig.panel.chat_switch("!mmrbalance", "on", "Dale")
    assert rig.panel.place_box.isEnabled() and rig.panel.place_box.isChecked()


def test_panel_built_without_the_plain_swap_never_moves_a_joining_player(qapp, tmp_path):
    rig = PanelRig(tmp_path, with_place=False)
    assert not rig.panel.place_box.isEnabled() and rig.panel.balancer.place_on is False
    rig.join("Newman", 1100, team=2)
    rig.poll()
    assert rig.placed == [] and rig.moved == [] and rig.logged == []
    assert rig.saved().get("place", True) is True                # the owner's wish is kept as it was


# ---- the match records: who has just taken a slot -----------------------------------------------------

def collector_rig(tmp_path):
    from tests.test_mmr_collector import FakePlayers, FakeServer
    from wolfrat import mmr_collector as mc
    server = FakeServer()
    server.join(1, "Early", team=1, joined=1000)
    clock = Clock()
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(server), clock=clock)
    assert collector._open()
    state = {'next_full': 0.0, 'game': 0}

    def look(seconds=1.0):
        clock.now += seconds
        collector.step(clock.now, state)
    return mc, server, clock, collector, look


def test_the_collector_tells_a_player_still_loading_from_one_who_is_playing(tmp_path):
    mc, server, clock, collector, look = collector_rig(tmp_path)
    look()
    assert collector.joining("Early") is None                    # on when WolfRAT started looking: did not just join
    server.join(2, "Newman", team=2, state=LOADING, joined=2000)
    look()
    assert collector.joining("newman") == (0.0, False, "2:2000", LOADING, True)
    look(3.0)
    assert collector.joining("Newman") == (3.0, False, "2:2000", LOADING, True)
    server.u32(server.slot(2) + mc.STATE, mmr_core.IN_MATCH)     # in the game now
    look()
    assert collector.joining("Newman") == (4.0, True, "2:2000", mmr_core.IN_MATCH, True)
    for _ in range(int(mc.JOIN_KEEP) + 1):
        look()
    assert collector.joining("Newman") is None                   # no longer somebody who has just joined
    collector._close()


def test_a_slot_that_drops_out_of_one_look_is_not_a_join(tmp_path):
    mc, server, clock, collector, look = collector_rig(tmp_path)
    look()
    server.put(server.slot(1) + mc.ACTIVE, b"\x00")              # a flicker, as while a map loads
    look()
    server.put(server.slot(1) + mc.ACTIVE, b"\x01")
    server.u32(server.slot(1) + mc.STATE, LOADING)
    look()
    assert collector.joining("Early") is None                    # the same slot and the same join tick
    server.put(server.slot(1) + mc.ACTIVE, b"\x00")
    look()
    server.join(1, "Early", team=2, state=LOADING, joined=7777)  # left and came back: a new tick on the slot
    look()
    assert collector.joining("Early") == (0.0, False, "1:7777", LOADING, True)
    collector._close()


def test_after_a_gap_in_the_looks_who_is_on_did_not_just_join(tmp_path):
    mc, server, clock, collector, look = collector_rig(tmp_path)
    look()
    server.fail = True                                           # the server cannot be read for a while
    for _ in range(3):
        try:
            look(3.0)
        except OSError:
            pass
    server.fail = False
    server.join(2, "Newman", team=2, state=LOADING, joined=2000)  # came in during the gap: for how long is not known
    look()
    look()
    assert collector.joining("Newman") is None
    server.join(3, "Later", team=1, state=LOADING, joined=3000)
    look()
    assert collector.joining("Later") == (0.0, False, "3:3000", LOADING, True)
    collector._close()
