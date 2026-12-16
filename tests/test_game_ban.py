"""The game's own ban (JO's PLAYER BAN) with a WolfRAT ban, only when it is
safe (Dale 2026-12-16, review-1215 retail-ban; wolfrat/game_ban.py).

The fake retail server answers PLAYER BAN the way the real one does
(Kong.c CAdminServer PLAYER handler @0x403EF0, L39113-39187):
  NovaWorld player:  'OK - Banned Player #n "name".' + 'OK - Player Banned.'
  LAN / TAC player:  'ERROR - Player #n "name" doesn't have a PCID.'
"""
import json
import os
import struct
import sys

import pytest

pytest.importorskip("PyQt6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from tests.test_server_manager import FakeSession  # noqa: E402
from wolfrat import game_ban, jo_players  # noqa: E402
from wolfrat import ban_rules as br  # noqa: E402
from wolfrat.admin_commands import AdminOperation, PlayerEntry  # noqa: E402
from wolfrat.admin_session import CommandResult  # noqa: E402
from wolfrat.bans_tab import BansTab  # noqa: E402
from wolfrat.jo_players import SlotInfo  # noqa: E402
from wolfrat.protocol import ServerManager  # noqa: E402

_app = QApplication.instance() or QApplication(sys.argv[:1])
NOW = 1_800_000_000.0
ALICE = 12                                  # FakeSession's player: PlayerEntry(12, "Alice", 1)
REAL_ID = "A-MM-WXXIB2"                     # the game's own example (banlist.txt header)


# ---- the fake retail server ---------------------------------------------------------
class RetailSession(FakeSession):
    """FakeSession, answering PLAYER BAN as a retail server does."""

    answer = "novaworld"

    def execute(self, spec, **schedule):
        if spec.operation is not AdminOperation.PLAYER_BAN:
            return super().execute(spec, **schedule)
        self.connected = True
        self.specs.append(spec)
        self.schedules.append(schedule)
        number = spec.identity.key
        if self.answer == "timeout":
            from concurrent.futures import Future
            future = Future()
            future.set_exception(TimeoutError(f"timed out: PLAYER BAN {number}"))
            return future
        if self.answer in ("novaworld", "kicked_only"):
            # The game punts the player (code 33) after its ban.
            result = super().execute(spec, **schedule)
            self.specs.pop(); self.schedules.pop()
            replies = (("OK - Banned Player #%d \"Alice\"." % number,) if self.answer == "novaworld" else ()) \
                + ("OK - Player Banned.",)
            return _done(CommandResult(spec.operation, replies, True, result.result().value))
        words = {"no_pcid": "ERROR - Player #%d \"Alice\" doesn't have a PCID.",
                 "not_connected": "ERROR - Player #%d \"Alice\" not connected to a network."}[self.answer]
        return _done(CommandResult(spec.operation, (words % number,), False))


def _done(value):
    from concurrent.futures import Future
    future = Future()
    future.set_result(value)
    return future


def manager(answer="novaworld"):
    sessions = []

    def factory(*args, **kwargs):
        session = RetailSession(*args, **kwargs)
        session.answer = answer
        sessions.append(session)
        return session

    server = ServerManager(session_factory=factory, verification_attempts=3, verification_delay=0)
    ok, _ = server.connect("127.0.0.1", 4000, "admin", "pw")
    assert ok
    server.stop_polling()
    server.refresh_players().result(timeout=2)
    session = sessions[-1]
    session.specs.clear()
    return server, session


def sent(session):
    """The commands that change something, in order (readbacks left out)."""
    return [spec.text for spec in session.specs if spec.mutating]


# ---- the Bans tab on a fake memory reader ----------------------------------------------
class Reader:
    def __init__(self, folder, slots=(), available=True):
        self.folder, self.slots, self.available, self.status = folder, list(slots), available, "fake"

    def read(self):
        return list(self.slots) if self.available else []

    def exe_path(self):
        return os.path.join(str(self.folder), "Jointops.exe")


def slots(alice_id=REAL_ID, *others):
    return [SlotInfo(0, "Host", "", server_id=0),
            SlotInfo(1, "Alice", "5.6.7.8", server_id=ALICE, pcid=alice_id)] + [
        SlotInfo(2 + i, name, "9.9.9.%d" % i, server_id=20 + i, pcid=pcid) for i, (name, pcid) in enumerate(others)]


class Rig:
    def __init__(self, folder, *, answer="novaworld", reader_slots=None, available=True):
        self.folder = folder
        self.logged, self.punts, self.kicks = [], [], []
        self.reader = Reader(folder, slots() if reader_slots is None else reader_slots, available)
        self.tab = BansTab(str(folder), punt=lambda p, why: self.punts.append((p["name"], why)),
                           announce=lambda _t: None, log=self.logged.append, reader=self.reader,
                           clock=lambda: NOW, admin_name="Dale",
                           kick_after_ban=lambda p, why, expiry: self.kicks.append((p["name"], why, expiry)))
        self.server, self.session = manager(answer)
        self.server._bans_tab = self.tab

    def poll(self):
        self.tab.on_players([{"id": str(s.server_id), "name": s.name, "team": "1", "class": "R",
                              "kills": "0", "deaths": "0", "ping": "20"}
                             for s in self.reader.read() if s.server_id])

    def ban(self, expiry="", kind="both"):
        self.poll()
        self.tab.ban_now("Alice", reason="cheating", kind=kind, expiry=expiry)
        future = game_ban.kick_after_ban(self.server, PlayerEntry(ALICE, "Alice", 1, revision=3),
                                         "cheating", expiry=expiry)
        return future.result(timeout=5)

    def game_lines(self):
        return [line for line in self.logged if "game" in line or "account ID" in line]


# ---- the rules on their own -----------------------------------------------------------
@pytest.mark.parametrize("pcid, bad", [
    (REAL_ID, False), ("A-WC-WXXIAD", False), ("", True), ("   ", True), ("0000000", True),
    ("0-00-000000", True), ("AAAAAA", True), ("aAaA", True), ('A-"B', True), ("A\x01B", True),
    ("X" * 200, True), ("é-1", True)])
def test_what_counts_as_a_real_account_id(pcid, bad):
    assert bool(game_ban.id_problem(pcid)) is bad


def test_banlist_txt_is_read_as_the_game_writes_it():
    text = ('// NovaLogic Ban List File\r\n// BAN "A-MM-WXXIB2" "Knightmare"\r\nVERSION 1\r\n\r\n'
            'BAN "A-ZZ-1" "Troll"\r\nBAN "B-YY-2"\r\n')
    assert game_ban.parse_banlist(text) == [("A-ZZ-1", "Troll"), ("B-YY-2", "")]


def _check(**kw):
    args = dict(readable=True, record=game_ban.Record(), banlist=[], permanent=True, whitelisted=False)
    args.update(kw)
    return game_ban.check(ALICE, "Alice", args.pop("slots", slots()), **args)


def test_the_check_passes_only_a_lone_real_account_id():
    assert _check() == game_ban.Check(True, pcid=REAL_ID)


@pytest.mark.parametrize("kw, words", [
    (dict(permanent=False), "can never run out"),
    (dict(whitelisted=True), "whitelist"),
    (dict(readable=False), "can't read the server"),
    (dict(record=game_ban.Record(enabled=False)), "switched off"),
    (dict(slots=slots("")), "no account ID"),
    (dict(slots=slots("00000000")), "can't be trusted"),
    (dict(slots=slots(REAL_ID, ("Bob", REAL_ID))), "Bob on the server has the same account ID"),
    (dict(slots=slots(REAL_ID, ("Bob", REAL_ID.lower()))), "same account ID"),     # the game ignores case
    (dict(slots=[SlotInfo(1, "Alice", "", server_id=ALICE, pcid=REAL_ID),
                 SlotInfo(2, "Alice", "", server_id=ALICE, pcid="B-XX-2")]), "more than one slot"),
    (dict(slots=[SlotInfo(1, "Bob", "", server_id=ALICE, pcid=REAL_ID)]), "another name"),
    (dict(slots=[SlotInfo(0, "Host", "", server_id=0)]), "not found"),
    (dict(banlist=[(REAL_ID, "Bob")]), "banlist.txt already has"),
])
def test_the_check_refuses_anything_that_could_hit_someone_else(kw, words):
    verdict = _check(**kw)
    assert not verdict.ok and words in verdict.why


def test_an_account_id_seen_under_another_name_is_never_banned():
    record = game_ban.Record()
    record.observe([SlotInfo(3, "Bob", "", server_id=3, pcid=REAL_ID)], NOW)   # yesterday, as Bob
    verdict = _check(record=record)
    assert not verdict.ok and "seen before as Bob" in verdict.why
    # the same name again is fine, and a banlist line for the same name too
    record2 = game_ban.Record()
    record2.observe(slots(), NOW)
    assert _check(record=record2, banlist=[(REAL_ID, "alice")]).ok


@pytest.mark.parametrize("replies, accepted, kind", [
    (('OK - Banned Player #12 "Alice".', "OK - Player Banned."), True, game_ban.BANNED),
    (("OK - Player Banned.",), True, game_ban.KICKED_ONLY),
    (('ERROR - Player #12 "Alice" doesn\'t have a PCID.',), False, game_ban.NO_PCID),
    (('ERROR - Player #12 "Alice" not connected to a network.',), False, game_ban.OTHER),
    (("ERROR - Player Not Found.",), False, game_ban.OTHER),
    ((), True, game_ban.OTHER),
])
def test_the_games_answers(replies, accepted, kind):
    result = CommandResult(AdminOperation.PLAYER_BAN, replies, accepted)
    assert game_ban.classify(result, None)[0] == kind
    assert game_ban.classify(None, TimeoutError("timed out"))[0] == game_ban.OTHER


def test_the_record_keeps_ids_names_and_game_bans_across_a_restart():
    record = game_ban.Record()
    assert record.observe(slots(REAL_ID, ("Bob", "B-XX-2"), ("Lan", "")), NOW)
    assert not record.observe(slots(REAL_ID, ("Bob", "B-XX-2")), NOW + 5)      # nothing new
    record.note_banned(REAL_ID, "Alice", NOW)
    again = game_ban.Record.from_json(json.loads(json.dumps(record.to_json())))
    assert again.other_names(REAL_ID, "Bob") == ["Alice"] and again.other_names("b-xx-2", "Bob") == []
    assert again.game_banned("alice") and not again.game_banned("Bob") and again.enabled
    assert game_ban.Record.from_json({"enabled": False, "seen": [{"pcid": "0000"}, "junk"]}).enabled is False


# ---- the memory read: the admin port's number and the account ID ----------------------
class FakeMemory:
    def __init__(self):
        self.regions = {}

    def put(self, address, data):
        self.regions[address] = bytearray(data)

    def read(self, address, size):
        for base, data in self.regions.items():
            if base <= address and address + size <= base + len(data):
                return bytes(data[address - base:address - base + size])
        raise OSError("unreadable")

    def close(self):
        pass


def test_the_reader_takes_the_number_from_slot_20_and_the_id_from_the_network_player():
    mem = FakeMemory()
    base, net = 0x01000000, 0x05000000
    mem.put(jo_players.CAPACITY_VA, struct.pack("<I", 3))
    mem.put(jo_players.SLOTPTR_VA, struct.pack("<I", base))
    table = bytearray(3 * jo_players.SLOT_STRIDE)
    for index, (number, name, netplayer) in enumerate([(0, b"Host", 0), (12, b"Alice", net),
                                                        (7, b"Lan", net + 0x1000)]):
        slot = index * jo_players.SLOT_STRIDE
        table[slot + 4] = 1
        table[slot + 20:slot + 24] = struct.pack("<i", number)
        table[slot + 28:slot + 32] = struct.pack("<I", netplayer)
        table[slot + 40:slot + 40 + len(name)] = name
    mem.put(base, table)
    player = bytearray(0x1000)
    player[196:200] = bytes([5, 6, 7, 8])
    player[592:592 + len(REAL_ID) + 1] = REAL_ID.encode() + b"\0"
    mem.put(net, player)
    mem.put(net + 0x1000, bytes(0x1000))                     # a LAN player: empty account ID
    reader = jo_players.LocalServerPlayers(find=lambda: [4242], open_memory=lambda _pid: mem)
    found = reader.read()
    assert [(s.name, s.server_id, s.pcid, s.ip) for s in found] == [
        ("Host", 0, "", ""), ("Alice", 12, REAL_ID, "5.6.7.8"), ("Lan", 7, "", "")]
    assert found[1] == SlotInfo(1, "Alice", "5.6.7.8")       # older callers' equality is unchanged


# ---- end to end: the fake retail server --------------------------------------------------
def test_novaworld_player_gets_the_games_ban_and_no_second_punt(tmp_path):
    rig = Rig(tmp_path)
    result = rig.ban()
    assert sent(rig.session) == ["PLAYER BAN 12"]                       # the game kicks: no PLAYER PUNT
    assert result.accepted is True and result.verified is True
    assert any("also banned by the game (account ID A-MM-WXXIB2)" in line for line in rig.logged)
    assert [(e.kind, e.value) for e in rig.tab.bans.entries] == [("name", "Alice"), ("ip", "5.6.7.8")]
    assert rig.tab.game_bans.game_banned("Alice")
    saved = json.load(open(tmp_path / game_ban.GAME_BANS_FILE))
    assert saved["game_bans"][0]["pcid"] == REAL_ID and saved["enabled"] is True
    # Unban in WolfRAT: the owner is told how to lift the game's ban too.
    rig.tab.unban("Alice")
    assert "delete the line with Alice from banlist.txt" in rig.logged[-1]


def test_lan_tac_player_same_commands_as_before_and_one_log_line(tmp_path):
    rig = Rig(tmp_path, reader_slots=slots(""))                         # LAN / TAC: no account ID
    rig.ban()
    plain, plain_session = manager("no_pcid")
    plain.punt_player(PlayerEntry(ALICE, "Alice", 1, revision=3), "cheating").result(timeout=5)
    assert sent(rig.session) == sent(plain_session) == ["PLAYER PUNT 12"]
    assert "Alice: game's own ban not used - no account ID on this server (a LAN / TAC server), so " \
        "only WolfRAT's list is used" in rig.logged[-1]
    assert len([line for line in rig.logged if "no account ID" in line]) == 1
    assert not os.path.exists(tmp_path / game_ban.GAME_BANS_FILE)          # nothing kept on LAN


def test_lan_server_answering_no_pcid_falls_back_to_the_plain_punt(tmp_path):
    """Memory showed an ID but the server says 'no PCID' (the brief's LAN case):
    the same punt as before, plus that one PLAYER BAN, and one log line."""
    rig = Rig(tmp_path, answer="no_pcid")
    result = rig.ban()
    assert sent(rig.session) == ["PLAYER BAN 12", "PLAYER PUNT 12"]
    assert result.accepted is True
    assert len([line for line in rig.logged if "no account ID on this server (LAN / TAC)" in line]) == 1
    assert not rig.tab.game_bans.game_banned("Alice")


@pytest.mark.parametrize("answer, words", [("not_connected", "did not go through"),
                                           ("timeout", "did not go through")])
def test_any_other_answer_or_no_answer_falls_back_to_the_plain_punt(tmp_path, answer, words):
    rig = Rig(tmp_path, answer=answer)
    rig.ban()
    assert sent(rig.session)[-1] == "PLAYER PUNT 12"
    assert sent(rig.session).count("PLAYER PUNT 12") == 1
    assert any(words in line for line in rig.logged)


def test_game_kicked_but_kept_no_ban_is_not_punted_again(tmp_path):
    rig = Rig(tmp_path, answer="kicked_only")
    rig.ban()
    assert sent(rig.session) == ["PLAYER BAN 12"]
    assert any("did not keep its own ban" in line for line in rig.logged)


@pytest.mark.parametrize("setup, words", [
    (dict(reader_slots=slots(REAL_ID, ("Bob", REAL_ID))), "same account ID"),
    (dict(available=False), "can't read the server"),
    (dict(reader_slots=slots("00000000")), "can't be trusted"),
])
def test_unsafe_ids_get_only_the_plain_punt(tmp_path, setup, words):
    rig = Rig(tmp_path, **setup)
    rig.ban()
    assert sent(rig.session) == ["PLAYER PUNT 12"]
    assert any(words in line for line in rig.logged)


def test_timed_bans_whitelist_and_the_tick_box_keep_the_plain_punt(tmp_path):
    rig = Rig(tmp_path)
    rig.ban(expiry="1d")
    assert sent(rig.session) == ["PLAYER PUNT 12"]
    rig = Rig(tmp_path / "w")
    rig.tab.bans.add(br.BanEntry(br.KIND_NAME, "Alice", "", "Dale", NOW, None), whitelist=True)
    rig.ban()
    assert sent(rig.session) == ["PLAYER PUNT 12"]
    rig = Rig(tmp_path / "off")
    rig.tab.game_ban_cb.setChecked(False)
    rig.ban()
    assert sent(rig.session) == ["PLAYER PUNT 12"]
    reloaded = Rig(tmp_path / "off")
    assert reloaded.tab.game_ban_cb.isChecked() is False                # the owner's choice is kept


def test_banlist_txt_with_that_id_under_another_name_stops_it(tmp_path):
    (tmp_path / "banlist.txt").write_text('VERSION 1\r\nBAN "%s" "Bob"\r\n' % REAL_ID)
    rig = Rig(tmp_path)
    rig.ban()
    assert sent(rig.session) == ["PLAYER PUNT 12"]
    assert any("banlist.txt already has" in line for line in rig.logged)


def test_an_id_seen_earlier_with_another_name_stops_it(tmp_path):
    rig = Rig(tmp_path)
    rig.reader.slots = [SlotInfo(1, "Bob", "", server_id=3, pcid=REAL_ID)]
    rig.tab.on_players([{"id": "3", "name": "Bob", "team": "1", "class": "R", "kills": "0",
                         "deaths": "0", "ping": "20"}])
    rig.reader.slots = slots()
    rig.ban()
    assert sent(rig.session) == ["PLAYER PUNT 12"]
    assert any("seen before as Bob" in line for line in rig.logged)


def test_the_ban_buttons_hand_the_kick_and_its_length_to_the_main_window(tmp_path):
    rig = Rig(tmp_path)
    rig.tab.on_players([{"id": str(ALICE), "name": "Alice", "team": "1", "class": "R", "kills": "0",
                         "deaths": "0", "ping": "20"}])
    rig.tab.online_table.selectRow(0)
    rig.tab.online_reason.setText("aimbot")
    rig.tab._ban_selected("both")
    assert rig.kicks == [("Alice", "Banned: aimbot", "")] and rig.punts == []


def test_no_bans_tab_means_the_plain_punt():
    server, session = manager()
    game_ban.kick_after_ban(server, PlayerEntry(ALICE, "Alice", 1, revision=3), "x").result(timeout=5)
    assert sent(session) == ["PLAYER PUNT 12"]
