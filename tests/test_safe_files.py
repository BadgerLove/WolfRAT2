"""Every settings / state file through safe_store (review-1215, 17-core pattern 1).

* the real window is BUILT (no start, no event loop: nothing connects, no server
  is looked for) in a child process with every settings file null / cut short /
  of the wrong kind / saved by Notepad with a BOM: it opens every time, the
  owner is told about each damaged file, each one is kept as .damaged-<date>
  and nothing is saved over it;
* two WolfRATs on one folder: bans, Map Weapons rules, linked names, Manual
  mode answers and map lists keep both copies' changes.
"""

import json
import os
import subprocess
import sys
import textwrap

import pytest

from tests.page_count import expected_tab_count
from wolfrat import safe_store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FILES = [
    "wolfrat_servers.json", "wolfrat_rotations.json", "wolfrat_mods.json", "wolfrat_chat.json",
    "wolfrat_messages.json", "wolfrat_private_welcome.json", "wolfrat_sprees.json",
    "wolfrat_missions.json", "wolfrat_recently_played.json", "wolfrat_web.json",
    "wolfrat_live_patches.json", "wolfrat_lag_comp.json", "wolfrat_lag_comp_history.json",
    "wolfrat_player_tune.json", "wolfrat_client_patcher.json", "wolfrat_manual_mode.json",
    "wolfrat_bans.json", "wolfrat_player_history.json", "wolfrat_ip_checks.json", "wolfrat_idle.json",
    "wolfrat_balance.json", "wolfrat_keep_stats.json", "wolfrat_scoreboard_time.json",
    "wolfrat_career.json", "wolfrat_matches.json", "wolfrat_alts.json", "wolfrat_global.json",
    "wolfrat_first_blood_map.json", "wolfrat_time_left.json", "wolfrat_window.json",
    "wolfrat_map_weapons.json", "wolfrat_mod_grant.json", "wolfrat_mod_entrance.json",
    "wolfrat_weather.json", "wolfrat_sky.json",
]

GOOD = {
    "wolfrat_bans.json": {"entries": [{"kind": "name", "value": "Cheater", "reason": "aimbot"}], "whitelist": []},
    "wolfrat_rotations.json": {"Main": [{"file": "a.bms", "name": "A"}]},
    "wolfrat_chat.json": {"bad_words": {"noob": "Warn"}, "spam_msg_count": 8},
    "wolfrat_messages.json": {"recurring": ["Join our Discord"], "welcome_enabled": False,
                              "seen_players": ["Regular"]},
    "wolfrat_sprees.json": {"spree_enabled": False, "lead_lines": ["Own lead line"]},
    "wolfrat_mods.json": {"mods": ["Helper"], "mod_ranks": {"Helper": "Moderator"}, "vote_threshold": 60},
    "wolfrat_recently_played.json": {"voting_enabled": False, "vote_choices": 4},
    "wolfrat_web.json": {"web_enabled": False, "web_port": 8099, "web_token": "t", "devices": []},
    "wolfrat_career.json": {"rank": False, "ranks": [["Recruit", 0], ["Boss", 500]]},
    "wolfrat_weather.json": {"minutes": 7, "snow": True},
    "wolfrat_sky.json": {"minutes": 3, "maps": {}},
}

