"""Linked names (mmr_alts.py, Dale 2026-12-11): names from the same network are one player, by
themselves; the owner can separate two people who share a network, and link an alt by hand."""

import json
import os
import sys

import pytest

from wolfrat import mmr_alts as ma
from wolfrat import mmr_collector as mc
from wolfrat import mmr_core, mmr_rating as mr
from wolfrat.mmr_alts import AltBook, build
from wolfrat.mmr_rating import Ratings

W = {"elk road": 3996, "epste1n": 152, "rr": 114, "a-99": 2303, "andr3w-99": 670, "solo": 50}


def groups_of(links):
    return {main: [n for n, _why in names] for main, names in links.groups}


# ---- the grouping ------------------------------------------------------------------------------

def test_names_from_one_network_are_one_player_and_the_most_played_name_leads():
    links = build(W, auto=[("epste1n", "elk road"), ("rr", "elk road")])

    assert groups_of(links) == {"elk road": ["elk road", "epste1n", "rr"]}
    assert links.of("Epste1n") == "elk road" and links.of("RR") == "elk road"
    assert links.of("Solo") == "solo" and links.members("solo") == ("solo",)
    assert links.members("rr") == ("elk road", "epste1n", "rr")
    assert all(why == ma.AUTO for _n, why in links.groups[0][1])


def test_a_chain_of_networks_is_still_one_player():
    links = build(W, auto=[("epste1n", "elk road"), ("epste1n", "rr")])      # rr never shared one with elk road

    assert groups_of(links) == {"elk road": ["elk road", "epste1n", "rr"]}


def test_two_names_seen_playing_at_the_same_time_are_never_linked_by_themselves():
    links = build(W, auto=[("a-99", "andr3w-99")], together=[("andr3w-99", "a-99")])

    assert links.groups == () and links.of("andr3w-99") == "andr3w-99"
    assert links.together_seen == (("a-99", "andr3w-99"),)


def test_a_third_name_does_not_bring_two_people_together():
    """Two brothers on one network, and an alt that has shared it with both: the brothers stay
    two people, and the alt, which could be either's, is linked to neither and listed for the
    owner (review-1215 04-players fault 24; it used to go to whoever came first in the alphabet)."""
    links = build(W, auto=[("a-99", "andr3w-99"), ("a-99", "solo"), ("andr3w-99", "solo")],
                  together=[("a-99", "andr3w-99")])

    assert links.groups == ()
    assert links.of("a-99") != links.of("andr3w-99") and links.of("solo") == "solo"
    assert links.unsure == (("solo", ("a-99", "andr3w-99")),)


def test_the_owner_separates_two_people_who_share_a_network():
    auto = [("epste1n", "elk road"), ("rr", "elk road"), ("rr", "epste1n")]
    apart = [("rr", "elk road"), ("rr", "epste1n")]

    links = build(W, auto=auto, apart=apart)

    assert groups_of(links) == {"elk road": ["elk road", "epste1n"]}
    assert links.of("rr") == "rr" and links.apart == (("elk road", "rr"), ("epste1n", "rr"))


def test_separated_names_stay_apart_through_a_chain():
    links = build(W, auto=[("a-99", "solo"), ("andr3w-99", "solo")], apart=[("a-99", "andr3w-99")])

    assert links.of("a-99") != links.of("andr3w-99")


def test_the_owner_links_an_alt_the_network_does_not_show():
    links = build(W, manual=[("Solo", "A-99")])

    assert groups_of(links) == {"a-99": ["a-99", "solo"]}
    assert dict(links.groups[0][1])["solo"] == ma.MANUAL


def test_the_owners_link_beats_seen_together_and_apart_beats_the_link():
    seen = [("a-99", "andr3w-99")]
    assert groups_of(build(W, auto=seen, together=seen, manual=seen)) == {"a-99": ["a-99", "andr3w-99"]}
    assert build(W, auto=seen, manual=seen, apart=seen).groups == ()
    assert build(W, auto=seen, together=seen, manual=seen).together_seen == ()


def test_bigger_groups_come_first():
    links = build(W, auto=[("a-99", "andr3w-99"), ("epste1n", "elk road"), ("rr", "elk road")])

    assert [main for main, _names in links.groups] == ["elk road", "a-99"]


# ---- the owner's word, kept in a file --------------------------------------------------------------

