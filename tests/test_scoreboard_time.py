"""Shorter end-of-map scoreboard (Dale, 2026-12-09)."""

import struct

from wolfrat.scoreboard_time import (CODE_BYTES, CODE_VA, DEFAULT_SECONDS, LINGER_TIMER, ROUND_OVER_FLAG,
                                     STOCK_TICKS, ScoreboardTimer, seconds_to_ticks, status_text)


class FakeServer:
    def __init__(self, code=CODE_BYTES):
        self.bytes = {}
        self.writes = []
        self._put(CODE_VA, code)
        self.dword(ROUND_OVER_FLAG, 0)
        self.dword(LINGER_TIMER, 0)

    def _put(self, address, data):
        for i, value in enumerate(data):
            self.bytes[address + i] = value

    def dword(self, address, value):
        self._put(address, struct.pack("<i", value))

    def read(self, address, size):
        return bytes(self.bytes.get(address + i, 0) for i in range(size))

    def write(self, address, data):
        self.writes.append((address, struct.unpack("<i", data)[0]))
        self._put(address, data)

    def end_round(self, ticks=STOCK_TICKS):
        self.dword(LINGER_TIMER, ticks)
        self.dword(ROUND_OVER_FLAG, 1)

    def next_map(self):
        self.dword(ROUND_OVER_FLAG, 0)
        self.dword(LINGER_TIMER, 0)

    def linger(self):
        return struct.unpack("<i", self.read(LINGER_TIMER, 4))[0]


def make(enabled=True, seconds=15, skip=False):
    logs = []
    t = ScoreboardTimer(log=logs.append, skip=lambda _f: skip)
    t.enabled = enabled
    t.seconds = seconds
    return t, logs


def test_fifteen_seconds_is_938_ticks():
    assert seconds_to_ticks(15) == 938
    assert DEFAULT_SECONDS == 15


def test_off_does_nothing():
    s = FakeServer(); t, _ = make(enabled=False)
    s.end_round()
    t.tick(s, True)
    assert s.writes == [] and s.linger() == STOCK_TICKS


def test_cuts_the_stock_wait_once_per_round():
    s = FakeServer(); t, logs = make()
    t.tick(s, True)                       # playing
    assert s.writes == []
    s.end_round()
    t.tick(s, True)
    assert s.writes == [(LINGER_TIMER, 938)]
    s.dword(LINGER_TIMER, 900)            # counting down
    t.tick(s, True)
    assert len(s.writes) == 1
    assert "cut to 15 s" in t.last and logs
    s.next_map()
    t.tick(s, True)
    s.end_round()
    t.tick(s, True)
    assert s.writes == [(LINGER_TIMER, 938), (LINGER_TIMER, 938)]


def test_never_lengthens_a_shorter_wait():
    s = FakeServer(); t, _ = make(seconds=15)
    s.end_round(620)                      # MISSION CYCLE
    t.tick(s, True)
    assert s.writes == [] and s.linger() == 620


def test_unknown_value_left_alone():
    s = FakeServer(); t, _ = make()
    s.end_round(0x7FFFFFFF)
    t.tick(s, True)
    assert s.writes == []


def test_timer_not_set_yet_tries_again():
    s = FakeServer(); t, _ = make()
    s.dword(ROUND_OVER_FLAG, 1)           # latch seen, timer still 0
    t.tick(s, True)
    assert s.writes == []
    s.dword(LINGER_TIMER, STOCK_TICKS)
    t.tick(s, True)
    assert s.writes == [(LINGER_TIMER, 938)]


def test_other_exe_is_left_alone():
    s = FakeServer(code=b"\x90" * len(CODE_BYTES)); t, logs = make()
    s.end_round()
    t.tick(s, True)
    t.tick(s, True)
    assert s.writes == [] and len(logs) == 1 and "not the one" in t.last


def test_read_only_handle_writes_nothing():
    s = FakeServer(); t, _ = make()
    s.end_round()
    t.tick(s, False)
    assert s.writes == []
    t.tick(s, True)                       # handle becomes writable while the scoreboard is up
    assert s.writes == [(LINGER_TIMER, 938)]


def test_manual_mode_holds_it():
    s = FakeServer(); t, _ = make(skip=True)
    s.end_round()
    t.tick(s, True)
    assert s.writes == []


def test_no_server():
    t, _ = make()
    t.tick(None, False)
    assert "same PC" in status_text(t, False)
    t.enabled = False
    assert "45 s" in status_text(t, True)
