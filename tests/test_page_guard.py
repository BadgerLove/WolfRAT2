"""One bad page must never stop WolfRAT opening (review 2026-12-15, 17-core
pattern 2, page_guard.py).

The window is only constructed here (no start(), no event loop): nothing
connects, no timer fires, no server is looked for. Same as the reviewer's
proof (scratch/core/A/mw_proof.py).
"""

import pytest

from wolfrat import page_guard
from wolfrat.runtime import DesktopRuntime
from tests.page_count import expected_tab_count, local_pages

# 15 public pages, plus each local-only page this wolfrat.app really wires in
# (tests/page_count.py). Exact either way.
TABS = expected_tab_count()

# The reviewer's bad-file cases that stopped WolfRAT opening at 33f6b11
# (17-core pattern 2 / A-files.md 2a), minus the Sett one (not in this repo;
# its bad-file cases are in the local-only Sett tests).
# Value: (file contents, the page that may show as broken). A safe settings
# loader (another fix) may make the page load with its defaults instead:
# either way the window must open.
BAD_FILES = {
    "chat_list": ({"wolfrat_chat.json": '{"bad_words": ["x"]}'}, "Chat Bot"),
    "chat_null": ({"wolfrat_chat.json": "null"}, "Chat Bot"),
    "messages_idx_text": ({"wolfrat_messages.json": '{"recurring_interval_idx": "2"}'}, "Messages"),
    "private_welcome_null": ({"wolfrat_private_welcome.json": "null"}, "Messages"),
    "sprees_tick_text": ({"wolfrat_sprees.json": '{"spree_enabled": "no"}'}, "Sprees"),
    "recently_null": ({"wolfrat_recently_played.json": "null"}, "Map Voting"),
    "missions_list": ({"wolfrat_missions.json": "[]"}, "Weather/Wildlife"),
    "rotations_null": ({"wolfrat_rotations.json": "null"}, "Missions"),
    "rotations_num": ({"wolfrat_rotations.json": "5"}, "Missions"),
    "live_patches_shape": ({"wolfrat_live_patches.json": '{"parachute": true}'}, "Live patches"),
}

# Every page / part the main window builds through the guard.
GUARDED = [
    ("ServerTab", "Server"), ("ConsoleTab", "Console"), ("PlayersTab", "Players"),
    ("MissionsTab", "Missions"), ("SettingsTab", "Settings"), ("WeaponsTab", "Weapons"),
    ("ChatBotTab", "Chat Bot"), ("MessagesTab", "Messages"), ("SpreeTab", "Sprees"),
    ("ModsTab", "Mods"), ("MapVotingTab", "Map Voting"), ("WebAdminTab", "Web Admin"),
    ("WeatherTab", "Weather/Wildlife"), ("ServerLinkPanel", "Server link"),
    ("ServerPatchesPanel", "Server patches"), ("LivePatchesPanel", "Live patches"),
    ("LagCompPanel", "Lag comp"), ("ServerPatcherPanel", "Server patcher"),
    ("ClientPatcherPanel", "Client patcher"), ("ManualModePanel", "Manual mode"),
    ("BansTab", "Bans"), ("NowPlayingTab", "Now Playing"), ("AutoBalancePanel", "Auto-balance"),
    ("KeepStatsPanel", "Keep stats"), ("ScoreboardTimePanel", "Scoreboard time"),
    ("CareerPanel", "Career (ranks)"), ("MatchRecordsPanel", "Match records"),
    ("GlobalStatsPanel", "Global TAC stats"), ("MissionsStore", "Map list store"),
    ("StatsStore", "Player stats"), ("WolfWebServer", "Web Admin server"),
    ("PhoneBridge", "Phone page link"),
    # A local-only page goes through the same guard when it is wired in, so
    # it gets the same test; in a tree without it there is no case to run.
    *local_pages(),
]


def _build(tmp_path, files=None):
    from wolfrat.app import MainWindow
    for name, text in (files or {}).items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return MainWindow(DesktopRuntime.isolated(tmp_path))


def _close(window):
    window.shutdown()
    window.close()
    window.deleteLater()


@pytest.fixture(autouse=True)
def _no_windows_left(qapp):
    """Close and really delete every window and notice a test opened: left
    open they starve the next test file's event loop (review-1215 verify C16:
    test_crash_report's stall test failed after this file, 18 windows left)."""
    from PyQt6.QtCore import QCoreApplication, QEvent
    before = set(map(id, qapp.topLevelWidgets()))
    yield
    for widget in qapp.topLevelWidgets():
        if id(widget) not in before:
            widget.close()
            widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    qapp.processEvents()