def test_the_book_remembers_and_the_last_word_wins(tmp_path):
    path = str(tmp_path / ma.SETTINGS_FILE)
    book = AltBook(path)
    assert book.snapshot() == (frozenset(), frozenset()) and book.version == 0

    book.separate("Rr", "elk road")
    book.link("Solo", "A-99")
    assert book.version == 2
    assert AltBook(path).snapshot() == (frozenset({("elk road", "rr")}), frozenset({("a-99", "solo")}))

    book.link("elk road", "RR")                           # changed their mind
    apart, together = AltBook(path).snapshot()
    assert apart == frozenset() and together == {("a-99", "solo"), ("elk road", "rr")}

    book.separate("a-99", "solo")
    book.forget("rr", "elk road")
    assert AltBook(path).snapshot() == (frozenset({("a-99", "solo")}), frozenset())
    with open(path, encoding="utf-8") as f:
        saved = json.load(f)
    assert (saved["apart"], saved["together"]) == ([["a-99", "solo"]], [])
    assert [entry[1] for entry in saved["history"]] == [ma.H_APART, ma.H_LINK, ma.H_LINK, ma.H_APART, ma.H_BACK]


def test_a_name_with_itself_and_a_broken_file_do_nothing(tmp_path):
    path = tmp_path / ma.SETTINGS_FILE
    path.write_text("{not json")
    book = AltBook(str(path))
    book.link("Same", "same")
    book.separate("Same", "SAME")

    assert book.snapshot() == (frozenset(), frozenset()) and book.version == 0
    path.write_text(json.dumps({"apart": [["a", "b"], ["x"], "junk", ["c", "c"]], "together": [["a", "b"], ["d", "e"]]}))
    assert AltBook(str(path)).snapshot() == (frozenset({("a", "b")}), frozenset({("d", "e")}))


def test_colour_codes_are_taken_off_a_name_for_showing():
    assert ma.plain("<cFF69B4>Rr</>") == "Rr" and ma.plain("elk road") == "elk road"
    assert ma.plain("<cff00> Rr") == "Rr"


# ---- from the match records ----------------------------------------------------------------------

def records(tmp_path=None):
    return mmr_core.open_db(":memory:" if tmp_path is None else str(tmp_path / mc.DATABASE_FILE))


def seen(db, name, ip, joined, left):
    db.execute("INSERT INTO sessions (name_lower, name, joined, left, ip_hash) VALUES (?,?,?,?,?)",
               (name.lower(), name, joined, left, ip))
    db.execute("INSERT INTO players VALUES (?,?,?,?) ON CONFLICT(name_lower) DO NOTHING", (name.lower(), name, joined, joined))
    db.execute("INSERT INTO player_ips VALUES (?,?,?,?,1) ON CONFLICT(name_lower, ip_hash) DO NOTHING",
               (name.lower(), ip, joined, joined))


def duels(db, killer, victim, n):
    # Kills only count for the MMR inside a round of a game type that counts (game_modes): one TDM round.
    db.execute("INSERT OR IGNORE INTO rounds (id, started, mission, game_type) VALUES (1, 0.0, 'TDM-Test.bms', 65536)")
    db.executemany("INSERT INTO kills (round_id, t, how, killer_lower, victim_lower) VALUES (1, 1.0, 'kill', ?, ?)",
                   [(killer.lower(), victim.lower())] * n)


def test_the_records_give_the_same_network_pairs_and_who_played_together():
    db = records()
    seen(db, "Elk Road", "ip1", 1000, 2000)
    seen(db, "Epste1n", "ip1", 3000, 4000)               # the same network, another day
    seen(db, "A-99", "ip2", 1000, 5000)
    seen(db, "Andr3w-99", "ip2", 1500, 4000)             # the same network, the same time
    seen(db, "Quick", "ip3", 1000, 2000)
    seen(db, "Quick2", "ip3", 1900, 3000)                # 100 s of overlap: a rejoin, not two people
    seen(db, "NoIp", "", 1000, 2000)
    seen(db, "NoIp2", "", 1000, 2000)

    pairs = ma.ip_pairs(db)

    assert pairs == {("elk road", "epste1n"), ("a-99", "andr3w-99"), ("quick", "quick2")}
    assert ma.seen_together(db, pairs, now=9000) == {("a-99", "andr3w-99")}


def test_somebody_still_on_counts_up_to_now():
    db = records()
    seen(db, "One", "ip", 1000, None)
    seen(db, "Two", "ip", 1000, None)

    assert ma.seen_together(db, {("one", "two")}, now=1100) == set()
    assert ma.seen_together(db, {("one", "two")}, now=1000 + ma.TOGETHER_SECONDS) == {("one", "two")}


# ---- one rating for a player's names -----------------------------------------------------------------

def test_linked_names_share_one_rating_and_the_duels_are_added_up():
    raw = {("main", "rival"): 60, ("rival", "main"): 40, ("alt", "rival"): 30, ("rival", "alt"): 20}
    apart_ratings = Ratings.from_duels(raw)
    one = Ratings.from_duels(raw, main={"main": "main", "alt": "main"})

    assert apart_ratings.text("alt") == "NEW" and apart_ratings.duels("alt") == 50
    assert one.duels("alt") == one.duels("Main") == 150
    assert one.text("alt") == one.text("main") != "NEW"
    assert one.value("ALT") == one.value("main") and one.balance("alt") == one.raw("main")
    assert one.linked() == 1 and apart_ratings.linked() == 0
    assert [name for _pts, name, _n in one.table()] == sorted(["main", "rival"], key=lambda n: -one.value(n))


