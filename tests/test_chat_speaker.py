"""Who said a chat line, and each line acted on once (review 2026-12-15,
patterns 11 and 7).

The speaker is the longest name of a player on the server that the line
starts with (then a colon), never "whatever is before the colon"; a line that
starts with two spaces is the wrapped tail of the line before it; the server
manager hands every listener each new line once.  These tests drive the real
ServerManager._apply_chat with the chat windows the server really sends.
"""
import json
import os
import sys
import tempfile

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from wolfrat import app as app_module  # noqa: E402
from wolfrat import chat_speaker as cs  # noqa: E402
from wolfrat import manual_mode  # noqa: E402
from wolfrat.admin_commands import GameSettings  # noqa: E402
from wolfrat.app import DesktopRuntime, MissionsStore, ModsTab  # noqa: E402
from wolfrat.mod_ranks import ADMIN  # noqa: E402
from wolfrat.protocol import ServerManager  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv[:1])


@pytest.fixture(autouse=True)
def _full_mode():
    manual_mode.state.reset()
    yield
    manual_mode.state.reset()


# ---- the rule ------------------------------------------------------------------

NAMES = ["Dale", "Ham", "Griefer"]


def test_speaker_is_a_name_on_the_server():
    assert cs.split_speaker("Dale: !next", NAMES) == ("Dale", "!next")
    assert cs.split_speaker("Ham:hello", NAMES) == ("Ham", "hello")
    assert cs.split_speaker("[ADMIN] Next map: X", NAMES) == (None, "[ADMIN] Next map: X")


def test_a_name_nobody_has_is_nobody():
    # 13-map-voting fault 1: 'a: !1', 'b: !1' were three voters
    assert cs.split_speaker("a: !1", NAMES)[0] is None
    assert cs.split_speaker("Nobody-Here: !1", NAMES)[0] is None
    # and a stranger's prefix in front of a real name is not the real name
    assert cs.split_speaker("Griefer: a: !2", NAMES) == ("Griefer", "a: !2")


def test_case_counts_a_stranger_called_dale_lower_case_is_not_dale():
    assert cs.split_speaker("dale: !next", NAMES)[0] is None
    assert cs.split_speaker("dale: !next", NAMES + ["dale"])[0] == "dale"


def test_longest_name_wins_a_colon_inside_a_name():
    # 11-mods 3.3: a player called 'Dale: !kick Ham x' saying hello
    names = NAMES + ["Dale: !kick Ham x"]
    assert cs.split_speaker("Dale: !kick Ham x: hello", names) == ("Dale: !kick Ham x", "hello")


def test_a_departed_longer_name_is_not_read_as_the_shorter_one():
    speaker, _ = cs.split_speaker("Dale: !kick Ham x: hello", NAMES, candidates=["Dale: !kick Ham x"])
    assert speaker is None


def test_wrapped_tail_has_no_speaker_of_its_own():
    # 11-mods 3.2: '  Dale: !next' is the end of Griefer's long line
    assert cs.split_speaker("  Dale: !next", NAMES)[0] is None
    assert cs.is_continuation("  Dale: !next")


def test_accented_names_are_compared_exactly():
    # review-1215 verify N-B3: both the admin port and memory read Latin-1
    # (pattern 10), so a look-alike is a different player.
    assert cs.split_speaker("José: !stats", ["José"]) == ("José", "!stats")
    assert cs.split_speaker("Josè: !kick Ham x", ["José", "Ham"])[0] is None
    assert cs.split_speaker("Jos?: !kick Ham x", ["José", "Ham"])[0] is None
    assert cs.split_speaker("José: hi", ["Jos?", "Ham"])[0] is None
    # both on the server: each line is its own speaker's
    players = ["José", "Ham", "Josè"]
    assert cs.split_speaker("Josè: !kick Ham x", players) == ("Josè", "!kick Ham x")
    assert cs.split_speaker("José: !kick Ham x", players) == ("José", "!kick Ham x")


# ---- the server manager ---------------------------------------------------------

