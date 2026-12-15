"""review-1215 tabs-players: !stats / !rank / !kd (04-players #10, #11) and the old
kills / deaths store (#16, #1 for the !kd numbers), on the project's command rig."""

from types import SimpleNamespace

from tests.command_rig import rigs  # noqa: F401  (fixture)
from wolfrat import app as app_module
from wolfrat.career_panel import CareerPanel


def _panel(qtbot, tmp_path, **settings):
    folder = tmp_path / "career"
    folder.mkdir()
    panel = CareerPanel(str(folder), colour=lambda: False, chat_limit=lambda: 59)
    qtbot.addWidget(panel)
    panel._timer.stop()
    panel.tracker.seen = True
    one = panel.store.hold("Ham")
    one.kills, one.deaths, one.xp = 50, 40, 1234
    panel.store.touched("Ham")
    panel.store.flush()
    panel._settings.update(settings)
    return panel


def test_unticked_stats_command_is_not_answered_by_the_old_kd_line(rigs, qtbot, tmp_path):
    rig = rigs()
    old_store = SimpleNamespace(get_player=lambda name: {"name": "Ham", "kills": 7, "deaths": 9, "kd": 0.78})
    rig.tab.messages_tab = SimpleNamespace(_kd_enabled=True, stats_store=old_store)
    panel = _panel(qtbot, tmp_path, stats=False)
    rig.tab.career_panel = panel
    rig.game("Ham", "!stats")
    assert rig.server.chat == []
    panel.shutdown()


def test_stats_rank_kd_have_a_ten_second_cooldown(rigs, qtbot, tmp_path, monkeypatch):
    rig = rigs()
    panel = _panel(qtbot, tmp_path)
    rig.tab.career_panel = panel
    rig.tab.messages_tab = SimpleNamespace(_kd_enabled=True, stats_store=None)
    now = [1000.0]
    monkeypatch.setattr(app_module.time, "time", lambda: now[0])
    rig.game("Ham", "!stats")
    assert rig.server.chat
    for command in ("!stats", "!rank", "!kd"):
        rig.game("Ham", command)
        assert rig.server.chat == [], command
    rig.game("Dale", "!stats Ham")                       # another player has his own wait
    assert rig.server.chat
    now[0] += 11
    rig.game("Ham", "!rank")
    assert rig.server.chat
    panel.shutdown()


def _store(tmp_path):
    return app_module.StatsStore(SimpleNamespace(path=lambda name: tmp_path / name))


def test_old_store_keeps_a_maps_deaths_when_the_player_made_no_kills(tmp_path):
    clock = [100.0]
    store = _store(tmp_path)
    store._clock = lambda: clock[0]
    for deaths in range(1, 13):                          # map 1: 0 kills, 12 deaths
        clock[0] += 60
        store.update_player("Weak", 0, deaths)
    clock[0] += 60
    store.update_player("Weak", 1, 3)                    # map 2: 1 kill, 3 deaths
    found = store.get_player("Weak")
    assert (found["kills"], found["deaths"]) == (1, 15)
    store.close()


def test_old_store_never_adds_a_death_loop_jump(tmp_path):
    clock = [100.0]
    store = _store(tmp_path)
    store._clock = lambda: clock[0]
    store.update_player("Brak", 5, 1)
    clock[0] += 5
    store.update_player("Brak", 5, 231)                  # +230 deaths in 5 s: the loop
    clock[0] += 60
    store.update_player("Brak", 6, 232)                  # then one real death in a minute
    found = store.get_player("Brak")
    assert (found["kills"], found["deaths"]) == (6, 2)
    store.close()
