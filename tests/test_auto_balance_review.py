"""Team balance fixes from the 2026-12-15 review (report 04-players, balance helper B-numbers).

- 19 / R3 / B1: no player with a duel = no ratings: the old way (volunteers, random picks); ties
  among equal ratings go at random, not by the player list's order.
- 26 / B2: the balancer starts afresh on every new connection and, with the round not known,
  moves nobody for the first seconds after it.
- 32 / B8: the hold is the server's Start Delay plus a margin, never under 45 s.
- 29 / B5: "Moved to" is said and a swap counted once the player list shows the move; a half
  swap is tried once more, then given up without being counted.
- 31 / B7 and 5 / B14: the joiner is matched by slot number; nobody is placed without a body.
- 35 / B11: a manual Balance / Mix move is told to the balancer.
- 33 / B9, 36 / B13, 63 / B16: the status explains a guessed team game and a four-team game; the
  Automatic row's words.
"""

import random

import pytest

from wolfrat import auto_balance as ab
from wolfrat.auto_balance import Balancer, Move, Note, Place, Say
from wolfrat.auto_balance_panel import AutoBalancePanel
from tests.test_auto_balance import AAS, Clock, applied, moves, roster, says, to_countdown
from tests.test_auto_balance_skill import STRONG, WEAK, Rig, lineup


# ---- 19: no duels on the server = the old way; ties at random ---------------------------------------

class PanelRig:
    def __init__(self, folder, one=STRONG, two=WEAK, game_type=AAS, current_map="AAS-Doslin.bms"):
        self.said, self.moved, self.logged = [], [], []
        self.clock = Clock()
        self.players, self.table = lineup(one, two)
        self.has = True
        self.panel = AutoBalancePanel(str(folder), say=self.said.append, move=self.server_move,
                                      set_jo_balance=lambda on: None, clock=self.clock,
                                      rng=random.Random(5), log=self.logged.append)
        self.panel.game_type_source = lambda: game_type
        self.panel.current_map_source = lambda: current_map
        self.panel.rating_source = lambda name: self.table.get(name, 950.0)
        self.panel.has_ratings_source = lambda: self.has
        self.panel.round_source = lambda: (3, 300.0)
        self.panel.minutes_left_source = lambda: 20
        self.panel.mode_combo.setCurrentIndex(self.panel.mode_combo.findData(ab.MODE_WOLFRAT))

    def server_move(self, player, team):
        self.moved.append((player["name"], team))
        next(p for p in self.players if p["name"] == player["name"])["team"] = str(team)

    def poll(self, seconds=5):
        self.clock.now += seconds
        self.panel.on_players(self.players)


def test_no_duels_on_the_server_means_the_old_way_with_the_volunteer_ask(qapp, tmp_path):
    rig = PanelRig(tmp_path, one={"A": 1, "B": 1, "C": 1, "D": 1}, two={"E": 1, "F": 1})
    rig.has = False                                   # the records are open but nobody has a duel yet
    rig.poll()
    rig.poll(ab.SETTLE_SECONDS)
    assert rig.panel.balancer.auto is False
    assert rig.said == ab.warning_lines(1, 2)         # "type !1 to volunteer", not "picked by rating"
    assert "players are picked by rating" not in " ".join(rig.said)
    assert "no ratings here yet" in rig.panel.status_text()
    assert "volunteer with !1" in rig.panel.status_text()


def test_a_has_ratings_source_that_fails_counts_as_no_ratings(qapp, tmp_path):
    rig = PanelRig(tmp_path)
    rig.panel.has_ratings_source = lambda: 1 / 0
    rig.poll()
    assert rig.panel.balancer.auto is False and rig.panel.balancer.score is None


def test_with_ratings_the_rating_way_stays(qapp, tmp_path):
    rig = PanelRig(tmp_path)
    rig.poll()
    assert rig.panel.balancer.auto is True and rig.panel.balancer.score == pytest.approx(105)


