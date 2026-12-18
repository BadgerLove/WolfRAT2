"""The lag comp shot log (helper version 10 = block version 9, 2026-12-17).

A DIAGNOSTIC test build: the helper only ADDS a per-shot log after its version 8
block (every older offset unchanged) - a header at 51,132 .. 51,200 and a ring of
1,024 records of 184 bytes at 51,200. WolfRAT switches it on with the helper
(shot_log_mode 1), drains the ring on each poll and appends the records to
wolfrat_lag_comp_shots.jsonl. An older helper (no ring) and an older WolfRAT
(never sets the mode) both keep working as before.

Layout source: wolfrat-vault/Development/Lag Comp v10 - Shot Log Report.md (and
the helper's own _Static_asserts in Jointops_64Hz/lagcomp/payload-v10/payload.c)."""

import ctypes
import json
import os
import struct

import pytest

from wolfrat import lag_comp as lc
from tests.test_lag_comp_switch import (  # noqa: F401  (server is a fixture)
    BLOCK_OFFSET, MINE, MINE_BASE, OTHER, OTHER_BASE, PID, FakeServer, helper_block, server,
    wraps)

HEADER = [("shot_log_mode", 51132), ("shot_log_cap", 51136), ("shot_log_rec_size", 51140),
          ("shot_log_offset", 51144), ("shot_log_head", 51148), ("shot_log_read", 51152),
          ("shot_log_dropped", 51156), ("shot_log_skipped", 51160),
          ("shot_log_sampled_out", 51164), ("shot_log_seen", 51168), ("reserved9", 51188)]
RECORD = [("seq", 0), ("tick", 4), ("time_ms", 8), ("kind", 12), ("shooter_slot", 16),
          ("target_slot", 20), ("shooter_entity", 24), ("target_entity", 28),
          ("shooter_ping", 32), ("target_ping", 36), ("rewind_q8", 40), ("rewind_ms", 44),
          ("extra_ms", 48), ("tick_us", 52), ("dist_mm", 56), ("shift_mm", 60),
          ("shift_state", 72), ("tgt_move_mm", 76), ("tgt_dz8_mm", 88),
          ("tgt_live_minus_table_mm", 92), ("sht_move_mm", 104), ("miss_live_mm", 116),
          ("miss_rew_mm", 120), ("ammo_flags", 124), ("step_mm", 128), ("bullet_radius_mm", 132),
          ("wall_mm", 136), ("tgt_flags", 140), ("sht_flags", 144), ("tgt_move_order", 148),
          ("sht_move_order", 152), ("fixes", 156), ("answers", 160), ("plain_victim", 164),
          ("decided_victim", 168), ("candidates", 172), ("near_count", 176), ("reserved", 180)]
RING_AT, REC, CAP = 51200, 184, 1024


def record(n, kind=1, shooter=3, target=5, **fields):
    r = lc.ShotRecord.example_for_tests()
    r.seq, r.kind, r.shooter_slot, r.target_slot = n + 1, kind, shooter, target
    r.tick = 1000 + n
    for k, v in fields.items():
        setattr(r, k, v)
    return r


def v9_raw(base, records=(), head=None, read=0, cap=CAP, rsize=REC, offset=RING_AT, size=None,
           players=None, **fields):
    """A version 9 helper block WITH its ring, as bytes. records = [(number, ShotRecord)]."""
    b = helper_block(base, version=9, **fields)
    b.shot_log_cap, b.shot_log_rec_size, b.shot_log_offset = cap, rsize, offset
    total = offset + cap * rsize if cap and rsize else lc._V9_SIZE
    b.size = total if size is None else size
    b.shot_log_head = head if head is not None else (max((n for n, _ in records), default=-1) + 1)
    b.shot_log_read = read
    for slot, (name, entity) in (players or {}).items():
        b.players[slot].name = name.encode("latin-1")
        b.players[slot].entity = entity
    raw = bytearray(max(total, lc._V9_SIZE))
    raw[:ctypes.sizeof(b)] = bytes(b)
    for n, rec in records:
        at = offset + (n % cap) * rsize
        raw[at:at + REC] = bytes(rec)
    return raw


def put_v9(server, raw, name=MINE, base=MINE_BASE, on=True):
    server.helpers[name] = base
    server.regions[base + BLOCK_OFFSET] = raw
    if on:
        server.point_calls_at(wraps(base))
    return base + BLOCK_OFFSET


