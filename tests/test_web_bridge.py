"""The WolfRAT window's side of the phone page (wolfrat/web_bridge.py, 2026-11-23).

Each phone action runs through the desktop's own code on the Qt thread: the
Mods tab's kick/ban/warn path, the Bans tab's list, the Weather tab's
_start, the lag comp panel's own box and list, Manual mode's switch.  Real
tabs are used where the repo already has offscreen rigs for them.
"""

import os
import types
from concurrent.futures import Future

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from wolfrat import lag_comp as lc  # noqa: E402
from wolfrat import manual_mode  # noqa: E402
from wolfrat import web_bridge  # noqa: E402
from wolfrat.admin_commands import MissionEntry, PlayerEntry  # noqa: E402
from wolfrat.admin_session import CommandResult  # noqa: E402
from wolfrat.career import CareerStore, build_ranks  # noqa: E402
from wolfrat.ip_checks import Verdict  # noqa: E402

ALICE = PlayerEntry(server_id=7, name="Alice", team=1, kills=4, ping=120, revision=6)


@pytest.fixture(autouse=True)
def clean_manual_mode():
    manual_mode.state.reset()
    yield
    manual_mode.state.reset()


def _done(operation="ok"):
    future = Future()
    future.set_result(CommandResult(operation=operation, replies=("OK",), accepted=True,
                                    verified=True))
    return future


class FakeServer:
    is_connected = True

    def __init__(self):
        self.calls = []
        self.private = []
        self.ready = True
        self.player_entries = (PlayerEntry(server_id=0, name="Host", team=0), ALICE)
        self.mission_entries = (
            MissionEntry(queue_index=0, filename="AAS_Doslin.bms", is_current=True),
            MissionEntry(queue_index=1, filename="TDM_X.bms", is_next=True),
        )
        self.game_settings = {"servername": "FMJ", "gametime": "12/30"}

    def punt_player(self, player, message=""):
        self.calls.append(("punt", player, message))
        return _done("punt")

    def warn_player(self, player, message="You have been warned!"):
        self.calls.append(("warn", player, message))
        return _done("warn")

    def _private_line(self, name, text):
        self.private.append((name, text))
        return name == "Alice"

    def _private_line_ready(self):
        return self.ready


class FakeLog:
    def __init__(self):
        self.lines = []

    def addItem(self, text):
        self.lines.append(text)


class FakeMods:
    """The Mods tab's _submit_mod_action, run at once (the real one queues
    the callbacks back to the Qt thread through QtAdminDispatcher).

    It applies the real Manual mode hold (the real one calls
    submit_admin(automatic=True)), so a test of a phone action in Manual mode
    proves the action is not held (review-1215 verify N-B1, N-B2)."""

    def __init__(self, fail=None):
        self.fail = fail
        self.submitted = []
        self.said = []
        self.held = []
        self.mod_log = FakeLog()
        self._vote_active = False
        self._skip_active = False

    def _submit_mod_action(self, operation, *, context, announcement=None, log_message=None,
                           on_success=None, on_failure=None, policy=None, event=None):
        self.submitted.append({"context": context, "announcement": announcement,
                               "log_message": log_message, "event": event})
        if manual_mode.held(context):          # as submit_admin(automatic=True)
            self.held.append(context)
            if on_failure is not None:
                on_failure("held: Manual mode")
            return None
        result = operation()
        if self.fail:
            on_failure(self.fail)
            return
        if log_message:
            self.mod_log.addItem(log_message)
        on_success(result.result())
        if announcement:
            self.said.append(announcement)


class _AtOnce:
    """QtAdminDispatcher's submit, answered at once on this thread."""

    def submit(self, operation, *, context, policy=None, on_success=None, on_failure=None):
        try:
            result = operation().result()
        except Exception as error:
            if on_failure is not None:
                on_failure(str(error))
            return
        if on_success is not None:
            on_success(result)