def manager_with(players, *, prime=True):
    manager = ServerManager()
    manager.players = [{"name": name, "id": str(i)} for i, name in enumerate(players, 3)]
    handed = []
    manager.set_callbacks(on_chat=lambda new: handed.append(list(new)))
    if prime:
        manager._apply_chat(())          # connected, chat empty
    return manager, handed


def new_texts(handed):
    return [m["text"] for batch in handed for m in batch]


def test_first_window_after_starting_is_kept_but_never_acted_on():
    manager, handed = manager_with(NAMES, prime=False)
    manager._apply_chat(("Dale: !next", "Ham: old"))
    assert new_texts(handed) == []
    assert [m["text"] for m in manager.chat_messages] == ["Dale: !next", "Ham: old"]
    assert manager.chat_messages[0]["speaker"] == "Dale"
    manager._apply_chat(("Dale: !next", "Ham: old", "Ham: new"))
    assert new_texts(handed) == ["Ham: new"]


def test_each_line_is_handed_on_once_with_ids_that_only_go_up():
    manager, handed = manager_with(NAMES)
    window = ()
    for i in range(60):                                  # the 40-line window fills and shifts
        window = (window + (f"Ham: {i}",))[-40:]
        manager._apply_chat(window)
        manager._apply_chat(window)                      # heartbeat: same window again
    got = [m for batch in handed for m in batch]
    assert [m["text"] for m in got] == [f"Ham: {i}" for i in range(60)]
    ids = [m["id"] for m in got]
    assert ids == sorted(ids) and len(set(ids)) == 60


def test_reconnect_to_the_same_server_answers_the_first_lines_of_the_new_map():
    """08-chat-bot 3.17: the first read after a map change used to be thrown away."""
    manager, handed = manager_with(NAMES)
    manager._chat_connected_to("10.0.0.1", 4010)
    manager._apply_chat(("Ham: old",))                   # first window on this server: old chat
    manager._apply_chat(("Ham: old", "Ham: before"))
    manager._chat_connected_to("10.0.0.1", 4010)         # map change: the link drops and comes back
    manager._apply_chat(("Dale: !stats",))               # the server cleared its chat on the new map
    assert new_texts(handed) == ["Ham: before", "Dale: !stats"]


class _FakeTime:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        import time
        return getattr(time, name)


def test_a_reconnect_after_a_long_outage_does_not_run_what_was_typed_meanwhile(monkeypatch):
    """review-1215 verify N-S4: a map change keeps the overlap (above), a
    ten-minute outage does not."""
    from wolfrat import protocol
    clock = _FakeTime()
    monkeypatch.setattr(protocol, "_time", clock)
    manager, handed = manager_with(NAMES, prime=False)
    manager._chat_connected_to("10.0.0.1", 4010)
    manager._apply_chat(("Ham: old",))
    manager._apply_chat(("Ham: old", "Ham: here"))
    clock.now += 600
    manager._chat_connected_to("10.0.0.1", 4010)
    manager._apply_chat(("Ham: old", "Ham: here", "Dale: !kick Griefer"))
    assert new_texts(handed) == ["Ham: here"]
    manager._apply_chat(("Ham: old", "Ham: here", "Dale: !kick Griefer", "Dale: !stats"))
    assert new_texts(handed) == ["Ham: here", "Dale: !stats"]


def test_a_short_map_change_still_answers_what_was_typed(monkeypatch):
    from wolfrat import protocol
    clock = _FakeTime()
    monkeypatch.setattr(protocol, "_time", clock)
    manager, handed = manager_with(NAMES, prime=False)
    manager._chat_connected_to("10.0.0.1", 4010)
    manager._apply_chat(("Ham: old",))
    clock.now += 30                                      # JO loading the next map
    manager._chat_connected_to("10.0.0.1", 4010)
    manager._apply_chat(("Dale: !stats",))
    assert new_texts(handed) == ["Dale: !stats"]


def test_every_wrapped_piece_joins_the_head():
    """review-1215 verify N-S6: the third piece used to join the second."""
    manager, handed = manager_with(NAMES)
    manager._apply_chat(("Griefer: aaa bbb", "  ccc ddd", "  eee BADWORD"))
    messages = [m for batch in handed for m in batch]
    assert messages[0]["speaker"] == "Griefer"
    assert messages[0]["said"] == "aaa bbb ccc ddd eee BADWORD"
    assert [m.get("continued") for m in messages[1:]] == [True, True]