def u32(server, name, field):
    return struct.unpack("<I", server.read(server.helpers[name] + BLOCK_OFFSET + lc._OFF[field], 4))[0]


PLAYERS = {3: ("elk road", 0x0D550000), 5: ("Dale", 0x0D560000)}


# ------------------------------------------------------------------ layout
def test_the_block_layout_matches_the_helpers():
    assert lc.VERSION == 10
    assert [(k, lc._OFF[k]) for k, _ in HEADER] == HEADER
    assert lc._V8_SIZE == 51132 and lc._V9_SIZE == lc.SHARED_SIZE == 51200
    assert lc.ctypes.sizeof(lc._Shared._fields_[-1][1]) == 12           # reserved9[3]
    # The ring is not in _Shared: a poll reads 51,200 bytes, not 239,616.
    assert lc.ctypes.sizeof(lc._Shared) == 51200
    assert [(k, getattr(lc.ShotRecord, k).offset) for k, _ in RECORD] == RECORD
    assert lc.ctypes.sizeof(lc.ShotRecord) == REC
    assert lc.SHOT_KINDS == {1: "LOST", 2: "GAINED", 3: "ALLMISS", 4: "HIT"}


def test_a_version_9_header_is_read_and_older_blocks_have_none():
    b = helper_block(MINE_BASE, version=9)
    b.size = RING_AT + CAP * REC
    b.shot_log_mode, b.shot_log_cap, b.shot_log_rec_size, b.shot_log_offset = 1, CAP, REC, RING_AT
    b.shot_log_head, b.shot_log_read, b.shot_log_dropped = 77, 70, 3
    b.shot_log_skipped, b.shot_log_sampled_out = 40, 15
    b.shot_log_seen[:] = [0, 20, 30, 44, 16]
    _, s = lc.parse_stats(bytes(b), now_ticks=5000)
    assert s.has_v8 and s.has_v9                                       # an older WolfRAT: v8
    assert (s.shot_log_mode, s.shot_log_cap, s.shot_log_rec_size, s.shot_log_offset) == (
        1, CAP, REC, RING_AT)
    assert (s.shot_log_head, s.shot_log_read, s.shot_log_dropped, s.shot_log_skipped,
            s.shot_log_sampled_out) == (77, 70, 3, 40, 15)
    assert s.shot_log_seen == [0, 20, 30, 44, 16] and s.block_size == RING_AT + CAP * REC
    # A pending "start counting again" does not clear the log (the helper's does not either).
    b.reset_seq, b.seen_reset_seq = 2, 1
    _, s = lc.parse_stats(bytes(b), now_ticks=5000)
    assert s.shot_log_head == 77 and s.shot_log_seen == [0, 20, 30, 44, 16]
    # A version 8 helper's block (51,132 bytes): no shot log, whatever lies past its end.
    b.version, b.size = 8, 51132
    _, s = lc.parse_stats(bytes(b), now_ticks=5000)
    assert s.has_v8 and not s.has_v9 and s.shot_log_head == 0 and s.shot_log_seen == []
    # Says 9 but is not that big (or a short read): version 8.
    b.version, b.size = 9, 51132
    _, s = lc.parse_stats(bytes(b), now_ticks=5000)
    assert s.has_v8 and not s.has_v9
    b.size = RING_AT + CAP * REC
    _, s = lc.parse_stats(bytes(b)[:51132], now_ticks=5000)
    assert s.has_v8 and not s.has_v9


# ------------------------------------------------------- switching it on
def test_switching_on_records_and_switching_off_stops(server):
    server.loadable[MINE] = helper_block(MINE_BASE, version=9)
    state = lc.turn_on(PID, server, "", lc.Settings())
    assert state.on and state.stats.has_v9
    assert u32(server, MINE, "shot_log_mode") == lc.SHOT_LOG_ON
    assert u32(server, MINE, "enabled") == 1
    lc.apply_settings(PID, lc.Settings(observe=True), MINE)
    assert u32(server, MINE, "shot_log_mode") == lc.SHOT_LOG_ON           # Watch records too
    lc.turn_off(PID, server)
    assert u32(server, MINE, "shot_log_mode") == lc.SHOT_LOG_OFF