class RealMods(FakeMods):
    """The Mods tab's REAL _submit_mod_action and submit_admin (with its
    Manual mode hold); only the dispatcher answers at once and the
    announcement is recorded (with whether it went out by hand)."""

    def __init__(self):
        super().__init__()
        from wolfrat import app
        self._real = app.ModsTab._submit_mod_action
        self._admin_futures = _AtOnce()
        self.on_admin_event = None
        self.said_by_hand = []

    def _submit_mod_action(self, operation, **kwargs):
        self.submitted.append({key: kwargs.get(key) for key in
                               ("context", "announcement", "log_message", "event")})
        return self._real(self, operation, **kwargs)

    def _send_mod_chat(self, message, context):
        self.said.append(message)
        self.said_by_hand.append(manual_mode.acting_by_hand())


def in_manual_mode():
    manual_mode.state.begin_connect("77.68.4.198", 4000)
    manual_mode.state.resolve(False)
    manual_mode.state.choose(manual_mode.MANUAL)
    assert manual_mode.quiet()


def make_bridge(qtbot=None, **parts):
    server = parts.pop("server", None) or FakeServer()
    window = types.SimpleNamespace(server=server, **parts)
    web = types.SimpleNamespace(on_desktop=None, desktop_state=None, pushes=0)
    web.broadcast_state = lambda: setattr(web, "pushes", web.pushes + 1)
    bridge = web_bridge.PhoneBridge(window, web)
    return bridge, window, web


def run(bridge, action, payload):
    answer = Future()
    bridge._run(action, payload, answer)
    assert answer.done(), "the answer should be settled by now"
    return answer.result()


# --- kick / ban / warn / message ------------------------------------------------


def test_kick_goes_through_the_mods_tab_and_announces_after(qtbot):
    mods = FakeMods()
    bridge, window, _web = make_bridge(mods_tab=mods)
    result = run(bridge, "kick", {"entry": ALICE, "reason": "camping", "device_name": "Pixel"})
    assert result == {"ok": True, "accepted": True, "replies": ["Alice was kicked"]}
    assert window.server.calls == [("punt", ALICE, "camping")]
    assert mods.said == ["Alice was kicked by an admin"]
    assert mods.submitted[0]["context"] == "Kick Alice"
    assert "Web Admin (Pixel) kicked Alice: camping" in mods.mod_log.lines[0]


def test_a_failed_kick_says_why_and_announces_nothing(qtbot):
    mods = FakeMods(fail="Kick Alice was accepted but not verified by retail")
    bridge, _window, _web = make_bridge(mods_tab=mods)
    result = run(bridge, "kick", {"entry": ALICE})
    assert result["ok"] is False and "not verified" in result["error"]
    assert mods.said == []


def test_ban_uses_wolfrats_own_list_with_the_length_then_kicks(qtbot, tmp_path):
    from tests.test_bans_tab import Rig
    rig = Rig(tmp_path)
    rig.poll(("Alice", "198.51.100.92"))
    mods = FakeMods()
    bridge, window, _web = make_bridge(mods_tab=mods, bans_tab=rig.tab)

    result = run(bridge, "ban", {"entry": ALICE, "reason": "cheating", "expiry": "7d",
                                 "device_name": "Pixel"})

    assert result["ok"] is True
    assert result["replies"] == ["Alice banned (name and IP, for 7 days)"]
    entries = {(entry.kind, entry.value): entry for entry in rig.tab.bans.entries}
    assert set(entries) == {("name", "Alice"), ("ip", "198.51.100.92")}
    for entry in entries.values():
        assert entry.expires_at == rig.now + 7 * 86400
        assert entry.added_by == "Web Admin (Pixel)"
    assert entries[("name", "Alice")].reason == "cheating"
    assert window.server.calls == [("punt", ALICE, "cheating")]
    assert mods.said == ["Alice was banned by an admin"]
    # Noted as punted: the next poll does not remove (and announce) them again.
    rig.poll(("Alice", "198.51.100.92"))
    assert rig.punts == []