def test_a_brand_new_name_of_a_known_player_is_not_new():
    raw = {("main", "rival"): 300, ("rival", "main"): 100}
    ratings = Ratings.from_duels(raw, main={"main": "main", "fresh account": "main"})

    assert ratings.text("Fresh Account") == ratings.text("main") != "NEW"
    assert ratings.balance("fresh account") == ratings.raw("main") > 1000


def test_a_duel_between_two_names_of_one_player_is_dropped():
    raw = {("main", "alt"): 5, ("alt", "main"): 3, ("main", "rival"): 10}

    assert mr.group_duels(raw, {"main": "main", "alt": "main"}) == {("main", "rival"): 10}
    assert mr.group_duels(raw, None) == raw
    assert mr.duel_counts(raw) == {"main": 18, "alt": 8, "rival": 10}


# ---- the collector ----------------------------------------------------------------------------------

def collector_with_history(tmp_path):
    from tests.test_mmr_collector import FakePlayers, FakeServer
    db = records(tmp_path)
    seen(db, "Main", "home", 1000, 2000)
    seen(db, "Alt", "home", 3000, 4000)
    seen(db, "Rival", "other", 1000, 4000)
    duels(db, "Main", "Rival", 90)
    duels(db, "Rival", "Main", 40)
    duels(db, "Alt", "Rival", 20)
    db.commit()
    db.close()
    lines = []
    collector = mc.MatchCollector(str(tmp_path), log=lines.append, players=FakePlayers(FakeServer()))
    assert collector._open()
    return collector, lines


def test_the_collector_links_by_itself_and_the_owner_can_separate_and_put_back(tmp_path):
    collector, _lines = collector_with_history(tmp_path)
    state = {'next_full': 0.0, 'game': 0}

    assert groups_of(collector.links) == {"main": ["main", "alt"]}
    assert collector.rating_text("Alt") == collector.rating_text("Main") != "NEW"
    assert collector.names["alt"] == "Alt"
    together = collector.ratings

    collector.step(5000.0, state)
    assert collector.ratings is together                              # nothing changed: not worked out again

    collector.alts.separate("alt", "main")
    collector.step(5001.0, state)
    assert collector.links.groups == () and collector.rating_text("Alt") == "NEW"
    assert collector.links.apart == (("alt", "main"),)

    collector.alts.forget("main", "alt")
    collector.step(5002.0, state)
    assert collector.rating_text("Alt") == collector.rating_text("Main") != "NEW"
    collector._close()

    again = mc.MatchCollector(str(tmp_path), players=collector._players)
    again.alts.separate("alt", "main")                                # kept in the file ...
    later = mc.MatchCollector(str(tmp_path), players=collector._players)
    assert later._open()                                              # ... and read when WolfRAT starts
    assert later.links.groups == ()
    later._close()


def test_a_new_name_from_a_known_network_gets_its_players_rating_at_once(tmp_path):
    collector, _lines = collector_with_history(tmp_path)
    state = {'next_full': 0.0, 'game': 0}
    collector.step(5000.0, state)
    before = collector.ratings
    assert collector.rating_text("Brand New") == "NEW"

    seen(collector._db, "Brand New", "home", 5000, None)              # what the tracker writes when a player joins
    collector.step(5001.0, state)

    assert collector.ratings is not before
    assert collector.rating_text("Brand New") == collector.rating_text("Main") != "NEW"
    assert collector.balance_rating("brand new") == collector.balance_rating("main")
    collector._close()


# ---- the window -------------------------------------------------------------------------------------

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication

from wolfrat.mmr_alts_dialog import ROLE, LinkedNamesDialog

_app = QApplication.instance() or QApplication(sys.argv[:1])


class FakeCollector:
    """What the window needs of the collector: names, links, ratings and the book."""

    def __init__(self):
        self.alts = AltBook()
        self.names = {"elk road": "elk road", "epste1n": "Epste1n", "rr": "<cFF69B4>Rr</>",
                      "a-99": "A-99", "andr3w-99": "Andr3w-99", "solo": "Solo"}
        self.raw = {("elk road", "solo"): 80, ("solo", "elk road"): 60, ("epste1n", "solo"): 9, ("rr", "solo"): 4,
                    ("a-99", "solo"): 70, ("solo", "a-99"): 70, ("andr3w-99", "solo"): 5}
        self.auto = [("elk road", "epste1n"), ("elk road", "rr"), ("a-99", "andr3w-99")]
        self.together = [("a-99", "andr3w-99")]
        self.links = self.ratings = None
        self.work()

    def work(self):
        apart, manual = self.alts.snapshot()
        self.links = build(mr.duel_counts(self.raw), self.auto, self.together, apart, manual)
        self.ratings = Ratings.from_duels(self.raw, main=self.links.main)