def test_taking_over_from_an_older_helper_records_and_leaves_its_memory_alone(server):
    """'It is on from another WolfRAT version - moving it to this one': the older
    helper (version 8, 51,132 bytes) is never written past its end; ours records."""
    server.add_helper(OTHER, OTHER_BASE, version=8, enabled=1)
    server.point_calls_at(wraps(OTHER_BASE))
    before = lc.server_state(PID, MINE)
    assert before.kind == lc.OLD and not before.stats.has_v9
    server.loadable[MINE] = helper_block(MINE_BASE, version=9)
    state = lc.turn_on(PID, server, "", lc.Settings())
    assert state.on and server.targets() == wraps(MINE_BASE)
    assert u32(server, MINE, "shot_log_mode") == lc.SHOT_LOG_ON
    assert len(server.regions[OTHER_BASE + BLOCK_OFFSET]) == 51132     # nothing appended
    lc.turn_off(PID, server)                                           # both helpers written Off
    assert u32(server, MINE, "shot_log_mode") == lc.SHOT_LOG_OFF
    assert len(server.regions[OTHER_BASE + BLOCK_OFFSET]) == 51132


def test_an_older_helper_keeps_working_with_this_wolfrat(server):
    """A version 8 helper loaded by this WolfRAT (another install's file): on and off
    as before, and the drain takes nothing and writes nothing."""
    server.loadable[MINE] = helper_block(MINE_BASE, version=8)
    state = lc.turn_on(PID, server, "", lc.Settings())
    assert state.on and state.stats.has_v8 and not state.stats.has_v9
    assert len(server.regions[MINE_BASE + BLOCK_OFFSET]) == 51132
    drain = lc.drain_shot_log(PID, state, server)
    assert drain.records == [] and drain.cap == 0 and drain.problem == ""
    assert lc.turn_off(PID, server).kind == lc.STOCK


# ------------------------------------------------------------------ drain
def test_the_drain_takes_the_new_records_and_moves_the_read_index(server):
    recs = [(n, record(n)) for n in range(3)]
    put_v9(server, v9_raw(MINE_BASE, recs, players=PLAYERS, shot_log_mode=1, enabled=1))
    state = lc.server_state(PID, MINE)
    assert state.on and state.stats.has_v9 and state.stats.shot_log_head == 3
    drain = lc.drain_shot_log(PID, state, server)
    assert [r.seq for r in drain.records] == [1, 2, 3] and drain.problem == ""
    assert drain.names == {3: "elk road", 5: "Dale"} and drain.entities[5] == 0x0D560000
    assert u32(server, MINE, "shot_log_read") == 3 and drain.read_after == 3
    # Nothing new: nothing taken, nothing written.
    writes = []
    real_write = server.write
    server.write = lambda a, d: (writes.append(a), real_write(a, d))
    again = lc.drain_shot_log(PID, lc.server_state(PID, MINE), server)
    assert again.records == [] and writes == []


def test_the_drain_wraps_round_the_ring_and_keeps_the_limit(server):
    cap = 8
    recs = [(n, record(n)) for n in range(6, 13)]                       # 6 .. 12: idx 6,7,0..4
    put_v9(server, v9_raw(MINE_BASE, recs, head=13, read=6, cap=cap, players=PLAYERS))
    drain = lc.drain_shot_log(PID, lc.server_state(PID, MINE), server, limit=5)
    assert [r.seq for r in drain.records] == [7, 8, 9, 10, 11]
    assert u32(server, MINE, "shot_log_read") == 11
    drain = lc.drain_shot_log(PID, lc.server_state(PID, MINE), server)
    assert [r.seq for r in drain.records] == [12, 13] and u32(server, MINE, "shot_log_read") == 13


def test_the_drain_stops_at_a_record_that_is_not_whole(server):
    bad = record(1)
    bad.seq = 0                                                         # still being filled
    put_v9(server, v9_raw(MINE_BASE, [(0, record(0)), (1, bad), (2, record(2))], players=PLAYERS))
    drain = lc.drain_shot_log(PID, lc.server_state(PID, MINE), server)
    assert [r.seq for r in drain.records] == [1] and "not whole" in drain.problem
    assert u32(server, MINE, "shot_log_read") == 1