def test_an_older_window_after_a_newer_one_replays_nothing():
    """review-1215 verify N-S13: the memory / CHAT GET hand-over can apply an
    older window after a newer one; it used to hand out all 40 lines again."""
    manager, handed = manager_with(NAMES)
    chat = [f"Ham: line {i}" for i in range(44)] + ["Dale: !kick Griefer", "Ham: after"]
    manager._apply_chat(tuple(chat[0:40]))
    manager._apply_chat(tuple(chat[5:45]))
    before = new_texts(handed)
    assert before[-1] == "Dale: !kick Griefer"
    manager._apply_chat(tuple(chat[0:40]))               # the older read, applied late
    assert new_texts(handed) == before
    manager._apply_chat(tuple(chat[6:46]))
    assert new_texts(handed) == before + ["Ham: after"]


def test_after_a_map_change_a_line_said_before_is_still_new():
    """The N-S13 check must not eat a short new window of repeated lines once
    the server's chat starts again on a new map."""
    manager, handed = manager_with(NAMES, prime=False)
    manager._chat_connected_to("10.0.0.1", 4010)
    manager._apply_chat(("Ham: !1", "Dale: hi"))
    manager._apply_chat(("Ham: !1", "Dale: hi", "Griefer: x"))
    manager._chat_connected_to("10.0.0.1", 4010)          # map change
    manager._apply_chat(("Ham: !1",))
    assert new_texts(handed) == ["Griefer: x", "Ham: !1"]


def test_a_colon_further_in_than_any_name_holds_nothing():
    """verify C7: a name is at most 31 characters."""
    assert cs.looks_spoken("x" * 31 + ": hi")
    assert not cs.looks_spoken("The next map starts in 10 seconds, see you there: GL")


def test_chat_bot_acts_on_the_exact_speaker_only(qtbot, tmp_path, monkeypatch):
    """review-1215 verify N-S7: 'dale' swearing never gets 'Dale' warned, and
    while two names differ only by case nobody is."""
    from wolfrat.app import ChatBotTab
    targets = []
    monkeypatch.setattr(app_module, "submit_admin",
                        lambda owner, op, *a, **k: targets.append(op()))

    class BotServer:
        def __init__(self):
            self.players = [{"name": n, "id": i, "team": 1, "revision": 7} for i, n in
                            enumerate(("Dale", "dale", "Ham"), 3)]
            self.missions, self.mission_entries, self.chat_messages = [], [], []

        def warn_player(self, player, message=""):
            return player.name

        def punt_player(self, player, message=""):
            return player.name

        def __getattr__(self, name):
            return lambda *a, **k: None

    server = BotServer()
    tab = ChatBotTab(server, DesktopRuntime.isolated(tmp_path))
    qtbot.addWidget(tab)
    tab.bad_words = {"badword": "Warn"}
    tab.update_chat([])
    tab.update_chat([{"id": 1, "text": "dale: badword", "speaker": "dale", "said": "badword"}])
    assert targets == []                             # two names alike: nobody
    server.players = server.players[1:]               # 'Dale' left
    tab.update_chat([{"id": 2, "text": "dale: badword", "speaker": "dale", "said": "badword"}])
    assert targets == ["dale"]
    assert app_module.speaker_is({"name": "Ham"}, "Ham", [{"name": "Ham"}])
    assert not app_module.speaker_is({"name": "Ham"}, "ham", [{"name": "Ham"}])


def test_connecting_to_another_server_starts_over():
    manager, handed = manager_with(NAMES)
    manager._chat_connected_to("10.0.0.1", 4010)
    manager._apply_chat(())
    manager._apply_chat(("Ham: here",))
    manager._chat_connected_to("10.0.0.2", 4010)
    manager._apply_chat(("Dale: !next old on the other server",))
    assert new_texts(handed) == ["Ham: here"]


