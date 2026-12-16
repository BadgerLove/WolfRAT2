"""Review 2026-12-15, Players tab (04-players), the rating and match records: the fixes.

Fault numbers are the report's (tmp/wolfrat-review-2026-12-15/reports/04-players.md); R-numbers
the rating helper's.  No server, no network: made-up looks and the fake server memory of
test_mmr_collector."""
import os
import sqlite3
import sys
import threading
import time

import pytest

from wolfrat import mmr_collector as mc
from wolfrat import mmr_core, mmr_rating as mr
from wolfrat.mmr_core import Player, Tracker
from wolfrat.mmr_rating import Ratings

from tests.test_mmr_collector import ENTITY_BASE, FakePlayers, FakeServer, collector_for, reader_for
from tests.test_mmr_core import Sim, counters

REVIVES = mmr_core.NAMED['revives'] - 1


def medic(revives=0, deaths=0, team=1, spectator=0, slot=1, name='Medic'):
    c = counters(deaths=deaths)
    c[REVIVES] = revives
    return Player(slot, name, mmr_core.IN_MATCH, team, 1000, c, ip='h', spectator=spectator)


def logged_sim():
    s = Sim()
    s.lines = []
    s.tracker = Tracker(s.db, log=s.lines.append)
    return s


def revives_kept(s, name='medic'):
    return s.db.execute('SELECT COALESCE(SUM(revives), 0) FROM round_spans WHERE name_lower = ?', (name,)).fetchone()[0]


def deaths_kept(s, name='medic'):
    return s.db.execute('SELECT COALESCE(SUM(deaths), 0) FROM round_spans WHERE name_lower = ?', (name,)).fetchone()[0]


# ---- fault 1 (second half): the death loop never reaches the match records -------------------------

def test_max_deaths_is_one_every_two_seconds_plus_one():
    assert [mmr_core.max_deaths(g) for g in (0.0, 1.0, 2.0, 5.0, 60.0, -3.0)] == [1, 1, 2, 3, 31, 1]


def test_an_impossible_jump_of_the_death_counter_is_not_credited_and_is_logged():
    s = logged_sim()
    s.look([], over=1)
    s.look([medic(deaths=1)])
    s.look([medic(deaths=415)])                         # +414 in one second: the spawn death loop
    s.look([medic(deaths=416)])                         # the baseline moved on: the next death counts
    s.look([medic(deaths=416)], over=1)

    assert deaths_kept(s) == 2
    assert any('Medic' in line and '414' in line and 'not counted' in line for line in s.lines)