@pytest.mark.parametrize("cap, rsize, offset, size", [
    (0, REC, RING_AT, None),                       # no ring
    (CAP, 100, RING_AT, None),                     # records smaller than this WolfRAT's
    (CAP, REC, 51100, None),                       # the ring over the header
    (CAP, REC, RING_AT, RING_AT + 10 * REC),       # the ring past the block's end
])
def test_a_ring_that_does_not_look_right_is_left_alone(server, cap, rsize, offset, size):
    put_v9(server, v9_raw(MINE_BASE, [], head=3, cap=cap, rsize=rsize, offset=offset, size=size))
    writes = []
    real_write = server.write
    server.write = lambda a, d: (writes.append(a), real_write(a, d))
    drain = lc.drain_shot_log(PID, lc.server_state(PID, MINE), server)
    assert drain.records == [] and "does not look right" in drain.problem and writes == []


def test_a_read_index_far_behind_starts_again_at_the_head(server):
    put_v9(server, v9_raw(MINE_BASE, [], head=5000, read=10))
    drain = lc.drain_shot_log(PID, lc.server_state(PID, MINE), server)
    assert drain.records == [] and "starts again" in drain.problem
    assert u32(server, MINE, "shot_log_read") == 5000


def test_the_drain_reads_only_this_builds_helper_while_it_is_on(server, monkeypatch):
    put_v9(server, v9_raw(OTHER_BASE, [(0, record(0))]), name=OTHER, base=OTHER_BASE)
    other = lc.server_state(PID, MINE)                                 # another WolfRAT's v10
    assert other.kind == lc.OLD and other.stats.has_v9
    assert lc.drain_shot_log(PID, other, server).records == []
    assert u32(server, OTHER, "shot_log_read") == 0                     # its owner drains it

    def no_process(*a, **k):
        raise AssertionError("the server must not be opened")
    monkeypatch.setattr(lc, "ServerProcess", no_process)
    assert lc.drain_shot_log(PID, None, server).records == []
    assert lc.drain_shot_log(PID, lc.State(lc.STOCK), server).records == []
    on_v8 = lc.State(lc.ON, shared=0x1000, stats=lc.Stats(has_v8=True))
    assert lc.drain_shot_log(PID, on_v8, server).records == []


def test_the_drain_through_the_real_reader_on_this_process():
    """Building.md: one test through the REAL ServerProcess on a process the test
    owns (this one), reading and writing a block laid out as the helper's."""
    cap = 16
    raw = v9_raw(0, [(n, record(n)) for n in range(4)], cap=cap, players=PLAYERS)
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(bytes(raw))
    address = ctypes.addressof(buf)
    stats = lc.parse_stats(bytes(raw[:lc.SHARED_SIZE]))[1]
    state = lc.State(lc.ON, shared=address, stats=stats)
    with lc.ServerProcess(os.getpid()) as memory:
        drain = lc.drain_shot_log(os.getpid(), state, memory)
    assert [r.seq for r in drain.records] == [1, 2, 3, 4]
    assert drain.names == {3: "elk road", 5: "Dale"}
    assert struct.unpack_from("<I", bytes(buf), lc._OFF["shot_log_read"])[0] == 4