def test_equal_ratings_are_not_picked_by_list_order():
    picked = set()
    for seed in range(30):
        rig = Rig({"A": 950, "B": 950, "C": 950, "D": 950, "E": 950, "F": 950, "G": 950},
                  {"H": 950, "I": 950, "J": 950})
        rig.balancer._rng = random.Random(seed)
        picked |= set(rig.moved(rig.to_deadline()))
    # The old code took the 3rd and 4th rows every time and never the first two (the "top" on a tie).
    assert len(picked) >= 5 and picked & {"A", "B"}


# ---- 26 / 32: afresh on a new connection, and the hold --------------------------------------------

def test_a_warning_from_before_the_map_change_is_dropped_and_nobody_moves_straight_after_connecting():
    clock = Clock()
    b = Balancer(clock=clock, rng=random.Random(1))
    players = roster(6, 4)
    assert says(to_countdown(b, clock, players))      # warned in the old map's last seconds
    clock.now += 40                                    # the map change: no polls
    b.new_connection()
    assert b.state == "idle" and b.pending() == 0
    actions = []
    for _ in range(int((ab.START_HOLD_SECONDS - 1) // 5)):
        clock.now += 5
        actions += b.tick(players, True)
    assert moves(actions) == []                        # not in the first 45 s after connecting
    assert says(actions) == ab.warning_lines(1, 2)     # warned afresh in this round
    for _ in range(4):
        clock.now += 5
        actions += b.tick(players, True)
    assert len(moves(actions)) == 1                    # once the hold is over


def test_with_no_connection_seen_and_no_round_known_it_is_not_held():
    clock = Clock()
    b = Balancer(clock=clock, rng=random.Random(1))
    players = roster(6, 4)
    to_countdown(b, clock, players)
    clock.now += ab.COUNTDOWN_SECONDS
    assert len(moves(b.tick(players, True))) == 1


@pytest.mark.parametrize("delay, hold", [(None, 45), (0, 45), (30, 45), (60, 75), (120, 135), ("x", 45)])
def test_the_hold_is_the_start_delay_plus_a_margin_never_under_45(delay, hold):
    b = Balancer()
    b.start_delay = lambda: delay
    assert b.hold_seconds() == hold


def test_a_long_start_delay_holds_the_moves_with_the_round_known():
    rig = Rig(STRONG, WEAK, age=0.0)
    rig.balancer.start_delay = lambda: 90
    rig.tick()
    rig.tick(ab.SETTLE_SECONDS)
    actions = []
    for _ in range(16):                                # to 100 s into the round
        actions += rig.tick(5)
    assert moves(actions) == [] and rig.balancer.held == "waiting for the round's first seconds to pass"
    for _ in range(2):                                 # 110 s: past 90 + 15
        actions += rig.tick(5)
    assert len(moves(actions)) == 2


def test_the_panel_reads_start_delay_and_starts_afresh_on_connection(qapp, tmp_path):
    rig = PanelRig(tmp_path)
    rig.panel.on_settings({"StartDelay": "90"})
    assert rig.panel.balancer.hold_seconds() == 105
    rig.panel.on_settings({"StartDelay": "oops"})
    assert rig.panel.balancer.hold_seconds() == 45
    rig.poll()
    rig.poll(ab.SETTLE_SECONDS)
    assert rig.panel.balancer.state == "countdown"
    rig.panel.reset_chat()                             # app.py: connected_signal -> reset_chat
    assert rig.panel.balancer.state == "idle"


# ---- 29: said and counted on confirmation; a half swap ------------------------------------------------

def test_a_half_swap_is_tried_again_and_if_it_fails_is_not_counted():
    rig = Rig(STRONG, WEAK)
    done = rig.to_deadline()
    moved = rig.moved(done)
    one, other = sorted(moved)                          # one lands, the other never does
    rig.move(one, moved[one])
    first = rig.tick(5)
    assert says(first) == [f"Moved to {ab.TEAM_NAMES[moved[one]]}: {one}"]
    assert rig.balancer._swaps == 0                    # not counted while half of it is missing
    rig.clock.now += ab.CONFIRM_SECONDS
    retry = rig.tick()
    assert moves(retry) == [other]
    rig.clock.now += ab.CONFIRM_SECONDS
    failed = rig.tick()
    assert says(failed) == [] and any("failed" in a.text for a in failed if isinstance(a, Note))
    assert rig.balancer._swaps == 0                    # the round's swap is not used up
    assert other.lower() not in rig.balancer._moved     # he may be picked again
    assert rig.balancer.state != "cooldown"            # looked again at once (5 v 3 now)


def test_a_moved_player_who_leaves_before_the_list_shows_it_is_not_announced():
    clock = Clock()
    b = Balancer(clock=clock, rng=random.Random(2))
    players = roster(6, 4)
    to_countdown(b, clock, players)
    clock.now += ab.COUNTDOWN_SECONDS
    actions = b.tick(players, True)
    gone = moves(actions)[0]
    clock.now += 5
    after = b.tick([p for p in players if p["name"] != gone], True)
    assert says(after) == [] and any("left the server" in a.text for a in after if isinstance(a, Note))


def test_manual_mode_while_moves_are_on_their_way_says_nothing():
    clock = Clock()
    b = Balancer(clock=clock, rng=random.Random(2))
    players = roster(6, 4)
    to_countdown(b, clock, players)
    clock.now += ab.COUNTDOWN_SECONDS
    actions = b.tick(players, True)
    clock.now += 5
    quiet = b.tick(applied(players, actions), False)
    assert says(quiet) == [] and b.pending() == 0


# ---- 31 / 5: the joiner by slot, and a body first ----------------------------------------------------

class JoinRig(Rig):
    def __init__(self):
        super().__init__({"Eve": 950, "Fay": 940}, {"Ace": 1130, "Dee": 960})
        self.joins = {}
        self.balancer.round_now = lambda: (7, 300.0)
        self.balancer.joining = lambda name: self.joins.get(name)


def test_two_rows_with_one_name_only_the_joining_slot_is_placed():
    rig = JoinRig()
    rig.players.insert(1, {"id": "4", "name": "Smith", "team": "1"})          # old row, still on Joint Ops
    rig.players.append({"id": "9", "name": "Smith", "team": "2"})             # the real joiner, slot 9
    rig.table["Smith"] = 1100
    rig.joins["Smith"] = (4.0, False, "9:12345", 2)
    actions = rig.tick()
    placed = [(a.player["id"], a.to_team) for a in actions if isinstance(a, Place)]
    assert placed in ([], [("9", 1)])                  # never the old row (id 4)
    assert all(a.player["id"] != "4" for a in actions if isinstance(a, (Place, Move)))


def test_two_rows_with_one_name_and_no_slot_in_the_key_nobody_is_placed():
    rig = JoinRig()
    rig.players.insert(1, {"id": "4", "name": "Smith", "team": "1"})
    rig.players.append({"id": "9", "name": "Smith", "team": "2"})
    rig.table["Smith"] = 1100
    rig.joins["Smith"] = (4.0, False, "no-slot-here", 2)
    actions = rig.tick()
    assert not [a for a in actions if isinstance(a, (Place, Move))]
    assert any("two players called Smith" in a.text for a in actions if isinstance(a, Note))


def test_nobody_is_placed_before_the_slot_has_a_body():
    rig = JoinRig()
    rig.players.append({"id": "9", "name": "Newman", "team": "2"})
    rig.table["Newman"] = 1100
    rig.joins["Newman"] = (4.0, False, "9:1", 2, False)                       # no body yet
    assert rig.tick() == []
    rig.joins["Newman"] = (8.0, False, "9:1", 2, True)                        # the body is there now
    assert [a.to_team for a in rig.tick(4) if isinstance(a, Place)] == [1]


def test_a_slot_with_no_body_by_the_end_of_the_window_is_left_alone():
    rig = JoinRig()
    rig.players.append({"id": "9", "name": "Newman", "team": "2"})
    rig.table["Newman"] = 1100
    rig.joins["Newman"] = (ab.JOIN_WINDOW + 1, False, "9:1", 2, False)
    actions = rig.tick()
    assert not [a for a in actions if isinstance(a, Place)]
    assert any("no body" in a.text for a in actions if isinstance(a, Note))


def test_slot_of_reads_the_records_key():
    assert ab.slot_of("9:12345") == 9 and ab.slot_of("x:1") is None and ab.slot_of(None) is None


# ---- 35: a manual move is told to the balancer -------------------------------------------------------

def test_a_manual_move_starts_the_pause_and_the_moved_player_is_not_picked_again(qapp, tmp_path):
    rig = PanelRig(tmp_path, one={"A": 1150, "B": 1050, "C": 1000, "D": 1000, "E": 1000},
                   two={"F": 1000, "G": 1000, "H": 1000})
    rig.poll()
    rig.poll(ab.SETTLE_SECONDS)
    assert rig.panel.balancer.state == "countdown"
    rig.panel.manual_moved(["C"])
    assert rig.panel.balancer.state == "cooldown" and "c" in rig.panel.balancer._moved
    assert "1 moved by hand" in rig.panel.status_text()
    rig.poll(ab.COUNTDOWN_SECONDS)
    assert rig.moved == []                             # the warning from before the click is not carried out


# ---- 33 / 36 / 63: what the status and the row say ----------------------------------------------------

def test_a_four_team_game_is_left_alone_and_the_status_says_why(qapp, tmp_path):
    rig = PanelRig(tmp_path)
    rig.players.append({"id": "70", "name": "Third", "team": "3"})
    for _ in range(20):
        rig.poll(10)
    assert rig.said == [] and rig.moved == []
    assert "more than two teams" in rig.panel.status_text()
    assert ab.extra_teams(rig.players) == 1 and ab.extra_teams(roster(3, 1)) == 0


def test_on_another_pc_the_status_says_the_team_game_is_guessed_from_the_map_name(qapp, tmp_path):
    rig = PanelRig(tmp_path, game_type=None, current_map="Bridge.bms")
    rig.poll()
    text = rig.panel.status_text()
    assert text.startswith("Paused - not a team game, going by the map's name (Bridge.bms)")
    assert "server on this PC" in text
    team = PanelRig(tmp_path, game_type=None, current_map="AAS-Doslin.bms")
    team.poll()
    assert "Team game going by the map's name" in team.panel.status_text()


def test_the_automatic_row_words_and_the_gap_box(qapp, tmp_path):
    assert ab.MODE_LABELS[ab.MODE_WOLFRAT] == "WolfRAT (during the round)"
    rig = PanelRig(tmp_path)
    tip = rig.panel.mode_combo.toolTip()
    assert "by rating" in tip and "!1" in tip
    assert rig.panel.gap_spin.isEnabled()
    rig.panel.mode_combo.setCurrentIndex(rig.panel.mode_combo.findData(ab.MODE_OFF))
    assert not rig.panel.gap_spin.isEnabled()
    rig.panel.mode_combo.setCurrentIndex(rig.panel.mode_combo.findData(ab.MODE_JOINTOPS))
    assert not rig.panel.gap_spin.isEnabled()


def test_the_status_says_when_joint_ops_own_balance_is_also_on(qapp, tmp_path):
    rig = PanelRig(tmp_path)
    rig.panel.on_settings({"AutoBalanceOnRecycle": "1"})
    rig.poll()
    assert "Joint Ops' own balance is also ON on the server" in rig.panel.status_text()