def test_real_deaths_are_all_counted():
    s = logged_sim()
    s.look([], over=1)
    for second in range(40):
        s.look([medic(deaths=second // 3)])              # a death every three seconds
    s.look([medic(deaths=13)], over=1)

    assert deaths_kept(s) == 13
    assert not any('not counted' in line for line in s.lines)


# ---- fault 22 (R6): a round closed while it ran is not counted twice when it is found again -----------

def test_wolfrat_closed_over_two_minutes_in_a_round_counts_only_what_was_gained_since():
    s = logged_sim()
    s.look([], over=1)
    for i in range(21):
        s.look([medic(revives=i)])
    s.tracker._save(s.t)                                 # WolfRAT closes (mmr_collector._close)
    s.tracker = Tracker(s.db, log=s.lines.append)        # ... and starts again 5 minutes later
    s.t += 300.0
    s.look([medic(revives=30)])                          # the same round, found under way
    s.look([medic(revives=30)], over=1)

    reasons = [r['reason'] for r in s.rounds()]
    assert reasons == ['collector_stopped', 'round_end']
    assert revives_kept(s) == 30                         # the board said 30 (it was 50 before the fix)


def test_the_server_unreadable_for_a_while_in_a_round_counts_only_what_was_gained_since():
    s = logged_sim()
    s.look([], over=1)
    for i in range(11):
        s.look([medic(revives=i)])
    for _ in range(35):                                   # 35 s with no look at the server
        s.t += 1.0
        s.tracker.step(None, s.t)
    s.look([medic(revives=15)])
    s.look([medic(revives=15)], over=1)

    assert [r['reason'] for r in s.rounds()] == ['server_stopped', 'round_end']
    assert revives_kept(s) == 15


def test_a_new_round_on_another_map_starts_from_nothing():
    s = logged_sim()
    s.look([], over=1)
    for i in range(11):
        s.look([medic(revives=i)])
    for _ in range(35):
        s.t += 1.0
        s.tracker.step(None, s.t)
    s.look([medic(revives=4)], mission='AS-Other.npj')     # another map: its board, all of it
    s.look([medic(revives=4)], mission='AS-Other.npj', over=1)

    assert revives_kept(s) == 10 + 4


# ---- fault 60 (R14): the spectator flag counts as no team ------------------------------------------------

def test_a_spectator_with_a_team_byte_left_set_is_on_no_team():
    s = logged_sim()
    s.look([], over=1)
    for i in range(5):
        s.look([medic(revives=i, spectator=1), medic(slot=2, name='Rifle')])
    s.look([medic(revives=4, spectator=1), medic(slot=2, name='Rifle')], over=1)

    names = [row['name'] for row in s.spans()]
    assert names == ['rifle']


# ---- King of the Hill is a two-team mode (Dale 2026-12-15) ----------------------------------------------

def test_a_kill_on_your_own_side_in_king_of_the_hill_is_a_team_kill():
    server = FakeServer(game=0x1)
    server.join(1, "One", team=1)
    server.join(2, "Mate", team=1)
    server.join(3, "Other", team=2)
    reader = reader_for(server)
    game = reader.frame(1.0).game
    reader.deaths(1.0, game)

    server.die(2, killer=1)
    server.die(3, killer=1)
    rows = {row['victim']: row['how'] for row in reader.deaths(1.2, game)}

    assert rows == {'Mate': 'teamkill', 'Other': 'kill'}


def test_king_of_the_hill_with_everybody_on_team_one_has_no_team_kills():
    server = FakeServer(game=0x1)
    server.join(1, "One", team=1)
    server.join(2, "Two", team=1)
    reader = reader_for(server)
    game = reader.frame(1.0).game
    reader.deaths(1.0, game)

    server.die(2, killer=1)

    assert reader.deaths(1.2, game)[0]['how'] == 'kill'


# ---- fault 19 (R3): no duel at all = no ratings, everywhere -------------------------------------------

class _Collector:
    def __init__(self, ratings):
        self.enabled, self.status, self.ratings, self.notice = True, "Collecting.", ratings, ""

    def usable_ratings(self):
        r = self.ratings
        return r if r is not None and r.any() else None

    def rating_text(self, name):
        r = self.usable_ratings()
        return r.text(name) if r is not None else None

    def start(self):
        pass

    def stop(self):
        pass


@pytest.fixture
def qt_app():
    pytest.importorskip("PyQt6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv[:1])


def test_records_with_no_duel_mean_no_ratings_in_the_box_the_reply_and_mycmd(tmp_path, qt_app):
    from wolfrat.mmr_panel import MatchRecordsPanel
    empty = _Collector(Ratings())
    panel = MatchRecordsPanel(str(tmp_path), collector=empty)

    assert not Ratings().any()
    assert panel.has_ratings() is False and panel.mmr_reply("Alice") is None
    assert panel.rating_text("Alice") is None and panel.rating_parts("Alice") is None
    assert "none yet" in panel.status_lbl.text()

    empty.ratings = Ratings(*mr.fit({("alice", "bob"): 3}))
    panel.refresh_status()
    assert panel.has_ratings() is True and panel.mmr_reply("Alice") is not None
    assert panel.rating_text("Alice") == "NEW"
    panel.shutdown()


def test_the_box_shows_the_plain_notice_and_a_fit_still_settling(tmp_path, qt_app):
    from wolfrat.mmr_panel import MatchRecordsPanel
    ratings = Ratings(*mr.fit({("alice", "bob"): 3}), settled=False)
    collector = _Collector(ratings)
    collector.notice = "The match records file was damaged, so WolfRAT put it aside."
    panel = MatchRecordsPanel(str(tmp_path), collector=collector)

    text = panel.status_lbl.text()
    assert collector.notice in text and "Still settling" in text
    panel.shutdown()


# ---- fault 59 (R13): a fit cut short says so; never below 0 -------------------------------------------

def test_a_fit_cut_short_says_it_is_not_settled_and_no_number_is_below_zero():
    duels = {("a", "b"): 30, ("b", "c"): 20, ("c", "a"): 5, ("a", "c"): 9}
    info = {}
    mr.fit(duels, budget=-1.0, info=info)
    assert info == {"settled": False}
    mr.fit(duels, info=info)
    assert info == {"settled": True}
    assert Ratings.from_duels(duels).settled is True

    assert mr.points(1e-9) == 0
    beaten = Ratings.from_duels({("champ", "victim"): 100000})
    assert beaten.combat("victim") >= 0
    assert Ratings({"x": 1e-9}, {"x": 500}, team={"x": -60}).value("x") == 0


# ---- fault 18 (R2): the rating is worked out on its own thread -----------------------------------------

def test_with_the_thread_running_a_long_rating_never_holds_up_the_kill_reading(tmp_path):
    server = FakeServer()
    server.join(1, "Alpha", team=1)
    collector, _lines = collector_for(tmp_path, server)
    collector._background = True                              # as once start() has run
    ran_on, release = [], threading.Event()

    def slow(db=None):
        ran_on.append(threading.current_thread().name)
        release.wait(5.0)                                     # a rating run on a year of records

    collector._work_out = slow
    state = {'next_full': 0.0, 'game': 0}
    collector.configure(team_play=False)                      # a change: the ratings are due again
    began = time.perf_counter()
    collector.step(1000.0, state)
    collector.step(1000.2, state)
    took = time.perf_counter() - began
    deadline = time.time() + 5.0
    while not ran_on and time.time() < deadline:
        time.sleep(0.01)
    release.set()
    collector._close()

    assert took < 0.5
    assert ran_on == ["wolfrat-match-ratings"]
    assert collector._rater is None


def test_the_running_collector_works_the_ratings_out_on_the_rating_thread(tmp_path):
    db = mmr_core.open_db(str(tmp_path / mc.DATABASE_FILE))
    db.execute("INSERT INTO rounds (id, started, mission, game_type) VALUES (1, 0.0, 'TDM-Test.bms', 65536)")
    db.executemany("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (1, 1.0, 'kill', 'vet', 'new')",
                   [()] * 120)
    db.commit()
    db.close()
    server = FakeServer()
    server.join(1, "Vet", team=1)
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(server))

    collector.start()
    deadline = time.time() + 5.0
    while collector.rating_text("Vet") in (None, "NEW") and time.time() < deadline:
        time.sleep(0.05)
    text = collector.rating_text("Vet")
    collector.stop()

    assert text is not None and int(text) > 1000
    assert collector._db is None and collector._rater is None


# ---- fault 25 (R9): a damaged records file is put aside, a new one started, and the owner told ----------

def test_a_damaged_records_file_is_put_aside_and_a_new_one_started(tmp_path):
    with open(tmp_path / mc.DATABASE_FILE, "wb") as f:
        f.write(b"this is not a database at all " * 200)
    lines = []
    collector = mc.MatchCollector(str(tmp_path), log=lines.append, players=FakePlayers(FakeServer()))

    assert collector._open()
    collector.step(1000.0, {'next_full': 0.0, 'game': 0})
    collector._close()

    kept = [name for name in os.listdir(tmp_path) if name.startswith("wolfrat_matches.damaged-")]
    assert len(kept) == 1 and kept[0].endswith(".db")
    with open(tmp_path / kept[0], "rb") as f:
        assert f.read(30) == b"this is not a database at all "
    assert "damaged" in collector.notice and kept[0] in collector.notice
    assert "DatabaseError" not in collector.notice
    db = sqlite3.connect(str(tmp_path / mc.DATABASE_FILE))           # a real, new database with its tables
    assert db.execute("SELECT COUNT(*) FROM rounds").fetchone()[0] == 0
    db.close()


def test_damage_found_while_running_is_put_aside_at_the_next_open(tmp_path):
    collector, _lines = collector_for(tmp_path, FakeServer())
    collector._close()
    collector._damaged = sqlite3.DatabaseError("database disk image is malformed")

    assert collector._open()
    collector._close()

    assert any(n.startswith("wolfrat_matches.damaged-") for n in os.listdir(tmp_path))


def test_only_a_broken_file_counts_as_damage():
    assert mc.is_damaged(sqlite3.DatabaseError("file is not a database"))
    assert mc.is_damaged(sqlite3.DatabaseError("database disk image is malformed"))
    assert not mc.is_damaged(sqlite3.OperationalError("database is locked"))
    assert not mc.is_damaged(sqlite3.OperationalError("disk I/O error"))
    assert not mc.is_damaged(OSError("file is not a database"))


# ---- fault 58 (R12), as decided at the second review (Wendy): an existing scrambling key is ----------
# ---- NEVER replaced, short or not: a new one would change every scrambled address -------------------

@pytest.mark.parametrize("old", [b"", b"0123456789"])
def test_an_existing_salt_is_never_replaced(tmp_path, old):
    (tmp_path / mc.SALT_FILE).write_bytes(old)
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(FakeServer()))

    assert collector._open()
    salt = collector._reader.salt
    collector._close()

    assert salt == old and (tmp_path / mc.SALT_FILE).read_bytes() == old
    assert not os.path.exists(str(tmp_path / mc.SALT_FILE) + ".short")
    assert not collector.notice


def test_a_new_install_gets_a_long_salt(tmp_path):
    collector = mc.MatchCollector(str(tmp_path), players=FakePlayers(FakeServer()))
    assert collector._open()
    salt = collector._reader.salt
    collector._close()
    assert len(salt) == 32 and salt == (tmp_path / mc.SALT_FILE).read_bytes()


# ---- fault 3 (R1): two people on together are never one player through a third name ------------------

def _visits(db, name, ip, joined, left):
    db.execute("INSERT INTO sessions (name_lower, name, joined, left, ip_hash) VALUES (?,?,?,?,?)",
               (name.lower(), name, joined, left, ip))
    db.execute("INSERT INTO player_ips VALUES (?,?,?,?,1) ON CONFLICT(name_lower, ip_hash) DO NOTHING",
               (name.lower(), ip, joined, joined))


def test_two_people_on_together_are_not_linked_through_a_guest_who_used_both_networks():
    from wolfrat import mmr_alts as ma
    db = mmr_core.open_db(":memory:")
    _visits(db, "Anna", "home-a", 0, 36000)              # Anna and Carl on together for ten hours
    _visits(db, "Carl", "home-c", 0, 36000)
    _visits(db, "Guest", "home-a", 40000, 41000)         # a guest at Anna's, then at Carl's
    _visits(db, "Guest", "home-c", 50000, 51000)

    links = ma.from_db(db, ma.AltBook(), {"anna": 500, "carl": 500, "guest": 10}, 60000.0)

    assert links.groups == ()
    assert links.of("anna") != links.of("carl")
    assert links.unsure == (("guest", ("anna", "carl")),)


def test_a_default_name_used_at_six_homes_links_nobody():
    from wolfrat import mmr_alts as ma
    db = mmr_core.open_db(":memory:")
    for i in range(6):
        _visits(db, "Reg%d" % i, "home%d" % i, 0, 36000)              # all six on together every night
        _visits(db, "Player", "home%d" % i, 40000 + i * 100, 40050 + i * 100)

    links = ma.from_db(db, ma.AltBook(), {}, 60000.0)

    assert links.groups == ()
    assert [name for name, _heads in links.unsure] == ["player"]


def test_a_real_alt_on_one_network_is_still_linked():
    from wolfrat import mmr_alts as ma
    db = mmr_core.open_db(":memory:")
    _visits(db, "Main", "home", 0, 1000)
    _visits(db, "Alt", "home", 2000, 3000)
    _visits(db, "Rival", "elsewhere", 0, 3000)

    links = ma.from_db(db, ma.AltBook(), {"main": 90, "alt": 5}, 4000.0)

    assert links.of("alt") == "main" and links.unsure == ()


# ---- fault 24 (R8): a new name in a house of two goes to neither ---------------------------------------

def test_a_new_name_from_a_house_of_two_is_linked_to_neither_and_listed():
    from wolfrat import mmr_alts as ma
    auto = [("kevin", "naro"), ("aaron", "kevin"), ("aaron", "naro")]

    links = ma.build({"kevin": 300, "naro": 200}, auto, apart=[("kevin", "naro")])

    assert links.groups == () and links.of("aaron") == "aaron"
    assert links.unsure == (("aaron", ("kevin", "naro")),)
    # the owner's word settles it: linked by hand, it is his
    links = ma.build({"kevin": 300, "naro": 200}, auto, apart=[("kevin", "naro")], manual=[("aaron", "naro")])
    assert links.of("aaron") == "naro" and links.unsure == ()


# ---- fault 57 (R11): the Linked names window keeps the owner's pick across a redraw --------------------

def test_the_linked_names_window_keeps_the_pick_and_lists_the_not_sure_names(qt_app):
    from wolfrat import mmr_alts as ma
    from wolfrat.mmr_alts_dialog import ROLE, LinkedNamesDialog

    class Book:
        def __init__(self):
            self.alts = ma.AltBook()
            self.names = {"elk road": "elk road", "epste1n": "Epste1n", "kevin": "Kevin", "naro": "Naro",
                          "aaron": "Aaron"}
            self.work()

        def work(self):
            self.links = ma.build({"elk road": 50}, [("elk road", "epste1n"), ("kevin", "naro"), ("aaron", "kevin"),
                                                     ("aaron", "naro")], apart=[("kevin", "naro")])
            self.ratings = Ratings.from_duels({("elk road", "kevin"): 5}, main=self.links.main)

    book = Book()
    dialog = LinkedNamesDialog(book)
    top = dialog.tree.topLevelItem(0)
    dialog.tree.setCurrentItem(top.child(1))
    assert dialog.separate_btn.isEnabled()

    book.work()                                              # a round ends: worked out again, a new Links
    dialog.refresh()

    assert dialog.tree.currentItem() is not None
    assert dialog.tree.currentItem().data(0, ROLE)[0] == "epste1n" and dialog.separate_btn.isEnabled()
    assert [dialog.unsure_list.item(i).text() for i in range(dialog.unsure_list.count())] == [
        "Aaron   -   could be Kevin or Naro"]
    dialog.unsure_list.setCurrentRow(0)
    assert dialog.first_combo.currentText() == "Aaron"
    dialog.close()


def test_a_rating_thread_still_finishing_after_a_close_does_not_run_on_beside_the_new_one(tmp_path):
    collector, _lines = collector_for(tmp_path, FakeServer())
    collector._background = True
    release, calls = threading.Event(), []

    def slow(db=None):
        calls.append(threading.current_thread())
        release.wait(5.0)

    collector._work_out = slow
    collector._rate()
    deadline = time.time() + 5.0
    while not calls and time.time() < deadline:
        time.sleep(0.01)
    old = calls[0]
    collector._stop_rater(wait=0.05)                     # closed while the long run goes on
    collector._rate()                                    # opened again: a new rating thread
    release.set()
    old.join(timeout=5.0)
    deadline = time.time() + 5.0
    while len(calls) < 2 and time.time() < deadline:
        time.sleep(0.01)

    assert not old.is_alive()
    assert len(calls) >= 2 and all(c is calls[1] for c in calls[1:])   # the old thread never ran again
    assert calls[1] is not old and calls[1].is_alive()
    collector._close()
    assert not calls[1].is_alive()

def test_a_long_death_loop_logs_one_line_a_minute_with_the_total():
    s = logged_sim()
    s.look([], over=1)
    deaths = 1
    s.look([medic(deaths=deaths)])
    for _ in range(90):                                   # 90 s of the loop, 46 deaths a second
        deaths += 46
        s.look([medic(deaths=deaths)])
    s.look([medic(deaths=deaths)], over=1)

    lines = [line for line in s.lines if 'not counted' in line]
    assert deaths_kept(s) == 1
    assert len(lines) == 2 and lines[-1].endswith('%d left out so far' % (46 * 61))