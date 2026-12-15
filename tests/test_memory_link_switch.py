"""Review 2026-12-15, pattern 9 (Dale: fix it): after WolfRAT is switched from
a server on this PC to one on another PC, or disconnected, every memory
feature lets go of the old local server.

Before: 'no process matches right now = keep the one I hold' (meant for the
seconds of a map change) held for good, so WolfRAT read the OLD server's chat
as the new server's, stopped asking the new server for its chat, and wrote
weather, lag comp, live patches ... into the old one.

The real server_process with fake TCP owner rows, the real
jo_players.LocalServerPlayers, the real MemoryFeed and the real Weather tab.
"""

import struct

import pytest

from tests.test_memory_feed import (
    Clock, FakeServerMemory, connected_manager,
)
from tests.test_weather import FakeServer
from tests.test_weather_tab import FakeHandle
from wolfrat import jo_players
from wolfrat import memory_feed as mf
from wolfrat import server_process as sp
from wolfrat import weather as w
from wolfrat.runtime import DesktopRuntime
from wolfrat.weather_tab import WeatherTab

LOCAL_PID = 77
LOCAL = ("127.0.0.1", 57850, "127.0.0.1", 4010)          # WolfRAT -> server on this PC
LOCAL_AFTER_MAP = ("127.0.0.1", 57999, "127.0.0.1", 4010)  # same server, new own port
REMOTE = ("192.168.1.20", 51000, "203.0.113.9", 4010)     # server on another PC


def rows_for(ends, pid=LOCAL_PID):
    our_ip, our_port, server_ip, server_port = ends
    return [(server_ip, server_port, our_ip, our_port, pid),
            (our_ip, our_port, server_ip, server_port, 1)]


@pytest.fixture
def table(monkeypatch):
    """rows[0]: what Windows' TCP owner table holds now."""
    rows = [[]]
    monkeypatch.setattr(sp, "tcp_rows", lambda: rows[0])
    sp.set_endpoint(None)
    yield rows
    sp.set_endpoint(None)


# ---- the one rule -----------------------------------------------------------------

def test_held_is_current_six_cases(table):
    sp.set_endpoint(LOCAL)
    held_end = sp.server_end()
    assert sp.held_is_current(LOCAL_PID, held_end, [LOCAL_PID])          # local
    assert sp.held_is_current(LOCAL_PID, held_end, [])                   # map-change gap
    sp.set_endpoint(LOCAL_AFTER_MAP)
    assert sp.held_is_current(LOCAL_PID, held_end, [])                   # same server, new port
    assert not sp.held_is_current(LOCAL_PID, held_end, [LOCAL_PID + 1])  # another process
    sp.set_endpoint(REMOTE)
    assert not sp.held_is_current(LOCAL_PID, held_end, [])               # switched to another PC
    sp.forget()
    assert not sp.held_is_current(LOCAL_PID, held_end, [])               # Disconnect


def test_why_not_says_another_pc_plainly(table):
    sp.set_endpoint(REMOTE)
    assert sp.on_another_pc()
    assert "on another PC" in sp.why_not()
    sp.set_endpoint(LOCAL)
    assert not sp.on_another_pc()
    assert "on this PC is not running" in sp.why_not()
    sp.forget()
    assert "Not connected" in sp.why_not()


# ---- the player / memory reader ------------------------------------------------------

def reader_on(table, clock, mem=None):
    mem = mem or FakeServerMemory()
    opened = []

    def open_memory(pid):
        opened.append(pid)
        return mem

    reader = jo_players.LocalServerPlayers(clock=clock, find=sp.server_pids,
                                           open_memory=open_memory)
    return reader, opened


def test_reader_keeps_the_server_over_a_map_change(table):
    clock = Clock()
    table[0] = rows_for(LOCAL)
    sp.set_endpoint(LOCAL)
    reader, opened = reader_on(table, clock)
    assert reader.handle() is not None and reader.pid == LOCAL_PID
    table[0] = []                                   # the game closed the admin socket
    clock.now += 5
    assert reader.handle() is not None and reader.pid == LOCAL_PID
    sp.set_endpoint(LOCAL_AFTER_MAP)                # logged in again, new own port
    table[0] = rows_for(LOCAL_AFTER_MAP)
    clock.now += 5
    assert reader.handle() is not None and opened == [LOCAL_PID]


def test_reader_lets_go_after_switching_to_a_server_on_another_pc(table):
    clock = Clock()
    table[0] = rows_for(LOCAL)
    sp.set_endpoint(LOCAL)
    reader, opened = reader_on(table, clock)
    assert reader.handle() is not None
    sp.set_endpoint(REMOTE)                         # the new link: no row here owns it
    table[0] = rows_for(LOCAL)[:0]
    for _ in range(20):                             # used to hold it 240 of 240 polls
        clock.now += 5
        assert reader.handle() is None
    assert reader.pid is None
    assert "on another PC" in reader.status
    assert opened == [LOCAL_PID]


