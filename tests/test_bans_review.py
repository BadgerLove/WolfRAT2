"""review-1215 tabs-players: the Bans tab (12-bans 3.2, 3.5, 3.8, 3.9, 3.10, 3.11, 3.12,
3.13, 3.14, 3.15, 3.17, 3.19, 3.20, 3.21, 3.22, 3.23)."""

import time

from tests.test_bans_tab import NOW, Rig
from wolfrat import ban_rules as br
from wolfrat import idle_rules
from wolfrat import ip_checks as ic
from wolfrat import table_selection
from wolfrat.ban_rules import BanEntry, BanList, KIND_IP, KIND_NAME


# ---- 3.2: a whitelisted NAME never beats a ban on that exact address -------------------

def test_whitelisted_name_does_not_beat_an_exact_address_ban(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.white_value.setText("Ham"); rig.tab._add_white()
    rig.tab.add_value.setText("5.6.7.8"); rig.tab._add_typed()
    rig.poll(("ham", "5.6.7.8"))
    assert [n for n, _w in rig.punts] == ["ham"]


def test_whitelisted_name_still_beats_a_range_and_a_name_ban():
    bans = BanList()
    bans.add(BanEntry(KIND_IP, "5.6.*"))
    bans.add(BanEntry(KIND_NAME, "Ham"))
    bans.add(BanEntry(KIND_NAME, "Ham"), whitelist=True)
    assert bans.check("Ham", "5.6.7.8", NOW) is None
    bans.add(BanEntry(KIND_IP, "9.9.9.9"), whitelist=True)
    bans.add(BanEntry(KIND_IP, "9.9.9.9"))
    assert bans.check("Anyone", "9.9.9.9", NOW) is None        # a whitelisted address beats all


# ---- 3.5: expiries that broke the start ---------------------------------------------------

def test_huge_expiry_refused_and_odd_values_on_disk_repaired():
    for text in ("99999999d", "9999-12-31", "40000d"):
        rows = br.parse_import(f"Troll | x | {text}", now=NOW)
        assert rows[0].entry is None and ("10 years" in rows[0].problem or "not an expiry" in rows[0].problem)
    for value in (float("inf"), 1e18, 8641799913600.0):
        entry = BanEntry.from_json({"kind": "name", "value": "T", "expires_at": value, "added_at": 1e18})
        assert entry.expires_at is None and entry.added_at == 0.0
        assert br.format_expiry(entry.expires_at) == "never"
    assert br.format_expiry(1e18) == "never"


def test_a_ban_file_with_odd_numbers_opens(tmp_path):
    import json
    (tmp_path / "wolfrat_bans.json").write_text(json.dumps({"entries": [
        {"kind": "name", "value": "T", "expires_at": 8641799913600.0, "added_at": 1e18}], "whitelist": []}))
    rig = Rig(tmp_path)
    assert rig.tab.bans.entries[0].expires_at is None


# ---- 3.10: two players with one name -----------------------------------------------------

def test_two_players_one_name_no_address_action_on_either(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.add_value.setText("5.6.7.8"); rig.tab._add_typed()
    rig.poll(("Dale", "5.6.7.8"), ("Dale", "1.1.1.1"))
    assert rig.punts == []
    assert any("Two players share the name Dale" in line for line in rig.logged)
    rig.tab.add_value.setText("Dale"); rig.tab._add_typed()       # a NAME ban removes both
    rig.poll(("Dale", "5.6.7.8"), ("Dale", "1.1.1.1"))
    assert [n for n, _w in rig.punts] == ["Dale", "Dale"]


def test_idle_skips_two_players_with_one_name():
    watch = idle_rules.IdleWatch()
    cfg = idle_rules.IdleConfig(enabled=True, minutes=1)
    players = [{"name": "Dale", "id": "1"}, {"name": "Dale", "id": "2"}]
    events = []
    for second in range(0, 200, 5):
        events += watch.tick(cfg, players, {"Dale": (1, 2, 3)}, set(), NOW + second)
    assert events == []


# ---- 3.9: the idle kick honours the whole whitelist ----------------------------------------

def test_idle_exempts_whitelisted_addresses_ranges_and_wildcards(tmp_path):
    for entry in ("7.7.7.7", "7.7.*", "Reg*"):
        rig = Rig(tmp_path / entry.replace("*", "x"))
        rig.tab.white_value.setText(entry); rig.tab._add_white()
        rig.poll(("Reggie", "7.7.7.7"))
        assert "reggie" in rig.tab._idle_exempt(), entry


# ---- 3.11: a real player's name ending in '*' is exact ------------------------------------

def test_banning_a_name_with_a_star_bans_only_that_name(tmp_path):
    rig = Rig(tmp_path)
    rig.poll(("Tr*", "1.1.1.1"))
    rig.tab.ban_now("Tr*", kind=KIND_NAME)
    rig.poll(("Troy", "2.2.2.2"), ("Trevor", "3.3.3.3"), ("Tr*", "1.1.1.1"))
    assert [n for n, _w in rig.punts] == ["Tr*"]


# ---- 3.12 / 3.13: typed values and export round trip --------------------------------------

def test_clan_tags_can_be_typed_and_round_trip(tmp_path):
    rig = Rig(tmp_path)
    for name in ("[FMJ]Troll", "#1Sniper", ";)Smiley", "//Slash", "Ban Hammer", "a|b"):
        rig.tab.add_value.setText(name); rig.tab._add_typed()
    rig.tab.ban_now("1.2.3.4", kind=KIND_NAME)                  # a player called 1.2.3.4
    values = [(e.kind, e.value) for e in rig.tab.bans.entries]
    assert values == [(KIND_NAME, v) for v in ("[FMJ]Troll", "#1Sniper", ";)Smiley", "//Slash", "Ban Hammer",
                                               "a|b", "1.2.3.4")]
    back = [r.entry for r in br.parse_import(br.export_lines(rig.tab.bans.entries), now=NOW) if r.entry]
    assert [(e.kind, e.value) for e in back] == values


def test_export_keeps_the_time_of_day():
    entry = BanEntry(KIND_NAME, "Short", expires_at=NOW + 3600)
    back = br.parse_import(br.export_lines([entry]), now=NOW)[0].entry
    assert abs(back.expires_at - (NOW + 3600)) < 60 and back.is_live(NOW + 1800)


# ---- 3.14: a clock that jumps for a moment ------------------------------------------------

def test_a_clock_jump_never_wipes_timed_bans(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.bans.add(BanEntry(KIND_NAME, "Troll", added_at=NOW, expires_at=NOW + 30 * 86400))
    rig.tab._clock_seen = (rig.now, time.monotonic())
    rig.tab._purge_paused_until = 0.0                # past the first half hour after start
    rig.now = NOW + 400 * 86400                                   # the clock jumps
    rig.tab._housekeeping()
    rig.now = NOW + 60                                           # and comes back
    rig.tab._housekeeping()
    assert [e.value for e in rig.tab.bans.entries] == ["Troll"]


# ---- 3.15: the announce tick is remembered --------------------------------------------------

def test_announce_tick_survives_a_restart(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.announce_cb.setChecked(False)
    again = rig.build()
    assert again.announce_cb.isChecked() is False


# ---- 3.17: ranges ---------------------------------------------------------------------------

def test_leading_zeros_refused_and_wide_ranges_ask(tmp_path):
    assert "starts with 0" in br.ip_pattern_problem("081.*")
    assert "starts with 0" in br.ip_pattern_problem("81.02.*")
    assert br.ip_pattern_size("0.0.0.0/0") == 2 ** 32
    rig = Rig(tmp_path)
    rig.poll(("Dale", "5.6.7.8"))
    table_selection.ANSWER = False
    rig.tab.add_value.setText("0.0.0.0/0"); rig.tab._add_typed()
    assert rig.tab.bans.entries == []
    assert "Dale" in table_selection.ASKED[-1][1]
    table_selection.ANSWER = True
    rig.tab.add_value.setText("5.6.0.0/16"); rig.tab._add_typed()       # a /16: no question
    assert len(rig.tab.bans.entries) == 1


# ---- 3.19 / 3.20: public lines --------------------------------------------------------------

def test_removal_line_cut_at_a_word():
    line = "Troll removed - banned: aimbot spotted by three admins on two different maps"
    from wolfrat.bans_tab import _fit
    fitted = _fit(line)
    assert len(fitted) <= 59 and fitted.endswith("...") and " t..." not in fitted


def test_idle_warning_at_one_minute_says_no_zero():
    first, _second = idle_rules.warn_lines("Reggie", 0)
    assert "0 min" not in first and first.startswith("Reggie")
    long_name = "A" * 32
    for line in idle_rules.warn_lines(long_name, 9) + [idle_rules.kick_text(long_name, 10)]:
        assert len(line) <= 50 and line.endswith(("min", "seconds"))


# ---- 3.21 / 3.22 ----------------------------------------------------------------------------

def test_name_plus_ip_with_no_address_says_so_and_whitelisted_ban_warns(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.ban_now("Ghost", kind="both")
    assert any("banned by name only" in line for line in rig.logged)
    rig.tab.white_value.setText("Reg*"); rig.tab._add_white()
    rig.tab.add_value.setText("Reggie"); rig.tab._add_typed()
    assert any("covered by the whitelist" in line for line in rig.logged)


# ---- 3.23: the look-up cache is pruned -------------------------------------------------------

def test_old_verdicts_are_dropped():
    cache = ic.VerdictCache()
    cache.put(ic.Verdict("1.1.1.1", NOW - 400 * 86400))
    cache.put(ic.Verdict("2.2.2.2", NOW - 86400))
    assert cache.prune(NOW) == 1
    assert [v["ip"] for v in cache.to_json()["verdicts"]] == ["2.2.2.2"]


# ---- 3.8: the history is not written every 5 seconds -----------------------------------------

def test_history_written_on_a_real_change_not_every_poll(tmp_path, monkeypatch):
    rig = Rig(tmp_path)
    writes = []
    real = br  # noqa: F841
    from wolfrat import safe_store
    original = safe_store.save

    def counting(path, data, **kw):
        if str(path).endswith("wolfrat_player_history.json"):
            writes.append(1)
        return original(path, data, **kw)
    monkeypatch.setattr(safe_store, "save", counting)
    rig.poll(("Dale", "1.1.1.1"))                 # a new name: written
    first = len(writes)
    for _ in range(10):
        rig.poll(("Dale", "1.1.1.1"))             # only 'last seen' moves: not written
    assert first >= 1 and len(writes) == first
    rig.tab.shutdown()                            # at close: written
    assert len(writes) == first + 1