WRONG_TYPES = {
    "wolfrat_chat.json": {"bad_words": ["x"], "spam_msg_count": "six", "auto_swap_enabled": "yes"},
    "wolfrat_messages.json": {"recurring_interval_idx": "2", "welcome_enabled": "no", "recurring": "hi"},
    "wolfrat_private_welcome.json": {"lines": 5, "seconds": "x", "enabled": "on"},
    "wolfrat_sprees.json": {"spree_enabled": "no", "spree_thresholds": {"3": 5, "x": "y"},
                            "score_lead_lines": 3},
    "wolfrat_missions.json": {"rotation": 5, "available": [1, {"file": "a.bms", "name": "A"}]},
    "wolfrat_rotations.json": {"Main": 5, "Good": [{"file": "a.bms", "name": "A"}]},
    "wolfrat_recently_played.json": {"voting_enabled": "x", "vote_choices": "three", "mode_rules": 7,
                                     "recently_played": "a.bms"},
    "wolfrat_web.json": {"web_port": "x", "web_enabled": "yes", "devices": "phone"},
    "wolfrat_live_patches.json": {"parachute": True, "reapply": "x"},
    "wolfrat_lag_comp.json": {"max_ms": None, "extra_ms": "x", "on": "yes"},
    "wolfrat_lag_comp_history.json": [1, "x", {"key": "ok"}],
    "wolfrat_mods.json": {"vote_threshold": "x", "vote_enabled": "no", "ranks": "Private", "mods": 5},
    "wolfrat_balance.json": {"gap": "x"},
    "wolfrat_scoreboard_time.json": {"seconds": "x"},
    "wolfrat_career.json": {"ranks": "Private", "announce_from": "x"},
    "wolfrat_matches.json": {"maps_out": 5},
    "wolfrat_alts.json": {"apart": 5, "history": "x"},
    "wolfrat_map_weapons.json": {"enabled": "x", "rules": [{"match": "a", "weapons": 5}, 7]},
    "wolfrat_weather.json": {"minutes": "x", "dynamic": 5, "timelines": {"a": [{"bad": 1}], "b": 5}},
    "wolfrat_sky.json": {"minutes": "x", "own": {"x": {"fade": "x"}}, "editor": 5, "maps": []},
    "wolfrat_bans.json": {"entries": 5, "whitelist": [{"value": "Ok", "kind": "name"}]},
    "wolfrat_player_history.json": {"players": [{"name": "A", "first_seen": "x", "chat": [["x", "hi"]]}]},
    "wolfrat_ip_checks.json": {"cache": {"verdicts": 5}, "config": {"countries": [1, "GB"]}},
    "wolfrat_servers.json": {"servers": 5, "creds": [5, {"host": "h"}], "last_server": {"host": "h", "port": "x"}},
}

PROBE = textwrap.dedent(r'''
    import json, os, sys
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["SETT_GATE"] = "http://127.0.0.1:9"
    sys.path.insert(0, sys.argv[2])
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from wolfrat.runtime import DesktopRuntime
    from wolfrat import app as A, safe_store
    out = {}
    try:
        w = A.MainWindow(DesktopRuntime.isolated(sys.argv[1]))
        out["tabs"] = w.tabs.count()
        def get(fn):
            try:
                return fn()
            except Exception as e:
                return "ERR %s" % e
        out["bans"] = get(lambda: [e.value for e in w.bans_tab.bans.entries])
        out["presets"] = get(lambda: sorted(w.missions_tab._presets))
        out["recurring"] = get(lambda: w.messages_tab._recurring_messages)
        out["voting"] = get(lambda: w.map_voting_tab._voting_enabled)
        out["vote_threshold"] = get(lambda: w.mods_tab._vote_threshold)
    except BaseException as e:
        import traceback
        out["error"] = "%s: %s" % (type(e).__name__, e)
        out["trace"] = traceback.format_exc()[-1500:]
    out["problems"] = [(p.kind, os.path.basename(p.path)) for p in safe_store.problems()]
    sys.stdout.write("RESULT " + json.dumps(out) + "\n")
    sys.stdout.flush()
    os._exit(0)
''')


def _build(folder):
    run = subprocess.run([sys.executable, "-c", PROBE, str(folder), ROOT], capture_output=True, text=True,
                         timeout=180, cwd=str(folder))
    lines = [l for l in run.stdout.splitlines() if l.startswith("RESULT ")]
    assert lines, run.stdout[-2000:] + run.stderr[-2000:]
    return json.loads(lines[-1][len("RESULT "):])


def _write_all(folder, make):
    for name in FILES:
        raw = make(name)
        if raw is not None:
            (folder / name).write_bytes(raw)


def _kept(folder, name):
    return [p for p in os.listdir(folder) if p.startswith(name + ".damaged-")]