def test_wrapped_tail_is_joined_to_its_line_and_is_never_a_speaker():
    manager, handed = manager_with(NAMES)
    manager._apply_chat(("Griefer: " + "W" * 50, "  Dale: !next"))
    head, tail = handed[-1]
    assert head["speaker"] == "Griefer" and head["said"].endswith("Dale: !next")
    assert tail["continued"] and tail["speaker"] is None and tail["continues"] == "Griefer"
    assert cs.speaker_of(tail) is None


def test_own_line_wrapped_tail_is_own_too():
    manager, handed = manager_with(NAMES)
    manager._remember_own_chat(("Welcome to the server everyone",))
    manager._apply_chat(("Welcome to the server everyone", "  Dale: !next"))
    assert [bool(m.get("own")) for m in handed[-1]] == [True, True]


def test_unknown_name_waits_for_the_next_player_list_and_keeps_order():
    manager, handed = manager_with(NAMES)
    manager._apply_chat(("Newbie: !stats", "Ham: hi"))
    assert new_texts(handed) == []                        # held, and Ham's line waits behind it
    manager.players = manager.players + [{"name": "Newbie", "id": "9"}]
    manager._chat_players_changed()                       # the player list was read
    got = handed[-1]
    assert [(m["text"], m["speaker"]) for m in got] == [("Newbie: !stats", "Newbie"), ("Ham: hi", "Ham")]


def test_colon_name_joiner_is_not_read_as_the_shorter_name_before_his_list():
    """11-mods 3.3, the joiner who speaks before the player list holds him."""
    manager, handed = manager_with(NAMES)
    manager._apply_chat(("Dale: !kick Ham x: hello",))
    assert new_texts(handed) == []                        # words with a colon: wait for the list
    manager.players = manager.players + [{"name": "Dale: !kick Ham x", "id": "9"}]
    manager._chat_players_changed()
    assert [(m["speaker"], m["said"]) for m in handed[-1]] == [("Dale: !kick Ham x", "hello")]


def test_a_plain_line_from_a_listed_player_is_not_held():
    manager, handed = manager_with(NAMES)
    manager._apply_chat(("Dale: !next",))
    assert new_texts(handed) == ["Dale: !next"]


def test_unknown_name_after_a_fresh_player_list_is_nobody():
    manager, handed = manager_with(NAMES)
    manager._apply_chat(("a: !1",))
    manager._chat_players_changed()
    assert [(m["text"], m["speaker"]) for m in handed[-1]] == [("a: !1", None)]


def test_held_line_is_let_go_after_the_hold_time():
    manager, handed = manager_with(NAMES)
    manager.CHAT_HOLD_SECONDS = 0.0
    manager._apply_chat(("a: !1",))
    assert [(m["text"], m["speaker"]) for m in handed[-1]] == [("a: !1", None)]


def test_console_lines_without_a_colon_are_never_held():
    manager, handed = manager_with(NAMES)
    manager._apply_chat(("[ADMIN] Welcome Ham",))
    assert new_texts(handed) == ["[ADMIN] Welcome Ham"]


def test_raw_callback_gets_new_non_own_lines_only():
    manager, _ = manager_with(NAMES)
    raw = []
    manager.set_raw_chat_callback(raw.append)
    manager._apply_chat(("Ham: !1",))
    manager._apply_chat(("Ham: !1",))
    manager._apply_chat(("Ham: !1", "Dale: !2"))
    assert raw == ["Ham: !1", "Dale: !2"]


# ---- the Mods tab on the real chat path --------------------------------------------

class ModsServer(ServerManager):
    def __init__(self):
        super().__init__()
        self.players = [
            {"name": n, "id": str(i), "team": 1, "revision": 7}
            for i, n in enumerate(("Ham", "Dale", "Griefer"), 3)
        ]
        self.missions, self.mission_entries_ = [], []

    def _log(self, msg):
        pass

    def send_chat(self, msg):
        pass


