"""Dale, 2026-12-18: WolfRAT's replies on the phone again, and !reload.

1. From 2.10.45 every WolfRAT line goes through the chat helper when it is
   loaded.  Helper lines never reach the server's chat log, so the phone and
   the Chat tab (which show only what is read back from there) lost every
   WolfRAT reply ('Map not found: trap', 'Added ... to rotation').  A line the
   helper takes for everyone is now added to the chat feed as WolfRAT's own.
2. !reload = the Missions tab's Rescan Maps button, typed.  Off for every
   rank (Admin too) until the owner ticks it.
"""
from types import SimpleNamespace

import pytest

from tests.command_rig import rig, rigs  # noqa: F401  (fixtures)
from wolfrat import app as app_module
from wolfrat import map_rescan, mod_ranks, web_state
from wolfrat.app import MainWindow, MissionsTab
from wolfrat.protocol import ServerManager


# ---- 1. helper lines in the chat feed ------------------------------------------------

def test_a_helper_line_goes_into_the_chat_feed_as_wolfrats_own():
    manager = ServerManager()
    handed = []
    manager.set_callbacks(on_chat=lambda new: handed.append(list(new)))
    message = manager.add_own_line("<c00ffff>Map not found: trap")
    assert message["text"] == "Map not found: trap"          # no colour codes on the phone
    assert message["raw"] == "<c00ffff>Map not found: trap"
    assert message["own"] is True and message["speaker"] is None
    assert manager.chat_messages[-1] is message
    assert handed == [[message]]
    # the phone draws it as a WolfRAT line, never as a player's
    row = web_state.chat_rows(manager.chat_messages)[-1]
    assert (row["kind"], row["name"]) == ("wolfrat", None)


def test_ids_keep_going_up_and_an_empty_line_is_not_added():
    manager = ServerManager()
    first = manager.add_own_line("Added TK - Typhoon Alley Outpost to rotation")
    assert manager.add_own_line("<c00ffff>   ") is None
    assert manager.add_own_line("") is None
    second = manager.add_own_line("Removed TK - Typhoon Alley Outpost from rotation")
    assert second["id"] > first["id"]
    assert [m["text"] for m in manager.chat_messages] == [
        "Added TK - Typhoon Alley Outpost to rotation",
        "Removed TK - Typhoon Alley Outpost from rotation",
    ]


def _window(taken, add_own_line=None):
    added = []
    queued = []

    def queue_line(name, text, tone=None, everyone=False):
        queued.append((name, text, tone, everyone))
        return taken

    window = SimpleNamespace(
        rank_tone=SimpleNamespace(queue_line=queue_line),
        server=SimpleNamespace(add_own_line=add_own_line or added.append),
        private_problem="",
    )
    window._feed_own_line = lambda text: MainWindow._feed_own_line(window, text)
    return window, added, queued


def test_there_is_one_method_of_each_name():
    """A second def of the same name in MainWindow silently replaces the first
    (the first try at this fix did exactly that to the existing _helper_line)."""
    import inspect
    import re
    source = inspect.getsource(MainWindow)
    for name in ("_route_line", "_feed_own_line", "_helper_line"):
        assert len(re.findall(rf"^    def {name}\(", source, re.MULTILINE)) == 1, name


def test_the_helper_route_adds_a_line_to_everyone_it_took():
    window, added, queued = _window(True)
    assert MainWindow._route_line(window, "Ham", "<c00ffff>Added X to rotation", True) is True
    assert queued == [("Ham", "<c00ffff>Added X to rotation", -1, True)]
    assert added == ["<c00ffff>Added X to rotation"]


def test_not_added_when_the_helper_did_not_take_it_or_it_was_private():
    window, added, _ = _window(False)
    assert MainWindow._route_line(window, "Ham", "hello all", True) is False
    assert added == []                    # say_public sends it the admin way instead
    window, added, _ = _window(True)
    assert MainWindow._route_line(window, "Ham", "just for Ham", False) is True
    assert added == []                    # a private line is not public chat


def test_a_failing_feed_never_costs_the_line():
    def boom(_text):
        raise RuntimeError("feed broken")
    window, _, _ = _window(True, add_own_line=boom)
    assert MainWindow._route_line(window, "Ham", "Added X", True) is True


def test_balance_lines_to_everyone_are_fed_too_private_ones_not():
    """The existing _helper_line (auto balance, private lines) feeds a line to everyone."""
    from wolfrat import chat_out
    window, added, queued = _window(True)
    assert MainWindow._helper_line(window, "Ham", "Teams balanced", chat_out.BALANCE,
                                   everyone=True, exempt=True) is True
    assert len(added) == 1 and "Teams balanced" in added[0]
    assert MainWindow._helper_line(window, "Ham", "You were moved", chat_out.BALANCE,
                                   everyone=False, exempt=True) is True
    assert len(added) == 1 and len(queued) == 2


# ---- 2. !reload: the chat lines -----------------------------------------------------