# -------------------------------------------------------- the jsonl line
def test_a_record_as_a_json_line():
    r = lc.ShotRecord.example_for_tests()
    names = {3: "elk road", 5: "Dale"}
    epoch = 1766007000.25
    line = lc.shot_record_json(r, names, 4321, epoch, list(lc.WHATIF_OFFSETS),
                               {3: 0x0D550000, 5: 0x0D560000})
    d = json.loads(line)
    assert d["kind"] == "LOST" and d["shooter"] == "elk road" and d["target"] == "Dale"
    assert d["names_sure"] is True and d["pid"] == 4321 and d["epoch"] == 1766007000.25
    assert d["time"].endswith(".250") and d["seq"] == 1 and d["tick"] == 5000
    assert (d["shooter_ping"], d["target_ping"], d["rewind_ms"], d["extra_ms"]) == (141, 40, 211, 70)
    assert d["shift_mm"] == [-120, 40, 0] and d["shift_state"] == "moved"
    assert d["target_move_mm"] == [8, 30, 120] and d["target_dz8_mm"] == 0
    assert d["shooter_move_mm"] == [0, 0, None]                          # -1 = no history
    assert d["wall_mm"] is None and d["target_ai"] is False
    assert d["target_stance"] == "crouch" and d["shooter_stance"] == "stand"
    assert d["fixes"] == ["hitfix"] and d["fixes_raw"] == 0x80
    assert d["answers"] == {"plain": True, "decided": False, "no_rewind": True,
                            "what_if": [True] + [False] * 7, "tune": None}
    assert d["plain_victim"] == {"slot": 5, "name": "Dale", "dead": False, "ai": False}
    assert d["decided_victim"] is None and d["candidates"] == 1
    assert d["what_if_offsets"][0] is None and d["what_if_offsets"][1] == -80
    # The slot holds someone else by the time it is drained: the name is marked unsure.
    d = json.loads(lc.shot_record_json(r, names, 1, epoch, None, {3: 0x0D550000, 5: 0x1234}))
    assert d["names_sure"] is False and "what_if_offsets" not in d
    # An AI target (no human flag, no slot), a dead body as plain JO's victim, prone.
    r.target_slot, r.tgt_flags, r.target_ping = -1, 0, -1
    r.plain_victim = lc.SHOT_VIC_SOMEONE | lc.SHOT_VIC_DEAD | lc.SHOT_VIC_AI
    r.tgt_move_order, r.kind = lc.MOVE_ORDER_PRONE, 3
    d = json.loads(lc.shot_record_json(r, names, 1, epoch))
    assert d["kind"] == "ALLMISS" and d["target"] is None and d["target_slot"] is None
    assert d["target_ai"] is True and d["target_ping"] is None and d["target_stance"] == "prone"
    assert d["plain_victim"] == {"slot": None, "name": None, "dead": True, "ai": True}


def test_the_shot_logger_writes_counts_rotates_and_says_a_failure_once(tmp_path):
    logs = []
    sl = lc.ShotLogger(str(tmp_path), log=logs.append, max_bytes=4000)
    drain = lc.ShotDrain(records=[record(0), record(1)], names={3: "elk road", 5: "Dale"},
                         now_ticks=1000000 + 2500, head=2, cap=CAP, mode=1, seen=[0, 2, 0, 0, 0])
    assert sl.write(drain, 77, now=10000.0) == 2
    rows = [json.loads(x) for x in open(sl.path, encoding="utf-8")]
    assert [r["kind"] for r in rows] == ["LOST", "LOST", "COUNTS"]
    assert rows[0]["epoch"] == 10000.0 - 2.5                             # its age on the server
    assert rows[2]["seen"] == {"LOST": 2, "GAINED": 0, "ALLMISS": 0, "HIT": 0} and rows[2]["pid"] == 77
    # Counters moved but under 30 s: no COUNTS line; after 30 s: one.
    later = lc.ShotDrain(records=[], now_ticks=0, head=2, cap=CAP, mode=1, dropped=1,
                         seen=[0, 3, 0, 0, 0])
    assert sl.write(later, 77, now=10010.0) == 0
    assert sum(1 for _ in open(sl.path, encoding="utf-8")) == 3
    sl.write(later, 77, now=10031.0)
    rows = [json.loads(x) for x in open(sl.path, encoding="utf-8")]
    assert rows[-1]["kind"] == "COUNTS" and rows[-1]["dropped"] == 1
    # Past max_bytes the file becomes .1 (one old copy) and a new one starts.
    for i in range(20):
        sl.write(lc.ShotDrain(records=[record(i)], now_ticks=1000000, cap=CAP), 77, now=10040.0 + i)
    assert os.path.isfile(sl.path + ".1") and os.path.getsize(sl.path) < 4000 + 2000
    assert not os.path.exists(sl.path + ".2") and sl.written == 22
    # A write that fails is said once, and once when it works again.
    os.replace(sl.path, sl.path + ".x")
    os.mkdir(sl.path)
    sl.write(lc.ShotDrain(records=[record(0)], cap=CAP), 77, now=10100.0)
    sl.write(lc.ShotDrain(records=[record(0)], cap=CAP), 77, now=10101.0)
    assert sum("could not write the shot log" in x for x in logs) == 1
    os.rmdir(sl.path)
    sl.write(lc.ShotDrain(records=[record(0)], cap=CAP), 77, now=10102.0)
    assert logs[-1] == "Lag compensation: the shot log is being written again."


# ------------------------------------------------------------------ page
class _Mem:
    pid = 5460

    def write(self, address, data):
        raise AssertionError("the page itself writes nothing here")