@pytest.fixture
def mods(tmp_path):
    rt = DesktopRuntime.isolated(tmp_path)
    with open(rt.path("wolfrat_mods.json"), "w") as f:
        json.dump({"mods": ["Dale"], "mod_ranks": {"Dale": ADMIN}}, f)
    server = ModsServer()
    tab = ModsTab(server, MissionsStore(rt), rt)
    actions = []
    tab._send_mod_chat = lambda msg, ctx="": None
    tab._submit_mod_action = lambda op, **kw: actions.append(kw["context"])
    server.set_callbacks(on_chat=tab.update_chat)
    server._apply_chat(())
    yield server, tab, actions
    tab.deleteLater()


def test_real_moderator_still_works(mods):
    server, tab, actions = mods
    server._apply_chat(("Dale: !kick Griefer",))
    assert actions == ["Kick Griefer"]


def test_wrapped_tail_cannot_speak_as_the_moderator(mods):
    """11-mods 3.2 (probes A2 / A3)."""
    server, tab, actions = mods
    server._apply_chat(("Griefer: " + "W" * 50, "  Dale: !kick Ham"))
    assert actions == []


def test_colon_in_a_name_cannot_carry_a_command(mods):
    """11-mods 3.3 (probe A4)."""
    server, tab, actions = mods
    server.players.append({"name": "Dale: !kick Ham x", "id": "9", "team": 1, "revision": 7})
    server._apply_chat(("Dale: !kick Ham x: hello",))
    assert actions == []


def test_a_line_is_never_run_twice(mods):
    server, tab, actions = mods
    server._apply_chat(("Dale: !kick Griefer",))
    for _ in range(3):
        server._apply_chat(("Dale: !kick Griefer",))
    assert actions == ["Kick Griefer"]


def test_mod_commands_pause_while_two_players_share_the_moderators_name(mods):
    """11-mods 3.1 / probe A5: a second 'Dale' joins; nobody can tell which typed."""
    server, tab, actions = mods
    server.players.append({"name": "dale", "id": "9", "team": 1, "revision": 7})
    server._chat_players_changed()
    server._apply_chat(("Dale: !kick Griefer", "dale: !next"))
    assert actions == []
    assert any("2 players called Dale" in tab.mod_log.item(i).text()
               for i in range(tab.mod_log.count()))
    server.players.pop()                                 # the stranger leaves
    server._chat_players_changed()
    server._apply_chat(("Dale: !kick Griefer", "dale: !next", "Dale: !kick Griefer"))
    assert actions == ["Kick Griefer"]


def test_bare_lines_use_the_same_rule(mods):
    """A caller holding a bare line (no speaker) gets the same check."""
    server, tab, actions = mods
    tab._check_mod_command("  Dale: !kick Ham")
    tab._check_mod_command("Nobody: !kick Ham")
    assert actions == []
    tab._check_mod_command("Dale: !kick Ham")
    assert actions == ["Kick Ham"]


# ---- the Map Voting tab on the real chat path -----------------------------------------

class VoteServer(ServerManager):
    def __init__(self):
        super().__init__()
        self.players = [{"id": str(i), "name": n} for i, n in enumerate(("Griefer", "Alice", "Bob"), 3)]
        self.game_settings = GameSettings({})


class Missions:
    _rotation_maps = ["TD-A.bms", "TD-B.bms", "TD-C.bms"]

    def _find_display_name(self, f):
        return f

    def _mission_entry_at(self, i):
        return None


@pytest.fixture
def voting(monkeypatch):
    monkeypatch.setattr(app_module, "wire_log", lambda *_: None)
    server = VoteServer()
    tab = app_module.MapVotingTab(server, Missions(), DesktopRuntime.production(tempfile.mkdtemp()))
    tab._tick_timer.stop()
    server.set_callbacks(on_chat=tab.on_chat)
    server._apply_chat(())
    yield server, tab
    tab.deleteLater()


def open_vote(tab):
    tab._vote_active = True
    tab._map_choices = [(None, f) for f in Missions._rotation_maps]
    tab._votes = {}