def test_ban_lengths_come_from_the_bans_tab_and_others_are_refused(qtbot, tmp_path):
    from tests.test_bans_tab import Rig
    rig = Rig(tmp_path)
    rig.poll(("Alice", "198.51.100.92"))
    bridge, window, _web = make_bridge(mods_tab=FakeMods(), bans_tab=rig.tab)
    assert [item["id"] for item in web_bridge._ban_lengths()] == ["", "1h", "1d", "7d", "30d", "90d"]
    assert web_bridge._ban_lengths()[0] == {"id": "", "label": "Never"}
    result = run(bridge, "ban", {"entry": ALICE, "expiry": "2w"})
    assert result["ok"] is False and result["status"] == 400
    assert rig.tab.bans.entries == [] and window.server.calls == []


def test_ban_with_no_ip_known_is_by_name(qtbot, tmp_path):
    from tests.test_bans_tab import Rig
    rig = Rig(tmp_path)
    bridge, _window, _web = make_bridge(mods_tab=FakeMods(), bans_tab=rig.tab)
    result = run(bridge, "ban", {"entry": ALICE, "expiry": ""})
    assert result["replies"] == ["Alice banned (name only, no IP known, for ever)"]
    assert [(e.kind, e.value, e.expires_at) for e in rig.tab.bans.entries] == [
        ("name", "Alice", None)]


def test_warn_is_the_public_warning_line(qtbot):
    mods = FakeMods()
    bridge, window, _web = make_bridge(mods_tab=mods)
    result = run(bridge, "warn", {"entry": ALICE, "reason": "language"})
    assert result["ok"] is True
    assert window.server.calls == [("warn", ALICE, "language")]
    assert mods.said == []                 # the warning is the announcement
    # Accents the game has a byte for go as typed; a long dash becomes '-'
    # (review 2026-12-15 pattern 10: made plain, never refused).
    folded = run(bridge, "warn", {"entry": ALICE, "reason": "caf\xe9 — ok"})
    assert folded["ok"] is True
    assert window.server.calls[-1] == ("warn", ALICE, "caf\xe9 - ok")


def test_the_phones_kick_ban_and_warn_carry_the_alert(qtbot, tmp_path):
    """Contract v2: the page's bell hears of each one (through the Mods tab's
    hook, once the server took it)."""
    from tests.test_bans_tab import Rig
    rig = Rig(tmp_path)
    mods = FakeMods()
    bridge, _window, _web = make_bridge(mods_tab=mods, bans_tab=rig.tab)
    run(bridge, "kick", {"entry": ALICE, "device_name": "Pixel"})
    run(bridge, "ban", {"entry": ALICE, "expiry": "", "device_name": "Pixel"})
    run(bridge, "warn", {"entry": ALICE, "reason": "language"})
    assert [item["event"] for item in mods.submitted] == [
        ("kick", "Alice", "Web Admin (Pixel)"),
        ("ban", "Alice", "Web Admin (Pixel)"),
        ("warn", "Alice", "Web Admin"),
    ]


def test_the_phones_kick_ban_and_warn_work_in_manual_mode(qtbot, tmp_path):
    """review-1215 verify N-B1: the phone is the owner acting by hand.  Through
    the Mods tab's real _submit_mod_action and submit_admin's real hold."""
    from tests.test_bans_tab import Rig
    rig = Rig(tmp_path)
    rig.poll(("Alice", "198.51.100.92"))
    in_manual_mode()
    mods = RealMods()
    bridge, window, _web = make_bridge(mods_tab=mods, bans_tab=rig.tab)

    kicked = run(bridge, "kick", {"entry": ALICE, "reason": "camping"})
    banned = run(bridge, "ban", {"entry": ALICE, "reason": "cheating", "expiry": ""})
    warned = run(bridge, "warn", {"entry": ALICE, "reason": "language"})

    assert kicked["ok"] and banned["ok"] and warned["ok"], (kicked, banned, warned)
    assert window.server.calls == [("punt", ALICE, "camping"), ("punt", ALICE, "cheating"),
                                   ("warn", ALICE, "language")]
    assert mods.said == ["Alice was kicked by an admin", "Alice was banned by an admin"]
    assert mods.said_by_hand == [True, True]      # the announcement is the admin's too
    assert not any("held" in line for line in mods.mod_log.lines)