def _v9_state(kind=lc.ON):
    return lc.State(kind, base=0x10000000, shared=0x10001000, ready=True,
                    settings=lc.Settings(False, 70, 450, 0),
                    stats=lc.Stats(seconds=600, has_v8=True, has_v9=True), alive=True)


@pytest.mark.parametrize("case, drained", [
    ("on", True), ("not writable", False), ("another WolfRAT runs it", False),
    ("older helper", False), ("other version's helper", False), ("box unticked", False)])
def test_the_page_drains_only_the_helper_it_runs(qtbot, tmp_path, monkeypatch, case, drained):
    from wolfrat import lag_comp_panel as panel_mod
    (tmp_path / "lc.json").write_text(json.dumps({"on": case != "box unticked", "reapply": True,
                                                  "auto_enabled_once": True}), encoding="utf-8")
    state = _v9_state(lc.OLD if case == "other version's helper" else lc.ON)
    if case == "older helper":
        state.stats.has_v9 = False
    monkeypatch.setattr(lc, "loaded_name", lambda data_dir: "wolfrat_lagcomp_test.dll")
    monkeypatch.setattr(lc, "server_state", lambda pid, name=None: state)
    monkeypatch.setattr(lc, "stamp_owner", lambda memory, st: True)
    monkeypatch.setattr(lc, "managed_elsewhere",
                        lambda st, **kw: case == "another WolfRAT runs it")
    monkeypatch.setattr(lc, "turn_on", lambda pid, memory, data_dir, settings: state)
    monkeypatch.setattr(lc, "turn_off", lambda pid, memory: state)
    monkeypatch.setattr(lc, "reset_stats", lambda pid, name=None: True)
    calls = []

    def drain(pid, st, memory):
        calls.append((pid, st.kind))
        return lc.ShotDrain(records=[record(0)], names={3: "elk road", 5: "Dale"},
                            now_ticks=1000000, head=1, cap=CAP, mode=1, seen=[0, 1, 0, 0, 0])
    monkeypatch.setattr(lc, "drain_shot_log", drain)
    logs = []
    p = panel_mod.LagCompPanel(tmp_path / "lc.json", tmp_path / "lc_history.json", tmp_path,
                               log=logs.append)
    qtbot.addWidget(p)
    p.server_tick(_Mem(), writable=case != "not writable")
    p.server_tick(_Mem(), writable=case != "not writable")
    shots = tmp_path / lc.SHOT_LOG_FILE
    if drained:
        assert calls == [(5460, lc.ON), (5460, lc.ON)]
        rows = [json.loads(x) for x in open(shots, encoding="utf-8")]
        assert [r["kind"] for r in rows][:3] == ["LOST", "COUNTS", "LOST"]
        assert rows[0]["shooter"] == "elk road" and rows[0]["pid"] == 5460
        assert sum("recording the shot log" in x for x in logs) == 1
    else:
        assert calls == [] and not shots.exists()


def test_a_drain_that_fails_never_stops_the_page_and_is_said_once(qtbot, tmp_path, monkeypatch):
    from wolfrat import lag_comp_panel as panel_mod
    (tmp_path / "lc.json").write_text(json.dumps({"on": True, "reapply": True,
                                                  "auto_enabled_once": True}), encoding="utf-8")
    state = _v9_state()
    monkeypatch.setattr(lc, "loaded_name", lambda data_dir: "wolfrat_lagcomp_test.dll")
    monkeypatch.setattr(lc, "server_state", lambda pid, name=None: state)
    monkeypatch.setattr(lc, "stamp_owner", lambda memory, st: True)
    monkeypatch.setattr(lc, "managed_elsewhere", lambda st, **kw: False)
    monkeypatch.setattr(lc, "turn_on", lambda pid, memory, data_dir, settings: state)
    monkeypatch.setattr(lc, "reset_stats", lambda pid, name=None: True)

    def broken(pid, st, memory):
        raise lc.LagCompError("Windows would not let WolfRAT open the server process.")
    monkeypatch.setattr(lc, "drain_shot_log", broken)
    logs = []
    p = panel_mod.LagCompPanel(tmp_path / "lc.json", tmp_path / "lc_history.json", tmp_path,
                               log=logs.append)
    qtbot.addWidget(p)
    for _ in range(3):
        p.server_tick(_Mem(), writable=True)
    assert sum("could not read the shot log" in x for x in logs) == 1
    assert "ON" in p.state_lbl.text()