def test_reload_chat_lines():
    assert map_rescan.Result(new_count=40).chat_line() == "Map list reloaded: no new maps"
    one = map_rescan.Result(new_count=41, added=["TD-TrapParty.bms"], added_total=1)
    assert one.chat_line() == "Map list reloaded: 1 new (TD-TrapParty.bms)"
    many = map_rescan.Result(added=["a.bms", "b.bms", "c.bms", "d.bms", "e.bms"], added_total=7,
                             removed_total=2)
    assert many.chat_line() == "Map list reloaded: 7 new (a.bms, b.bms, c.bms +4 more), 2 gone"
    long_name = map_rescan.Result(too_long=["X" * 40 + ".bms"])
    assert "DO NOT ADD" in long_name.chat_line()
    assert map_rescan.failed_chat_line("helper said no") == "Map reload failed: helper said no"
    assert len(map_rescan.failed_chat_line("x " * 200)) < 100


# ---- 2. !reload: off by default, runs when ticked -------------------------------------

def test_reload_is_off_for_every_rank_out_of_the_box():
    assert mod_ranks.permission_for("!reload") == "reload"
    assert "reload" not in mod_ranks.DEFAULT_ADMIN
    assert "reload" not in mod_ranks.DEFAULT_MODERATOR
    assert "reload" not in mod_ranks.LEGACY_ADMIN
    roster = mod_ranks.ModRoster()
    roster.add_member("Dale", mod_ranks.ADMIN)
    assert not roster.allows("dale", "!reload")


def _wire_reload(rig):
    rig.starts = []

    def start(say):
        rig.starts.append(say)
        say("Map list reloaded: 1 new (TD-TrapParty.bms)")
        return None
    rig.tab.reload_maps = start


def test_an_admin_without_the_tick_cannot_reload(rig):
    _wire_reload(rig)
    rig.game("Dale", "!reload")
    assert rig.starts == []
    assert "not allowed" in rig.last_log()


def test_an_admin_with_the_tick_reloads_and_hears_the_result(rig):
    _wire_reload(rig)
    rig.tab.roster.set_permission(mod_ranks.ADMIN, "reload", True)
    rig.game("Dale", "!reload")
    assert len(rig.starts) == 1
    assert rig.server.chat == ["Map list reloaded: 1 new (TD-TrapParty.bms)"]
    assert "reloaded the map list" in rig.last_log()


def test_a_reason_it_cannot_start_is_said(rig):
    rig.tab.reload_maps = lambda say: "The map list is already being reloaded."
    rig.tab.roster.set_permission(mod_ranks.ADMIN, "reload", True)
    rig.game("Dale", "!reload")
    assert rig.server.chat == ["The map list is already being reloaded."]
    # on the phone the reason goes back to the phone, not into game chat
    outcome = rig.phone("!reload")
    assert outcome["ok"] is False and "already being reloaded" in outcome["error"]
    assert rig.server.chat == []


def test_no_missions_page_means_not_available(rig):
    rig.tab.reload_maps = None
    outcome = rig.phone("!reload")
    assert outcome["ok"] is False and "not available" in outcome["error"]


# ---- 2. !reload: the Missions tab side ----------------------------------------------

def _missions(running=False, busy=None, started=True):
    calls = []
    tab = SimpleNamespace(
        _rescan_running=running,
        _feed_busy_text=lambda: busy,
        _start_rescan=lambda say=None: calls.append(say) or started,
    )
    return tab, calls


def test_rescan_from_chat_starts_the_same_rescan_as_the_button():
    tab, calls = _missions()
    say = object()
    assert MissionsTab.rescan_from_chat(tab, say) is None
    assert calls == [say]


@pytest.mark.parametrize("running,busy,started,words", [
    (True, None, True, "already being reloaded"),
    (False, "WolfRAT is still putting maps on the server", True, "still being loaded"),
    (False, None, False, "server's own PC"),
])
def test_rescan_from_chat_says_why_it_did_not_start(running, busy, started, words):
    tab, calls = _missions(running, busy, started)
    reason = MissionsTab.rescan_from_chat(tab, lambda line: None)
    assert words in reason and len(reason) <= 59           # fits one stock chat line
    assert len(calls) == (0 if running or busy else 1)      # tried only when free


def test_a_typed_reload_gets_the_result_and_no_message_box(monkeypatch):
    refreshed, said, logged = [], [], []
    monkeypatch.setattr(app_module, "when_connected",
                        lambda server, call, *rest: refreshed.append(call))
    boxes = []
    monkeypatch.setattr(app_module.QMessageBox, "warning", lambda *a, **k: boxes.append(a))
    server = SimpleNamespace(_log=logged.append, refresh_available_maps=object(),
                             refresh_missions=object())
    tab = SimpleNamespace(_rescan_running=True, _rescan_reply=said.append, server=server,
                          rescan_btn=SimpleNamespace(setEnabled=lambda on: None))
    result = map_rescan.Result(new_count=41, added=["TD-TrapParty.bms"], added_total=1,
                               too_long=["Y" * 40 + ".bms"])
    MissionsTab._rescan_finished(tab, result)
    assert said == [result.chat_line()]
    assert refreshed == [server.refresh_available_maps, server.refresh_missions]
    assert logged == [result.line()] and boxes == []
    assert tab._rescan_running is False and tab._rescan_reply is None
    # a failure is said too
    tab._rescan_reply = said.append
    MissionsTab._rescan_finished(tab, "Rescan failed: the helper did not answer")
    assert said[-1] == "Map reload failed: Rescan failed: the helper did not answer"