def test_one_player_cannot_vote_as_many(voting):
    """13-map-voting fault 1 (P1, P4, P19)."""
    server, tab = voting
    open_vote(tab)
    server._apply_chat(("Griefer: a: !2", "Griefer: b: !2", "Nobody-Here: !2",
                        "Alice: " + "W" * 50, "  Bob: !3"))
    server._chat_players_changed()
    assert tab._votes == {}
    server._apply_chat(("Griefer: a: !2", "Griefer: b: !2", "Nobody-Here: !2",
                        "Alice: " + "W" * 50, "  Bob: !3", "Griefer: !2", "Griefer: !1"))
    assert tab._votes == {"griefer": 2}


def test_a_players_wrapped_tail_does_not_stop_this_wolfrats_map_vote(voting):
    """review-1215 verify N-S5: only an unnamed line of its own counts as
    another WolfRAT's 'Map Voting Started!'."""
    server, tab = voting
    assert tab._vote_stage == "idle"
    server._apply_chat(("Griefer: " + "x" * 48, "  Map Voting Started! lol"))
    assert tab._vote_stage == "idle"
    server._apply_chat(("Griefer: " + "x" * 48, "  Map Voting Started! lol",
                        "Map Voting Started! Type !1 - !3"))
    assert tab._vote_stage == "done"                 # the real line still counts


def test_votes_typed_before_the_vote_do_not_count(voting):
    """13-map-voting fault 2 (P2): Bob's !1 from before, then his real !3."""
    server, tab = voting
    server._apply_chat(("Bob: !1",))
    open_vote(tab)
    server._apply_chat(("Bob: !1",))                  # the same window again
    assert tab._votes == {}
    server._apply_chat(("Bob: !1", "Bob: !3"))
    assert tab._votes == {"bob": 3}


def test_a_second_vote_starts_empty(voting):
    """13-map-voting fault 2 (P2b)."""
    server, tab = voting
    open_vote(tab)
    server._apply_chat(("Alice: !2", "Bob: !2"))
    assert tab._votes == {"alice": 2, "bob": 2}
    open_vote(tab)                                    # !startvote / Start Vote Now again
    server._apply_chat(("Alice: !2", "Bob: !2"))      # the old lines are still in the window
    assert tab._votes == {}


# ---- auto-balance volunteers and the Bans history on the real chat path ---------------

def test_an_old_volunteer_line_is_never_counted_again(tmp_path):
    """04-players fault 27: after ~2,500 lines an old !1 came back as new."""
    from tests.test_auto_balance import Rig as BalanceRig, roster
    from wolfrat import auto_balance as ab
    rig = BalanceRig(tmp_path)
    rig.choose(ab.MODE_WOLFRAT)
    players = roster(6, 4)
    manager = ServerManager()
    manager.players = players
    manager.set_callbacks(on_chat=rig.panel.on_chat)
    manager._apply_chat(())
    manager._apply_chat(("Blue2: !1",))                    # typed long before any warning
    rig.poll(players)
    rig.poll(players, ab.SETTLE_SECONDS)                    # the warning starts
    for _ in range(3):
        manager._apply_chat(("Blue2: !1",))                # still in the server's window
    assert not any("volunteered" in line for line in rig.said)
    manager._apply_chat(("Blue2: !1", "Blue4: !1", "Blue3: " + "W" * 40, "  Blue5: !1"))
    assert [line for line in rig.said if "volunteered" in line] == ["Blue4 volunteered to join Rebels"]


def test_bans_history_records_each_line_once_under_the_real_speaker(tmp_path):
    """12-bans 3.16: the same window polled again recorded old lines again."""
    from tests.test_bans_tab import Rig as BansRig
    rig = BansRig(tmp_path)
    rig.poll(("Troll", "5.6.7.8"), ("Ham", "1.2.3.4"))
    manager = ServerManager()
    manager.players = [{"id": "1", "name": "Troll"}, {"id": "2", "name": "Ham"}]
    manager.set_callbacks(on_chat=rig.tab.on_chat)
    manager._apply_chat(())
    window = ("Troll: u all suck", "Troll: " + "W" * 40, "  Ham: wrapped tail")
    for _ in range(5):
        manager._apply_chat(window)
    troll = [text for _when, text in rig.tab.history.get("Troll").chat]
    assert troll == ["u all suck", "W" * 40 + " Ham: wrapped tail"]
    assert list(rig.tab.history.get("Ham").chat) == []