def test_the_real_mods_path_still_holds_what_wolfrat_does_by_itself(qtbot):
    """The other side of N-B1: outside the phone (a player's !kick, an
    automatic action) the same path is held in Manual mode."""
    in_manual_mode()
    mods = RealMods()
    server = FakeServer()
    why = []
    mods._submit_mod_action(lambda: server.punt_player(ALICE, "x"), context="Kick Alice",
                            announcement="Alice was kicked", on_failure=why.append)
    assert why == ["held: Manual mode"]
    assert server.calls == [] and mods.said == []


def test_the_fake_mods_tab_holds_like_the_real_one(qtbot):
    """So the other phone tests in Manual mode prove something."""
    in_manual_mode()
    mods = FakeMods()
    why = []
    mods._submit_mod_action(lambda: _done(), context="Automatic", on_failure=why.append)
    assert why == ["held: Manual mode"] and mods.held == ["Automatic"]


def test_private_message_through_the_helper(qtbot):
    mods = FakeMods()
    bridge, window, _web = make_bridge(mods_tab=mods)
    result = run(bridge, "message", {"entry": ALICE, "message": "please  swap", "device_name": "P"})
    assert result == {"ok": True, "accepted": True, "replies": ["Sent to Alice only"]}
    assert window.server.private == [("Alice", "[ADMIN] please swap")]
    assert "sent Alice a private line" in mods.mod_log.lines[0]

    assert run(bridge, "message", {"entry": ALICE, "message": "x" * 111})["status"] == 400
    assert run(bridge, "message", {"entry": ALICE, "message": "x" * 110})["ok"] is True
    # A character the game has no byte for is made plain ("?" at worst), not refused.
    assert run(bridge, "message", {"entry": ALICE, "message": "Paweł ☃"})["ok"] is True
    assert window.server.private[-1] == ("Alice", "[ADMIN] Pawel ?")
    assert run(bridge, "message", {"entry": ALICE, "message": ""})["status"] == 400
    gone = PlayerEntry(server_id=8, name="Ghost", team=1)
    assert run(bridge, "message", {"entry": gone, "message": "hi"})["status"] == 409
    window.server.ready = False
    assert run(bridge, "message", {"entry": ALICE, "message": "hi"})["status"] == 409


# --- weather -------------------------------------------------------------------


def _weather(qtbot, tmp_path, fail=None):
    from tests.test_weather import FakeServer as FakeGame
    from tests.test_weather_tab import make
    game = None if fail else FakeGame()
    tab, said, _attaches = make(qtbot, tmp_path, game, fail=fail)
    bridge, _window, _web = make_bridge(weather_tab=tab)
    return bridge, tab, said


def test_weather_preset_then_clear_like_the_buttons(qtbot, tmp_path):
    bridge, tab, said = _weather(qtbot, tmp_path)
    result = run(bridge, "weather", {"preset": "storm", "minutes": 5, "device_name": "Pixel"})
    assert result == {"ok": True, "accepted": True, "replies": ["Storm for 5 min."]}
    assert said == ["Weather: storm rolling in for 5 min."]
    state, usable, lightning = bridge._weather_state()
    assert usable is True and lightning is False
    assert state["summary"] == "Storm, 5 min left" and state["dynamic"] is False
    assert state["fog_m"] is not None

    result = run(bridge, "weather", {"preset": "clear"})
    assert result["ok"] is True and said[-1] == "The weather is clearing."
    assert tab._schedule.active is None
    assert bridge._weather_state()[0]["summary"] == "Map's own sky"