@pytest.mark.parametrize("case", ["null", "cut_short", "list"])
def test_window_opens_with_every_file_damaged_and_nothing_is_saved_over(tmp_path, case):
    def make(name):
        good = json.dumps(GOOD.get(name, {"a": 1, "b": [1, 2, 3]})).encode()
        return {"null": b"null", "cut_short": good[: max(1, len(good) // 2)], "list": b"[]"}[case]
    if case == "list":
        skip = {"wolfrat_rotations.json", "wolfrat_lag_comp_history.json", "wolfrat_servers.json",
                "wolfrat_recently_played.json"}        # a list is a good shape for these
    else:
        skip = set()
    _write_all(tmp_path, lambda n: None if n in skip else make(n))
    out = _build(tmp_path)
    assert "error" not in out, out.get("trace")
    assert out["tabs"] == expected_tab_count()
    damaged = {name for kind, name in out["problems"] if kind == "damaged"}
    for name in FILES:
        if name in skip:
            continue
        assert name in damaged, name
        assert len(_kept(tmp_path, name)) == 1, name
        # Nothing written over it: the window has not shown the message yet.
        assert not (tmp_path / name).exists(), name


def test_window_opens_with_wrong_kinds_of_values(tmp_path):
    for name, data in WRONG_TYPES.items():
        (tmp_path / name).write_text(json.dumps(data), encoding="utf-8")
    out = _build(tmp_path)
    assert "error" not in out, out.get("trace")
    assert out["tabs"] == expected_tab_count()
    assert out["presets"] == ["Good"]                         # one bad list left out, not all
    assert out["vote_threshold"] == 51 and out["voting"] is True
    assert out["recurring"] == []


def test_notepad_bom_files_are_read(tmp_path):
    for name, data in GOOD.items():
        (tmp_path / name).write_bytes(b"\xef\xbb\xbf" + json.dumps(data).encode("utf-8"))
    out = _build(tmp_path)
    assert "error" not in out, out.get("trace")
    assert out["problems"] == []
    assert out["bans"] == ["Cheater"]
    assert out["presets"] == ["Main"]
    assert out["recurring"] == ["Join our Discord"]
    assert out["voting"] is False and out["vote_threshold"] == 60
    assert not [p for p in os.listdir(tmp_path) if ".damaged-" in p]


# ---------------------------------------------------------------- two copies, one folder
def _other_copy_writes(path, change):
    """What a second WolfRAT does: change the file on disk behind this one's back."""
    data = json.loads(open(path, encoding="utf-8").read())
    change(data)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


@pytest.fixture
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _bans_tab(folder):
    from wolfrat.bans_tab import BansTab
    return BansTab(str(folder), punt=lambda p, why: None, announce=lambda t: None, log=lambda t: None,
                   reader=None, clock=lambda: 1_800_000_000.0, admin_name="Dale")


def test_two_copies_keep_each_others_bans_and_unbans(tmp_path, qapp):
    from wolfrat.ban_rules import BanEntry
    tab = _bans_tab(tmp_path)
    tab.bans.add(BanEntry(kind="name", value="Alpha"))
    tab.bans.add(BanEntry(kind="name", value="Gone"))
    tab.save()
    path = tmp_path / "wolfrat_bans.json"
    _other_copy_writes(path, lambda d: (d["entries"].append({"kind": "name", "value": "Bravo"}),
                                        d.__setitem__("entries", [e for e in d["entries"]
                                                                  if e["value"] != "Gone"])))
    tab.bans.add(BanEntry(kind="name", value="Charlie"))
    tab.save()
    on_disk = sorted(e["value"] for e in json.loads(path.read_text())["entries"])
    assert on_disk == ["Alpha", "Bravo", "Charlie"]                 # Gone stays unbanned
    assert sorted(e.value for e in tab.bans.entries) == ["Alpha", "Bravo", "Charlie"]


def test_damaged_ban_file_is_kept_and_never_saved_over_before_the_message(tmp_path, qapp):
    path = tmp_path / "wolfrat_bans.json"
    path.write_text('{"entries": [{"kind": "name", "value": "Che', encoding="utf-8")
    tab = _bans_tab(tmp_path)
    assert tab.bans.entries == []
    tab._dirty = True
    tab.save()                                       # the first poll's save
    assert not path.exists() and len(_kept(tmp_path, "wolfrat_bans.json")) == 1
    [problem] = [p for p in safe_store.problems() if p.path.endswith("wolfrat_bans.json")]
    assert "Your ban list" in problem.message and "nothing was saved over it" in problem.message
    safe_store.mark_shown()                          # the window showed the message
    assert json.loads(path.read_text())["entries"] == []


def test_locked_ban_file_is_read_again_once_free(tmp_path, qapp, monkeypatch):
    from wolfrat.ban_rules import BanEntry
    path = tmp_path / "wolfrat_bans.json"
    path.write_text(json.dumps({"entries": [{"kind": "name", "value": "Cheater"}], "whitelist": []}))
    real_open = open

    def busy(p, *a, **k):
        if str(p) == str(path):
            raise PermissionError(13, "busy")
        return real_open(p, *a, **k)
    monkeypatch.setattr("builtins.open", busy)
    monkeypatch.setattr(safe_store.time, "sleep", lambda s: None)
    tab = _bans_tab(tmp_path)
    monkeypatch.undo()
    assert tab.bans.entries == []
    tab.bans.add(BanEntry(kind="name", value="Newcomer"))
    tab.save()
    assert "Cheater" in path.read_text()             # not saved over
    tab._housekeeping()                              # 30 s later: the file can be read
    assert sorted(e.value for e in tab.bans.entries) == ["Cheater", "Newcomer"]


def test_two_copies_keep_each_others_map_weapons_rules(tmp_path):
    from wolfrat import map_weapons as mw
    path = str(tmp_path / "wolfrat_map_weapons.json")
    config = mw.load_config(path)
    config.rules.append(mw.MapRule(match="Alpha", weapons={"M4": "ALWAYS"}))
    assert mw.save_config(path, config)
    _other_copy_writes(path, lambda d: d["rules"].append({"match": "Bravo", "weapons": {"AK": "NEVER"}}))
    config.rules.append(mw.MapRule(match="Charlie", weapons={}))
    assert mw.save_config(path, config)
    assert sorted(r["match"] for r in json.loads(open(path).read())["rules"]) == ["Alpha", "Bravo", "Charlie"]
    assert sorted(r.match for r in config.rules) == ["Alpha", "Bravo", "Charlie"]


def test_map_weapons_one_bad_rule_costs_only_itself(tmp_path):
    from wolfrat import map_weapons as mw
    path = tmp_path / "wolfrat_map_weapons.json"
    path.write_text(json.dumps({"enabled": True, "rules": [{"match": "Good", "weapons": {"M4": "never"}},
                                                           {"match": "Bad", "weapons": 5}, 7]}))
    config = mw.load_config(str(path))
    assert config.enabled and [r.match for r in config.rules] == ["Good", "Bad"]


def test_two_copies_keep_each_others_linked_names(tmp_path):
    from wolfrat.mmr_alts import AltBook
    path = str(tmp_path / "wolfrat_alts.json")
    book = AltBook(path)
    book.link("Ann", "Ann2")
    _other_copy_writes(path, lambda d: d["apart"].append(["bob", "rob"]))
    book.separate("Cat", "Kat")
    data = json.loads(open(path).read())
    assert ["bob", "rob"] in data["apart"] and len(data["apart"]) == 2 and len(data["together"]) == 1


def test_manual_mode_answer_with_a_capital_letter_counts_and_two_copies_merge(tmp_path):
    from wolfrat import manual_mode
    path = tmp_path / "wolfrat_manual_mode.json"
    path.write_text(json.dumps({"servers": {"1.2.3.4:4010": "Full"}}))
    state = manual_mode.ManualMode()
    state.configure(str(path), lambda t: None)
    assert state._choices == {"1.2.3.4:4010": "full"}
    state._write()
    _other_copy_writes(str(path), lambda d: d["servers"].__setitem__("5.6.7.8:4010", "manual"))
    state._choices["9.9.9.9:4010"] = "full"
    state._write()
    assert json.loads(path.read_text())["servers"] == {"1.2.3.4:4010": "full", "5.6.7.8:4010": "manual",
                                                       "9.9.9.9:4010": "full"}
    assert state._choices["5.6.7.8:4010"] == "manual"


def test_servers_file_saves_again_after_damage(tmp_path):
    """01-server #12: an old-format / damaged server list no longer stops every
    later save (auto-connect kept working)."""
    path = tmp_path / "wolfrat_servers.json"
    path.write_text('["1.2.3.4:4010"]')
    data = safe_store.load_data(path, label="servers", expect=(dict, list))
    assert data == ["1.2.3.4:4010"]
    assert safe_store.save(path, {"servers": data, "last_server": {"host": "1.2.3.4"}}, label="servers")
    assert json.loads(path.read_text())["last_server"]["host"] == "1.2.3.4"


def test_owner_notice_is_non_modal_shown_once_and_lets_held_saves_go(tmp_path, qapp):
    from PyQt6.QtWidgets import QMainWindow
    from wolfrat import file_notice
    path = tmp_path / "wolfrat_sprees.json"
    path.write_text("{cut", encoding="utf-8")
    safe_store.load(path, label="Sprees settings (wolfrat_sprees.json)")
    assert safe_store.save(path, {"spree_enabled": True}, label="Sprees settings (wolfrat_sprees.json)")
    assert not path.exists()                                  # held: the owner has not seen it yet
    window = QMainWindow()
    notice = file_notice.FileNotice(window)
    notice.show_now()
    assert notice.box is not None and not notice.box.isModal()
    assert "Sprees settings" in notice.box.text() and ".damaged-" in notice.box.text()
    assert "Sprees settings" in window.statusBar().currentMessage()
    assert json.loads(path.read_text()) == {"spree_enabled": True}      # written once shown
    notice.detach()


def test_map_list_saved_as_utf16_imports(tmp_path):
    from wolfrat import map_list_import
    path = tmp_path / "list.txt"
    path.write_bytes("TD-Alpha.bms\r\nCTF-Bravo.bms\r\n".encode("utf-16"))
    assert "CTF-Bravo.bms" in map_list_import.read_text(path)


@pytest.mark.parametrize("text,expected", [
    ("1.2.3.4:4010 (Dale)", ("1.2.3.4", 4010, "Dale")),
    ("1.2.3.4:4010 (Mr (Admin))", ("1.2.3.4", 4010, "Mr (Admin)")),      # " (" in the name
    ("1.2.3.4:4010 (bob))", ("1.2.3.4", 4010, "bob)")),                  # name ending in ")"
    ("1.2.3.4:4010 ()", ("1.2.3.4", 4010, "")),
    ("nonsense", None),
])
def test_saved_server_entries_parse_whole_names(text, expected):
    """01-server 39 (left to core-files by core-link)."""
    from wolfrat.app import ServerTab
    assert ServerTab._parse_server_item(text) == expected


def test_auto_reconnect_box_is_remembered(tmp_path, qapp):
    """01-server 42: the Auto-Reconnect box is saved in wolfrat_servers.json and read back."""
    import types
    from PyQt6.QtWidgets import QCheckBox, QListWidget
    from wolfrat.app import ServerTab
    from wolfrat.runtime import DesktopRuntime

    def tab():
        stub = types.SimpleNamespace(runtime=DesktopRuntime.isolated(tmp_path), server_list=QListWidget(),
                                     _server_creds={}, auto_reconnect_cb=QCheckBox())
        stub.auto_reconnect_cb.setChecked(True)
        for name in ("_get_servers_path", "_servers_cfg", "_write_servers_cfg", "_load_saved_servers"):
            setattr(stub, name, types.MethodType(getattr(ServerTab, name), stub))
        stub._SERVERS_LABEL = ServerTab._SERVERS_LABEL
        return stub
    first = tab()
    first._servers_cfg()["auto_reconnect"] = False
    first._write_servers_cfg()
    second = tab()
    second._load_saved_servers()
    assert second.auto_reconnect_cb.isChecked() is False