def rows(dialog):
    out = []
    for i in range(dialog.tree.topLevelItemCount()):
        top = dialog.tree.topLevelItem(i)
        out.append((top.text(0), [top.child(j).text(0) for j in range(top.childCount())]))
    return out


def test_the_window_shows_the_players_with_more_than_one_name():
    collector = FakeCollector()
    dialog = LinkedNamesDialog(collector)

    assert rows(dialog) == [("elk road  (3 names)", ["elk road", "Epste1n", "Rr"])]
    top = dialog.tree.topLevelItem(0)
    assert top.text(2) == "153" and top.text(3) == collector.ratings.text("elk road") != "NEW"
    assert top.child(1).text(1) == "same network"
    assert [dialog.apart_list.item(i).text() for i in range(dialog.apart_list.count())] == [
        "A-99   and   Andr3w-99   -   same network, but they have played at the same time"]
    assert dialog.note_lbl.text() == "1 player with more than one name."
    assert not dialog.separate_btn.isEnabled() and not dialog.join_btn.isEnabled() and not dialog.link_btn.isEnabled()


def test_separating_a_name_and_linking_it_again():
    collector = FakeCollector()
    dialog = LinkedNamesDialog(collector)
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    assert not dialog.separate_btn.isEnabled()                        # a player's row is not a name
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0).child(2))  # Rr
    assert dialog.separate_btn.isEnabled()

    dialog.separate_btn.click()
    assert collector.alts.snapshot()[0] == {("elk road", "rr"), ("epste1n", "rr")}
    assert "Rr is rated on its own" in dialog.note_lbl.text()
    collector.work()                                                  # (the collector's thread does this)
    dialog.refresh()

    assert rows(dialog) == [("elk road  (2 names)", ["elk road", "Epste1n"])]
    texts = [dialog.apart_list.item(i).text() for i in range(dialog.apart_list.count())]
    assert "elk road   and   Rr   -   separated by you" in texts

    dialog.apart_list.setCurrentRow(texts.index("elk road   and   Rr   -   separated by you"))
    dialog.join_btn.click()
    collector.work()
    dialog.refresh()
    assert rows(dialog)[0][1] == ["elk road", "Epste1n", "Rr"]          # with ALL the names again
    assert collector.alts.snapshot()[0] == frozenset()                 # no separation left behind


def test_linking_two_people_seen_together_and_two_typed_names():
    collector = FakeCollector()
    dialog = LinkedNamesDialog(collector)
    dialog.apart_list.setCurrentRow(0)
    dialog.join_btn.click()                                           # the owner knows better: one player, two PCs
    collector.work()
    dialog.refresh()
    assert ("A-99  (2 names)", ["A-99", "Andr3w-99"]) in rows(dialog)
    assert dialog.apart_list.count() == 0

    dialog.first_combo.setEditText("solo")
    assert not dialog.link_btn.isEnabled()
    dialog.second_combo.setEditText("Nobody Known")
    assert not dialog.link_btn.isEnabled()                            # not a name in the records
    dialog.second_combo.setEditText("solo")
    assert not dialog.link_btn.isEnabled()                            # the same name twice
    dialog.second_combo.setEditText("elk road")
    assert dialog.link_btn.isEnabled()
    dialog.link_btn.click()
    collector.work()
    dialog.refresh()

    names = dict(rows(dialog))
    assert any("Solo" in members and "elk road" in members for members in names.values())
    assert dialog.first_combo.currentText() == "" and dialog.second_combo.currentText() == ""


def test_the_window_says_so_when_there_are_no_records():
    collector = FakeCollector()
    collector.links = collector.ratings = None

    dialog = LinkedNamesDialog(collector)

    assert dialog.tree.topLevelItemCount() == 0
    assert dialog.note_lbl.text().startswith("No match records are open on this PC yet")


def test_the_match_records_box_has_the_button_and_counts_the_linked_players(tmp_path):
    from wolfrat.mmr_panel import MatchRecordsPanel
    collector = FakeCollector()
    collector.enabled, collector.status = True, "Collecting: between rounds. 5 rounds kept so far."
    panel = MatchRecordsPanel(str(tmp_path), collector=collector)

    assert panel.links_btn.text() == "Linked names..."
    assert panel.status_lbl.text().endswith("Ratings (MMR): 3 players rated. 1 with linked names.")
