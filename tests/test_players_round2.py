"""review-1215 tabs-players, verify round 2 (`tmp\\wolfrat-fix-2026-12-15\\verify\\players.md`):

1. !kick / !ban: an exact name wins over a loose one; 'Which one' when they disagree.
2. mod_grant._plain folds accents (Rene with Renee + Renee online asks).
3. A banned address behind a name somebody else on the server has: removed when the
   slot numbers are proved to be the list's ids, the owner told when they are not.
4. Clock-jump guard from launch.
5. Manual mode window lists Restore stats and the hub link.
6. Now Playing shows King of the Hill as two teams.
"""

import time

from tests.command_rig import rigs  # noqa: F401  (fixture)
from tests.test_bans_tab import NOW, Rig
from wolfrat import mod_grant
from wolfrat import now_playing as np_
from wolfrat.ban_rules import BanEntry, KIND_IP, KIND_NAME
from wolfrat.jo_players import SlotInfo
from wolfrat.manual_mode_panel import GOES_QUIET


# ---- 1, 2: the name matcher -----------------------------------------------------------------

def _pick(text, names):
    match, used = mod_grant.match_leading_words(text.split(), names)
    return match.name, match.choices, used


def test_a_reason_word_never_makes_another_players_name():
    assert _pick("Bob spam", ["Bob", "BobSpam"])[1] == ("BobSpam", "Bob")
    assert set(_pick("Sniper 1 more teamkill", ["Sniper", "Sniper-1"])[1]) == {"Sniper", "Sniper-1"}
    assert set(_pick("dale afk", ["Dale", "Dale-AFK"])[1]) == {"Dale", "Dale-AFK"}
    assert _pick("Sniper-1 tk", ["Sniper", "Sniper-1"])[:1] == ("Sniper-1",)
    assert _pick("Griefer spamming now", ["Griefer", "Ham"]) == ("Griefer", (), 1)
    assert _pick("Big Mod", ["Big", "Big Mod"]) == ("Big Mod", (), 2)          # all the words: that name
    assert set(_pick("Big Mod spam", ["Big", "Big Mod"])[1]) == {"Big", "Big Mod"}
    assert _pick("sniper 1 tk", ["Sniper-1", "Ham"])[:1] == ("Sniper-1",)    # loose, and nothing exact
    assert _pick("grief", ["Griefer", "Ham"])[0] == "Griefer"


def test_accents_fold_so_a_plain_name_asks_which_one():
    assert mod_grant._plain("Renée") == "renee" and mod_grant._plain("Paweł") == "pawel"
    assert set(_pick("Rene", ["Renée", "Renee"])[1]) == {"Renée", "Renee"}
    assert _pick("Renée", ["Renée", "Renee"])[0] == "Renée"
    assert set(mod_grant.match_name("Rene", ["Renée", "Renee"]).choices) == {"Renée", "Renee"}


def test_on_the_rig_bob_spam_kicks_nobody_and_asks(rigs, monkeypatch):
    rig = rigs()
    monkeypatch.setattr(rig.tab.roster, "allows", lambda *_a: True)
    rig.tab.roster.add_member("Dale", rig.tab.roster.rank_names()[0])
    rig.server.players += [{"name": "Bob", "id": 8, "team": 1, "revision": 7, "ping": "40"},
                           {"name": "BobSpam", "id": 9, "team": 1, "revision": 7, "ping": "40"}]
    rig.game("Dale", "!kick Bob spam")
    assert not [c for c in rig.server.calls if c[0] == "punt_player"]
    assert rig.server.chat and "Which one" in rig.server.chat[-1]
    rig.game("Dale", "!kick Bob")
    punts = [c for c in rig.server.calls if c[0] == "punt_player"]
    assert punts and punts[0][1].name == "Bob"


# ---- 3: a banned address behind a shared name ------------------------------------------------