@pytest.mark.parametrize("case", sorted(BAD_FILES))
def test_a_bad_settings_file_never_stops_the_window_opening(qapp, tmp_path, case):
    files, page = BAD_FILES[case]
    window = _build(tmp_path, files)
    try:
        assert window.tabs.count() == TABS
        broken = [entry[0] for entry in window.broken_pages]
        assert set(broken) <= {page, "Global TAC stats"}, broken   # the second only as a knock-on
        if broken:
            # The tab says why, in words, and names the file.
            assert "could not load" in window.broken_pages_text()
            assert any(name in window.broken_pages_text() for name in files)
            assert (tmp_path / "wolfrat_crash.log").read_text(encoding="utf-8")
    finally:
        _close(window)


@pytest.mark.parametrize("class_name,label", GUARDED)
def test_any_page_that_raises_becomes_a_could_not_load_page(qapp, tmp_path, monkeypatch,
                                                            class_name, label):
    import wolfrat.app as app_module
    version = app_module.MainWindow._CURRENT_VERSION   # what the crash log is given

    def boom(*_args, **_kwargs):
        raise RuntimeError(f"test: {class_name} is broken")

    monkeypatch.setattr(app_module, class_name, boom)
    window = _build(tmp_path)
    try:
        assert window.tabs.count() == TABS
        labels = [entry[0] for entry in window.broken_pages]
        assert labels[0] == label
        tabs = [window.tabs.widget(i) for i in range(window.tabs.count())]
        if class_name.endswith("Tab"):
            assert sum(isinstance(tab, page_guard.BrokenPage) for tab in tabs) == 1
        log = (tmp_path / "wolfrat_crash.log").read_text(encoding="utf-8")
        assert f"test: {class_name} is broken" in log and f"WolfRAT {version}  (" in log
        # The notice shows without stopping anything.
        window._show_broken_pages()
        box = window._broken_pages_box
        assert box.isVisible() and not box.isModal()
        assert label in box.text()
        box.close()
        # A later signal into the broken page does nothing (no error).
        window.signals.players_signal.emit([])
        window.signals.chat_signal.emit([])
        window.signals.missions_signal.emit([])
        window.signals.settings_signal.emit({})
        window.signals.disconnected_signal.emit()
    finally:
        _close(window)


def test_the_match_records_are_told_what_keep_stats_writes_back(qapp, tmp_path):
    """Kills counted twice after a side change (Dale 2026-12-22, test_kills_twice.py)."""
    window = _build(tmp_path)
    try:
        notes = window.match_records_panel.collector.put_back_notes
        assert notes is not None and notes is window.keep_stats_panel.keeper.notes
    finally:
        _close(window)


def test_the_match_records_run_without_the_keep_stats_box(qapp, tmp_path, monkeypatch):
    """A stand-in for the notes would answer no to every look, so nothing would be recorded."""
    import wolfrat.app as app_module

    def boom(*_args, **_kwargs):
        raise RuntimeError("test: no Keep stats")

    monkeypatch.setattr(app_module, "KeepStatsPanel", boom)
    window = _build(tmp_path)
    try:
        assert window.match_records_panel.collector.put_back_notes is None
    finally:
        _close(window)


def test_a_clean_folder_has_no_broken_pages(qapp, tmp_path):
    window = _build(tmp_path)
    try:
        assert window.tabs.count() == TABS
        assert window.broken_pages == []
    finally:
        _close(window)


def test_the_stand_in_answers_the_wiring_harmlessly():
    stand_in = page_guard.StandIn("Mods")
    assert not stand_in
    assert stand_in.anything.deeper() is not None
    stand_in.some_signal.connect(lambda: None)
    stand_in.some_signal.emit(1, 2)
    stand_in.minutes_left = 5                       # writes are ignored
    assert list(stand_in) == [] and len(stand_in) == 0
    assert max(0, stand_in.count() - 1) == 0        # settings_tab.left_col.insertWidget(...)
    assert stand_in.read_server(1, 4)[0] is not None
    assert str(stand_in) == ""
    with pytest.raises(AttributeError):
        stand_in.__wrapped__


def test_a_part_built_on_a_broken_part_says_so(qapp):
    broken = []

    def needs_a_path():
        import os
        return os.fspath(page_guard.StandIn("Match records"))

    page_guard.build("Global TAC stats", needs_a_path, broken=broken, widget=False)
    assert broken and "another part" in broken[0][1]