def test_reader_lets_go_on_disconnect_while_the_local_server_runs(table):
    clock = Clock()
    table[0] = rows_for(LOCAL)
    sp.set_endpoint(LOCAL)
    reader, _opened = reader_on(table, clock)
    assert reader.handle() is not None
    sp.forget()                                     # the owner pressed Disconnect
    clock.now += 5
    assert reader.handle() is None
    assert "Not connected" in reader.status


def test_reader_comes_back_when_switched_back(table):
    clock = Clock()
    table[0] = rows_for(LOCAL)
    sp.set_endpoint(LOCAL)
    reader, opened = reader_on(table, clock)
    assert reader.handle() is not None
    sp.set_endpoint(REMOTE)
    table[0] = []
    clock.now += 5
    assert reader.handle() is None
    sp.set_endpoint(LOCAL_AFTER_MAP)
    table[0] = rows_for(LOCAL_AFTER_MAP)
    clock.now += 11                                 # RETRY_SECONDS
    assert reader.handle() is not None and opened == [LOCAL_PID, LOCAL_PID]


# ---- the fast chat reader ------------------------------------------------------------

def test_memory_chat_stops_and_chat_get_comes_back_after_the_switch(table):
    clock = Clock()
    table[0] = rows_for(LOCAL)
    sp.set_endpoint(LOCAL)
    mem = FakeServerMemory()
    reader, _opened = reader_on(table, clock, mem)
    manager = connected_manager()
    logs = []
    feed = mf.MemoryFeed(manager, reader=reader, log=logs.append, clock=clock,
                         sleep=lambda _s: None)
    mem.add_chat("LocalGuy: hello")
    assert feed.step() and feed.live and manager.memory_chat_live

    sp.set_endpoint(REMOTE)                         # owner points WolfRAT at another PC
    table[0] = []
    mem.add_chat("LocalGuy: !kick 3")
    clock.now += 5
    assert feed.step() is False
    assert not feed.live
    assert not manager.memory_chat_live             # the 5 s poll asks CHAT GET again
    assert "LocalGuy: !kick 3" not in [m["text"] for m in manager.chat_messages]


# ---- one build check before any fixed-address read -----------------------------------

class BuildMemory(FakeServerMemory):
    def __init__(self, known=True):
        super().__init__()
        if known:
            for va, raw in jo_players.SLOT_FINGERPRINT:
                self.put(va, raw)

    def close(self):
        pass


def test_reader_reads_only_a_known_build(table):
    assert jo_players.build_matches(BuildMemory(known=True))
    assert not jo_players.build_matches(BuildMemory(known=False))

    clock = Clock()
    table[0] = rows_for(LOCAL)
    sp.set_endpoint(LOCAL)
    junk = BuildMemory(known=False)
    reader = jo_players.LocalServerPlayers(clock=clock, find=sp.server_pids,
                                           open_memory=lambda _pid: junk,
                                           check_build=jo_players.build_matches)
    assert reader.read() == []
    assert reader.handle() is None
    assert "not the Joint Ops build" in reader.status
    assert reader.read_game_type() is None

    good = BuildMemory(known=True)
    good.join(1, "Kestrel")
    reader = jo_players.LocalServerPlayers(clock=clock, find=sp.server_pids,
                                           open_memory=lambda _pid: good,
                                           check_build=jo_players.build_matches)
    assert [s.name for s in reader.read()] == ["Kestrel"]


def test_production_reader_checks_the_build_by_default():
    reader = jo_players.LocalServerPlayers()
    assert reader._check_build is jo_players.build_matches


# ---- the Weather tab's handle (weather, sky, sharks, every server ticker) -------------

def test_weather_tab_lets_go_after_switching_to_another_pc(qtbot, tmp_path, table):
    table[0] = rows_for(LOCAL)
    sp.set_endpoint(LOCAL)
    attaches = []
    server = FakeServer()

    def attach(writable=True):
        attaches.append(writable)
        controller = w.WeatherController(server)
        controller.verify()
        return controller, FakeHandle()

    tab = WeatherTab(DesktopRuntime.isolated(tmp_path), attach=attach,
                     server_pids=lambda: [FakeHandle.pid] if table[0] else [])
    qtbot.addWidget(tab)
    tab._timer.stop()
    tab._poll()
    assert tab._memory is not None and attaches == [False]
    table[0] = []                                   # map change: keep
    tab._poll()
    assert tab._memory is not None and attaches == [False]

    sp.set_endpoint(REMOTE)                         # now on another PC
    tab._attach = lambda writable=True: (_ for _ in ()).throw(
        w.ServerNotRunning(sp.why_not()))
    tab._poll()
    assert tab._memory is None
    assert tab.writable_memory() is None            # private replies let go too
    assert "on another PC" in tab.status_lbl.text()
