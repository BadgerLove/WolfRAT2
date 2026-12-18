"""Reader fixtures based on the independent C offsets, not Python field order."""

import ctypes as c
import json
import struct
from types import SimpleNamespace
import pytest
from wolfrat import lag_comp as lc
from tests.test_lag_comp_shotlog import v9_raw, put_v9, PLAYERS, MINE_BASE, MINE, PID, u32
from tests import test_lag_comp_shotlog as _fixtures

server = _fixtures.server


def wire(kind=5):
    raw = bytearray(432)
    raw[:184] = bytes(lc.ShotRecord.example_for_tests())

    def word(at, n):
        struct.pack_into("<I", raw, at, n & 0xFFFFFFFF)

    word(12, kind)
    word(164, 0)
    word(160, 0x100 | 0x1000 | 8)
    word(184, 1)
    word(188, 22)
    word(200, PLAYERS[5][1])
    word(204, 3)
    word(208, 1)
    word(216, 8191)
    word(220, 0x10FE)
    word(224, 8)
    word(228 + 12, 0x406)
    word(280, 1)
    word(288, 0x237)
    word(292, 4987)
    word(296, 13)
    word(300, 14)
    word(304, 0x01000000)
    word(320, 0xFF000000)
    word(328, 0x100)
    word(336, 14)
    word(340, 29)
    word(344, 500)
    word(348, 4)
    word(360, 4)
    word(372, lc.name_hash(PLAYERS[3][0]))
    word(376, lc.name_hash(PLAYERS[5][0]))
    word(380, 7)
    word(384, -110)
    word(412, 420)
    return raw


def as_json(raw, players=PLAYERS):
    r = lc.ShotRecord11.from_buffer_copy(raw)
    return json.loads(
        lc.shot_record_json(
            r,
            {n: x[0] for n, x in players.items()},
            PID,
            1000,
            entities={n: x[1] for n, x in players.items()},
        )
    )


def block(raw):
    b = v9_raw(MINE_BASE, head=1, rsize=432, players=PLAYERS, shot_log_mode=1)
    struct.pack_into("<I", b, 4, 10)
    struct.pack_into("<2I", b, 51188, 8, 9)
    b[51200 : 51200 + 432] = raw
    return b


def test_abi_alt():
    assert lc.VERSION == 10 and c.sizeof(lc.ShotRecord11) == 432
    row = as_json(wire())
    d = row["diagnostic"]
    assert row["kind"] == "ALTONLY" and row["names_sure"]
    assert (
        d["alt_answer"] == "+0"
        and d["victim_codes"][3] == 0x406
        and d["control_valid"]
        and d["control_live"] is False
    )
    assert row["answers"]["no_rewind"] is None and d["whatif_complete"] and d["projectile_id"] is None
    assert d["stance_then"] == "prone" and row["target_stance"] == "crouch" and d["yaw_delta_deg"] == 2.812
    assert d["net_mm"] == 4 and d["path_mm"] == 500 and d["step_in_tick"] == 22
    assert d["start_q16"][0] == -110 and d["end_q16"][0] == 420


def test_reuse_and_gaps():
    raw = wire()
    struct.pack_into("<I", raw, 288, 8)
    struct.pack_into("<I", raw, 280, 4)
    row = as_json(raw, PLAYERS | {3: ("replacement", PLAYERS[3][1])})
    d = row["diagnostic"]
    assert not row["names_sure"] and row["shooter"] is None and row["target"] == "Dale"
    assert not d["pose_valid"] and d["path_mm"] is None and d["stance_then"] is None
    assert not d["control_valid"] and d["control_live"] is None


def test_switch_not_same_victim():
    raw = wire(6)
    struct.pack_into("<II", raw, 164, 0x408, 0x406)
    struct.pack_into("<II", raw, 192, 0x1234, PLAYERS[5][1])
    row = as_json(raw)
    assert row["kind"] == "SWITCH" and row["decided_victim"]["name"] == "Dale"
    assert row["plain_victim"]["slot"] == 7 and row["plain_victim"]["name"] is None


def test_new_and_old_headers(server, tmp_path):
    raw = block(wire())
    put_v9(server, raw)
    st = lc.server_state(PID, MINE)
    assert st.stats.shot_log_seen[-2:] == [8, 9]
    drain = lc.drain_shot_log(PID, st, server)
    assert drain.seen[-2:] == [8, 9] and drain.ack_pending
    assert u32(server, MINE, "shot_log_read") == 0 and drain.read_after == 1
    assert lc.ShotLogger(str(tmp_path)).write(drain, PID) == 1
    rows = [json.loads(l) for l in (tmp_path / lc.SHOT_LOG_FILE).read_text().splitlines()]
    assert rows[0]["kind"] == "ALTONLY" and rows[1]["seen"]["SWITCH"] == 9


@pytest.mark.parametrize("bad_offset,value", [(51200 + 184, 2), (51140, 184), (4, 11), (51200, 15)])
def test_no_ack_of_bad_data(server, bad_offset, value):
    raw = block(wire())
    struct.pack_into("<I", raw, bad_offset, value)
    put_v9(server, raw)
    d = lc.drain_shot_log(PID, lc.server_state(PID, MINE), server)
    assert d.problem and not d.records and u32(server, MINE, "shot_log_read") == 0


def test_retry_disk_error(server, tmp_path):
    from wolfrat import lag_comp_panel as panel

    put_v9(server, block(wire()))
    st = lc.server_state(PID, MINE)
    log = []
    owner = SimpleNamespace(
        _pid=PID,
        _shot_pid_said=None,
        _shot_problem="",
        _log=log.append,
        _shots=lc.ShotLogger(str(tmp_path), log.append),
    )
    path = owner._shots.path
    owner._shots.path = str(tmp_path)
    panel.LagCompPanel._drain_shots(owner, server, st)
    assert owner._shots.problem and u32(server, MINE, "shot_log_read") == 0
    owner._shots.path = path
    panel.LagCompPanel._drain_shots(owner, server, st)
    assert not owner._shots.problem and u32(server, MINE, "shot_log_read") == 1
    assert [json.loads(l)["kind"] for l in (tmp_path / lc.SHOT_LOG_FILE).read_text().splitlines()] == [
        "ALTONLY",
        "COUNTS",
    ]