def test_fog_distance_and_holding_until_cleared(qtbot, tmp_path):
    bridge, tab, said = _weather(qtbot, tmp_path)
    result = run(bridge, "weather", {"fog_m": 80, "minutes": 0})
    assert result["replies"] == ["Fog 80 m until cleared."]
    assert tab._schedule.active.fog_metres == 80
    assert bridge._weather_state()[0]["summary"] == "Fog 80 m, until cleared"
    result = run(bridge, "weather", {"preset": "rain", "fog_m": 5000})
    assert tab._schedule.active.fog_metres == 1500          # clamped like !fog
    assert result["replies"][0].startswith("Rain with 1500 m fog")


def test_changing_weather_switch_and_bad_input(qtbot, tmp_path):
    bridge, tab, _said = _weather(qtbot, tmp_path)
    assert run(bridge, "weather", {"dynamic": True})["replies"] == ["Changing weather on."]
    assert tab.dynamic_page.enabled_cb.isChecked()
    assert bridge._weather_state()[0]["dynamic"] is True
    for payload in ({}, {"preset": "tornado"}, {"preset": "clear", "fog_m": 80},
                    {"fog_m": "thick"}, {"minutes": 999, "preset": "rain"},
                    {"dynamic": "yes"}, {"lightning": "sideways"}):
        assert run(bridge, "weather", payload)["status"] == 400, payload


def test_weather_without_the_server_on_this_pc(qtbot, tmp_path):
    bridge, tab, said = _weather(qtbot, tmp_path, fail="No jointops.exe is running on this PC.")
    result = run(bridge, "weather", {"preset": "storm"})
    assert result["ok"] is False and result["status"] == 409
    assert "No jointops.exe" in result["error"] and said == []
    assert bridge._weather_state() == (None, False, False)
    # The changing-weather switch is a setting: it works without a server.
    assert run(bridge, "weather", {"dynamic": True})["ok"] is True


def test_lightning_needs_the_server_add_on(qtbot, tmp_path):
    bridge, _tab, _said = _weather(qtbot, tmp_path)
    result = run(bridge, "weather", {"lightning": "near"})
    assert result["status"] == 409
    assert result["error"] == "Lightning is not set up on this server."


def test_lightning_on_an_empty_server_says_it_needs_a_player(qtbot, tmp_path):
    """The add-on is in the server folder; with nobody on, the game runs no
    scripts.  The phone must not send the admin off to set anything up."""
    from wolfrat import weather

    bridge, tab, _said = _weather(qtbot, tmp_path)
    folder = tmp_path / "server"
    folder.mkdir()
    tab._server_dir = lambda: str(folder)                 # where the game server's exe is
    assert weather.install_addon(folder) == "installed"
    tab._context = lambda: {"connected": True, "map": "TD-Adale.bms", "players": 0}
    result = run(bridge, "weather", {"lightning": "near"})
    assert result["ok"] is False and result["status"] == 409
    assert result["error"] == "Lightning needs at least one player on the server."
    assert "link" not in result["error"].lower() and "set up" not in result["error"]


# --- lag comp --------------------------------------------------------------------


def _lag_panel(qtbot, tmp_path, monkeypatch, saved=None):
    from tests.test_lag_comp_panel import _Mem, _switchable
    panel, now, calls, logs = _switchable(qtbot, tmp_path, monkeypatch,
                                          saved or {"on": False}, lc.State(lc.STOCK))
    panel._poll_now = lambda: panel.server_tick(_Mem(), writable=True)
    return panel, calls


def test_lag_comp_is_refused_without_a_server(qtbot, tmp_path, monkeypatch):
    panel, calls = _lag_panel(qtbot, tmp_path, monkeypatch)
    bridge, _window, _web = make_bridge(lag_comp_panel=panel)
    result = run(bridge, "lagcomp", {"enabled": True})
    assert result["status"] == 409 and calls == [] and panel._wish_on is False
    assert bridge._lag_comp_usable() is False