def test_banned_address_behind_a_shared_name_is_removed_when_slots_are_proved(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.add_value.setText("5.6.7.8"); rig.tab._add_typed()
    rig.poll(("Dale", "1.1.1.1"), ("Ham", "2.2.2.2"), ("Dale", "5.6.7.8"))   # slot = id for everyone
    assert rig.punted_records and [r["id"] for r in rig.punted_records] == ["3"]


def test_unproved_slots_remove_nobody_but_tell_the_owner(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.add_value.setText("5.6.7.8"); rig.tab._add_typed()
    rig.poll(("Dale", "1.1.1.1"), ("Dale", "5.6.7.8"))     # nobody with a name of his own: no proof
    assert rig.punts == []
    assert any("banned address 5.6.7.8" in line and "Dale" in line for line in rig.logged)
    assert "BANNED ADDRESS ON THE SERVER" in rig.tab.status_lbl.text()
    rig.poll(("Dale", "1.1.1.1"), ("Ham", "2.2.2.2"))      # he left: the warning goes
    assert "BANNED ADDRESS" not in rig.tab.status_lbl.text()


def test_slots_that_disagree_with_the_list_are_not_trusted(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.add_value.setText("5.6.7.8"); rig.tab._add_typed()
    rig.now += 5
    rig.reader.slots = [SlotInfo(0, "Host", ""), SlotInfo(1, "Ham", "2.2.2.2"), SlotInfo(2, "Dale", "1.1.1.1"),
                        SlotInfo(3, "Dale", "5.6.7.8")]
    rig.tab.on_players([{"id": str(i), "name": n, "team": "1", "class": "R", "kills": "0", "deaths": "0",
                         "ping": "20"} for i, n in ((7, "Ham"), (2, "Dale"), (3, "Dale"))])   # Ham's id is not his slot
    assert rig.punts == []
    assert any("banned address 5.6.7.8" in line for line in rig.logged)


# ---- 4: clock guard from launch ---------------------------------------------------------------

def test_a_clock_already_ahead_at_start_keeps_timed_bans(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.bans.add(BanEntry(KIND_NAME, "Troll", added_at=NOW, expires_at=NOW + 30 * 86400))
    rig.tab.save()
    rig.now = NOW + 400 * 86400                    # WolfRAT starts with the clock far ahead
    again = rig.build()
    again._housekeeping()                          # the first tick
    assert [e.value for e in again.bans.entries] == ["Troll"]
    rig.now = NOW + 60                             # the clock is put right a little later
    again._housekeeping()
    assert [e.value for e in again.bans.entries] == ["Troll"]


def test_the_start_hold_ends_and_ended_bans_go_as_before(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.bans.add(BanEntry(KIND_IP, "9.9.9.9", added_at=NOW, expires_at=NOW + 10))
    rig.now = NOW + 2 * 86400
    rig.tab._purge_paused_until = time.monotonic() - 1
    rig.tab._clock_seen = (rig.now, time.monotonic())
    rig.tab._housekeeping()
    assert rig.tab.bans.entries == []


# ---- 5: the Manual mode window ----------------------------------------------------------------

def test_manual_mode_window_names_restore_stats_and_the_hub():
    assert "Restore disconnected stats" in GOES_QUIET and "global stats hub" in GOES_QUIET


# ---- 6: King of the Hill on Now Playing -------------------------------------------------------

def _koth(players, hills=()):
    teams = np_.koth_team_scores({}, players, hills)
    return np_.Snapshot(game_type=np_.GAME_KOTH, players=tuple(players), teams=teams, hills=tuple(hills),
                        hill_limit_s=300)


def test_koth_with_two_teams_is_a_team_game_on_now_playing():
    hill = np_.Hill((0, 0, 0), 10.0)
    players = [np_.Player("A", 1, hill_s=40, pos=(0, 0, 0)), np_.Player("B", 1, hill_s=90),
               np_.Player("C", 2, hill_s=120, pos=(1, 1, 0)), np_.Player("D", 2, hill_s=5)]
    snap = _koth(players, [hill])
    assert snap.mode == np_.MODE_HILL_TEAM
    assert (snap.teams[1].hold_s, snap.teams[2].hold_s) == (90, 120)
    assert (snap.teams[1].holders, snap.teams[2].holders) == (1, 1)
    assert "Rebels ahead" in np_.headline(snap)
    assert np_.win_rule(snap).startswith("Joint Ops against Rebels")


def test_koth_with_everybody_on_one_team_stays_every_player_for_himself():
    players = [np_.Player("A", 1, hill_s=40), np_.Player("B", 1, hill_s=90)]
    assert _koth(players).mode == np_.MODE_HILL_SOLO