def test_lag_comp_switch_and_auto_tune_through_the_panel(qtbot, tmp_path, monkeypatch):
    panel, calls = _lag_panel(qtbot, tmp_path, monkeypatch)
    panel._poll_now()                      # a server is seen: the box comes alive
    bridge, _window, _web = make_bridge(lag_comp_panel=panel)
    assert bridge._lag_comp_usable() is True

    result = run(bridge, "lagcomp", {"enabled": True, "tune_mode": "on"})
    assert result["ok"] is True
    assert calls == ["on"] and panel._wish_on is True and panel.on_cb.isChecked()
    assert panel._settings.tune_mode == lc.TUNE_APPLY
    assert "Auto-tune per player: on." in result["replies"]
    state = bridge._lag_comp_state()
    assert state["enabled"] is True and state["tune_mode"] == "on" and state["running"] is True
    assert state["summary"]

    again = run(bridge, "lagcomp", {"enabled": True})
    assert "Lag compensation is already on." in again["replies"] and calls == ["on"]
    off = run(bridge, "lagcomp", {"enabled": False, "tune_mode": "watch"})
    assert off["ok"] is True and calls == ["on", "off"]
    assert panel._settings.tune_mode == lc.TUNE_WATCH and panel._wish_on is False
    for payload in ({}, {"enabled": "yes"}, {"tune_mode": "apply"}):
        assert run(bridge, "lagcomp", payload)["status"] == 400, payload


# --- Manual mode ------------------------------------------------------------------


def test_manual_mode_switch(qtbot):
    switched = []
    bridge, _window, _web = make_bridge(
        _manual_mode_switch=lambda mode: (switched.append(mode),
                                          manual_mode.state.choose(mode)))
    assert run(bridge, "mode", {"mode": "manual"})["status"] == 409      # not connected yet
    manual_mode.state.begin_connect("77.68.4.198", 4000)
    manual_mode.state.resolve(False)
    result = run(bridge, "mode", {"mode": "manual"})
    assert result["ok"] is True and result["mode"] == "manual" and switched == ["manual"]
    assert manual_mode.state.mode == manual_mode.MANUAL
    assert run(bridge, "mode", {"mode": "manual"})["ok"] is True and switched == ["manual"]
    assert run(bridge, "mode", {"mode": "full"})["mode"] == "full"
    assert run(bridge, "mode", {"mode": "undecided"})["status"] == 400


# --- the queued signal and the snapshot -------------------------------------------


def test_submit_runs_on_the_window_thread_and_answers(qtbot):
    bridge, _window, web = make_bridge()
    bridge.attach()
    assert web.on_desktop == bridge.submit
    answer = bridge.submit("nonsense", {})
    assert not answer.done()                # queued, not run inside the caller
    qtbot.waitUntil(answer.done, timeout=2000)
    assert answer.result()["status"] == 400


def test_the_snapshot_reaches_the_web_server(qtbot, tmp_path):
    store = CareerStore(str(tmp_path / "career.db"))
    store.hold("Alice").xp = 1500
    store.touched("Alice")
    career_panel = types.SimpleNamespace(store=store, ranks=build_ranks)
    bans = types.SimpleNamespace(
        game_type_now=lambda: 0x10000,
        connection_for=lambda name: ("198.51.100.92", Verdict("198.51.100.92", 0.0, country="gb")),
    )
    missions = types.SimpleNamespace(_find_display_name=lambda f: f"Title of {f}")
    mods = FakeMods()
    mods._vote_active = True
    mods._vote_map_name = "Snakebite"
    mods._vote_voters = {"alice", "bob"}
    mods._vote_total = 4
    mods._vote_threshold = 51
    mods._vote_timer = types.SimpleNamespace(remainingTime=lambda: 40_500)
    bridge, _window, web = make_bridge(career_panel=career_panel, bans_tab=bans,
                                       missions_tab=missions, mods_tab=mods)
    try:
        bridge.publish()
        top, players = web.desktop_state["top"], web.desktop_state["players"]
        assert web.pushes == 1
        assert top["server"]["game_type"] == "TDM"
        assert top["server"]["map_title"] == "Title of AAS_Doslin.bms"
        assert top["next_map"]["display_name"] == "Title of TDM_X.bms"
        assert top["vote"] == {"kind": "map", "active": True, "map": "Snakebite", "votes": 2,
                               "needed": 3, "seconds_left": 41}
        assert top["weather"] is None and top["lag_comp"] is None
        features = top["features"]
        assert features["bans"] is True and features["warn"] is True
        assert features["private_message"] is True
        assert features["weather"] is False and features["lag_comp"] is False
        assert features["ban_expiry"][3] == {"id": "7d", "label": "7 days"}
        alice = players["alice"]
        assert alice["xp"] == 1500
        from wolfrat.career import rank_for
        assert alice["rank"] == rank_for(1500, build_ranks()).name
        assert alice["country"] == "GB" and alice["time_on_min"] == 0
        assert alice["mmr"] is None                 # no match records in this window
    finally:
        store.close()


def test_the_snapshot_carries_the_rating_from_the_match_records(qtbot):
    asked = []

    def rating_text(name):
        asked.append(name)
        return {"Alice": "1086"}.get(name, "NEW")

    records = types.SimpleNamespace(rating_text=rating_text,
                                    rating_parts=lambda name: "combat 1034, team play +52" if name == "Alice" else None)
    bridge, _window, web = make_bridge(match_records_panel=records)
    bridge.publish()
    players = web.desktop_state["players"]
    assert players["alice"]["mmr"] == "1086"
    assert players["alice"]["mmr_parts"] == "combat 1034, team play +52"
    assert asked and all(isinstance(name, str) for name in asked)
    for key, row in players.items():
        if key != "alice":
            assert row["mmr"] == "NEW"


def test_career_peek_reads_an_exact_name_without_writing(tmp_path):
    store = CareerStore(str(tmp_path / "career.db"))
    try:
        store.hold("Bobby").xp = 900
        store.touched("Bobby")
        store.flush()
        store.release([])                  # Bobby left: only the saved row is left
        assert store.peek("bobby").xp == 900
        assert store.peek("Bob") is None   # find() would take the part of a name
        store.hold("Bobby").xp = 950       # live, not saved yet
        assert store.peek("BOBBY").xp == 950
        assert store.peek("") is None
    finally:
        store.close()


def test_time_on_the_server_counts_a_visit(qtbot):
    bridge, _window, _web = make_bridge()
    start = 1000
    for second in range(0, 17 * 60 + 1, 5):                # one look per 5 s poll
        minutes = bridge._time_on(["Alice"], now=start + second)
    assert minutes == {"alice": 17}
    assert bridge._time_on(["Alice", "Bob"], now=start + 17 * 60 + 5) == {"alice": 17, "bob": 0}
    # Gone for 9 minutes (a map change, a quick reconnect): the same visit.
    left = start + 17 * 60 + 5
    for second in range(5, 9 * 60 + 1, 5):
        bridge._time_on(["Bob"], now=left + second)
    assert bridge._time_on(["Alice"], now=left + 9 * 60 + 5)["alice"] == 26
    # Gone for over 10 minutes: a new visit.
    back = left + 9 * 60 + 5
    assert bridge._time_on(["Alice"], now=back + 11 * 60)["alice"] == 0


def test_a_broken_part_leaves_the_rest_of_the_snapshot(qtbot):
    class Broken:
        def __getattr__(self, name):
            raise RuntimeError("tab exploded")
    bridge, _window, web = make_bridge(map_voting_tab=types.SimpleNamespace(_vote_stage="voting"),
                                       weather_tab=Broken())
    bridge.publish()
    top = web.desktop_state["top"]
    assert top["vote"] is None and top["weather"] is None
    assert top["server"]["name"] == "FMJ"
