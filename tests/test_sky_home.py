"""'Back to normal' = the MAP'S OWN look (2026-12-20, DM-EPSTEIN white-out).

DM-EPSTEIN.WAC sets its own colours (fogcolor/skyfogcolor 90,30,10, sun
20,10,15, ceiling 20,5,5).  WolfRAT's off sent 999 (= time of day, the .env)
and the .env ceiling, which wiped them: near-white haze and a 4x sun.  Now
WolfRAT notes the map's own colours on the server while nothing of its own is
showing, and off (and any colour a look leaves to the map) sends those.

What must hold:
* recording reads only, and only while nothing of WolfRAT's is on the server
  (never its own look read back as the map's);
* it starts over at a map change / new round, and follows the map's script
  while nothing of ours shows;
* fog / horizon stay in the script's half-scale units (never doubled or halved);
* off sends 999 for colours the map left alone and the map's own for the rest;
* a failed read falls back to today's behaviour (999 / the .env ceiling) and
  says so once.
"""

import ctypes
import os
import struct
import sys

import pytest

from wolfrat import sky
from tests.test_sky import FakeSkyServer, make_page, settle  # noqa: F401

EPSTEIN = {"fogcolor": (90, 30, 10), "skyfogcolor": (90, 30, 10), "sun": (20, 10, 15),
           "ceiling": (20, 5, 5)}


def by_key(scenes):
    return {s.key: s for s in scenes}


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def rig(**server_args):
    clock = Clock()
    server, sender = FakeSkyServer(**server_args), sky.Sender(clock=clock)
    keeper = sky.SkyKeeper(clock=clock)
    keeper.tick(map_name="DM-EPSTEIN", players=1, settled=True, map_scene=None)
    return server, sender, keeper, clock


def cycle(server, sender, keeper, clock, seconds=4):
    """What the page's pump does, once a second: note, send, run the script."""
    logs = []
    for _ in range(seconds):
        line = keeper.record_map_own(server, waiting=sender.waiting_since is not None)
        if line:
            logs.append(line)
        sent = sender.pump(server, lambda key: keeper.home_colour(server, key),
                           map_own=keeper.map_own_colour)
        keeper.note_sent(sent)
        server.run_script()
        clock.now += 1.0
    return logs


# ---- the addresses ------------------------------------------------------------------

def test_blocks_are_the_handlers_targets_and_one_read_covers_them():
    # WacCmd_* write the fade target (kong.c 231374-231475): block + 0x2C
    handler_targets = {"sun": 0x26C65A0, "sky": 0x26C6608, "ground": 0x26C663C,
                       "ceiling": 0x26C649C, "floor": 0x26C6504, "fog": 0x26C6538,
                       "horizon": 0x26C656C}
    for key, target in handler_targets.items():
        assert sky.MAP_OWN_BLOCKS[key] + sky.BLOCK_TARGET == target, key
    # the six dome fade targets (spec page; TOD writes them, kong.c 350505-350533)
    dome_targets = {"skybase": 0x26C66DC, "skybright": 0x26C6710, "skyhighlight": 0x26C6744,
                    "cloudbase": 0x26C6778, "cloudhighlight": 0x26C67AC, "cloudedge": 0x26C67E0}
    for key, target in dome_targets.items():
        assert sky.MAP_OWN_BLOCKS[key] + sky.BLOCK_TARGET == target, key
    # the parsed copies WolfRAT already used for ceiling / floor
    assert sky.MAP_OWN_BLOCKS["ceiling"] + sky.BLOCK_PARSED == sky.CEILING_MAP_OWN
    assert sky.MAP_OWN_BLOCKS["floor"] + sky.BLOCK_PARSED == sky.FLOOR_MAP_OWN
    assert sky.MAP_OWN_FIRST == 0x26C6470 and sky.MAP_OWN_SIZE == 0x378
    # every held colour and ceiling / floor are covered; lightning keeps its own way
    assert set(sky.MAP_OWN_BLOCKS) == set(sky.HELD_KEYS) | {"ceiling", "floor"}


# ---- reading -------------------------------------------------------------------------

def test_a_fresh_map_has_nothing_of_its_own():
    server = FakeSkyServer()
    assert sky.read_map_own(server) == {}


def test_the_maps_script_colours_are_read_in_script_units():
    server = FakeSkyServer()
    server.map_script(**EPSTEIN, skybright=(200, 10, 0))
    found = sky.read_map_own(server)
    assert found == {"fog": (90, 30, 10), "horizon": (90, 30, 10), "sun": (20, 10, 15),
                     "ceiling": (20, 5, 5), "skybright": (200, 10, 0)}


def test_a_colour_set_back_to_999_by_the_map_is_not_its_own_any_more():
    server = FakeSkyServer()
    server.map_script(sun=(20, 10, 15))
    server.map_script(sun=(999, 999, 999))
    assert sky.read_map_own(server) == {}


def test_only_the_rgb_counts_not_the_top_byte():
    server = FakeSkyServer()
    at = sky.MAP_OWN_BLOCKS["sun"] - sky.MAP_OWN_FIRST
    parsed = struct.unpack_from("<I", server.blocks, at + sky.BLOCK_PARSED)[0]
    struct.pack_into("<I", server.blocks, at + sky.BLOCK_PARSED, parsed | 0x7F000000)
    assert sky.read_map_own(server) == {}


# ---- when it records ------------------------------------------------------------------

def test_records_with_nothing_showing_and_says_what_the_map_sets():
    server, sender, keeper, clock = rig()
    server.map_script(**EPSTEIN)
    logs = cycle(server, sender, keeper, clock, 2)
    assert keeper.map_own == {"fog": (90, 30, 10), "horizon": (90, 30, 10),
                              "sun": (20, 10, 15), "ceiling": (20, 5, 5)}
    assert len(logs) == 1 and "DM-EPSTEIN" in logs[0] and "ceiling, fog, horizon, sun" in logs[0]
    # the same again: no new line
    assert cycle(server, sender, keeper, clock, 3) == []


def test_never_reads_back_our_own_look_as_the_maps():
    server, sender, keeper, clock = rig()
    cycle(server, sender, keeper, clock, 2)
    assert keeper.map_own == {}
    sender.push(keeper.show(by_key(sky.BUILTIN_SCENES)["bloodmoon"], "page").command)
    cycle(server, sender, keeper, clock, 10)
    assert server.held["fogcolor"] == (90, 10, 10)               # ours is on the server
    assert keeper.map_own == {}                                   # and was never noted
    # the map's script changes something while ours shows: still not read
    server.map_script(sun=(1, 2, 3))
    cycle(server, sender, keeper, clock, 10)
    assert keeper.map_own == {}


def test_after_off_it_waits_for_the_off_to_settle_then_reads_again():
    server, sender, keeper, clock = rig()
    sender.push(keeper.show(by_key(sky.BUILTIN_SCENES)["toxic"], "page").command)
    cycle(server, sender, keeper, clock, 2)
    sender.push(keeper.off().command)
    sender.pump(server, lambda key: keeper.home_colour(server, key), map_own=keeper.map_own_colour)
    keeper.note_sent(sender.last_sent)
    reads = server.block_reads
    # the off sits unread in G248 (no script tick yet): no reading
    assert keeper.record_map_own(server, waiting=True) == ""
    server.run_script()
    assert keeper.record_map_own(server, waiting=False) == ""     # settle starts now
    assert server.block_reads == reads
    clock.now += sky.RECORD_SETTLE
    server.map_script(sun=(20, 10, 15))
    keeper.record_map_own(server, waiting=False)
    assert keeper.map_own == {"sun": (20, 10, 15)}


def test_unknown_after_a_restart_or_a_demo_never_records():
    server, sender, keeper, clock = rig()
    server.map_script(**EPSTEIN)
    keeper.unknown = True
    cycle(server, sender, keeper, clock, 4)
    assert keeper.map_own == {} and server.block_reads == 0
    keeper.unknown = False
    keeper.start_demo([by_key(sky.BUILTIN_SCENES)["toxic"]])
    keeper.tick(map_name="DM-EPSTEIN", players=1, settled=True, map_scene=None)
    assert keeper.demo_running()
    assert keeper.record_map_own(server, waiting=False) == ""
    assert server.block_reads == 0


def test_a_map_change_and_a_new_round_start_over():
    server, sender, keeper, clock = rig()
    server.map_script(**EPSTEIN)
    cycle(server, sender, keeper, clock, 2)
    assert keeper.map_own
    server.map_load()
    keeper.tick(map_name="Next Map", players=1, settled=True, map_scene=None)
    assert keeper.map_own == {}
    cycle(server, sender, keeper, clock, 2)
    assert keeper.map_own == {}
    server.map_script(sun=(5, 5, 5))
    cycle(server, sender, keeper, clock, 1)
    assert keeper.map_own == {"sun": (5, 5, 5)}
    server.map_load()
    keeper.new_round()
    assert keeper.map_own == {}


def test_follows_the_maps_script_while_nothing_of_ours_shows():
    server, sender, keeper, clock = rig()
    server.map_script(sun=(20, 10, 15))
    cycle(server, sender, keeper, clock, 1)
    server.map_script(sun=(200, 100, 50), fogcolor=(10, 20, 30))
    logs = cycle(server, sender, keeper, clock, 1)
    assert keeper.map_own == {"sun": (200, 100, 50), "fog": (10, 20, 30)}
    assert logs and "fog, sun" in logs[0]
    server.map_script(sun=(999, 999, 999), fogcolor=(999, 999, 999))
    logs = cycle(server, sender, keeper, clock, 1)
    assert keeper.map_own == {} and "no colours of its own" in logs[0]


# ---- off sends the map's own -------------------------------------------------------------

def test_off_on_epstein_puts_the_maps_own_colours_back_not_the_env():
    server, sender, keeper, clock = rig()
    server.map_script(**EPSTEIN)
    cycle(server, sender, keeper, clock, 2)
    sender.push(keeper.show(by_key(sky.BUILTIN_SCENES)["bloodmoon"], "page").command)
    cycle(server, sender, keeper, clock, 2)
    assert server.held["sun"] == (100, 30, 30) and server.colour("ceiling") == (110, 15, 15)
    sender.push(keeper.off().command)
    cycle(server, sender, keeper, clock, 2)
    code, colours, fade = server.applied[-1]
    assert code == sky.CMD_LOOK and fade == 0
    # the map's own, exactly as its script gave them (fog at half scale)
    assert server.held["fogcolor"] == (90, 30, 10) and server.held["skyfogcolor"] == (90, 30, 10)
    assert server.held["sun"] == (20, 10, 15)
    assert server.colour("ceiling") == (20, 5, 5)
    # what the map left alone: 999 (time of day) as before
    assert server.held["sky"] is None and server.held["ground"] is None
    assert server.colour("floor") == (25, 25, 25)                  # the .env's
    assert server.lightning() == (85, 85, 90)
    # and reading again after the off finds the same map's own (not ours)
    clock.now += sky.RECORD_SETTLE
    cycle(server, sender, keeper, clock, 2)
    assert keeper.map_own == {"fog": (90, 30, 10), "horizon": (90, 30, 10),
                              "sun": (20, 10, 15), "ceiling": (20, 5, 5)}


def test_off_on_a_map_with_no_script_colours_is_999_as_before():
    server, sender, keeper, clock = rig()
    cycle(server, sender, keeper, clock, 2)
    sender.push(keeper.show(by_key(sky.BUILTIN_SCENES)["zombie"], "page").command)
    cycle(server, sender, keeper, clock, 2)
    sender.push(keeper.off().command)
    cycle(server, sender, keeper, clock, 2)
    _code, colours, _fade = server.applied[-1]
    for action in ("fogcolor", "skyfogcolor", "sun", "sky", "ground"):
        assert colours[action] == (999, 999, 999)
    assert server.colour("ceiling") == (55, 55, 55)


def test_a_look_that_leaves_the_fog_to_the_map_gets_the_maps_fog():
    server, sender, keeper, clock = rig()
    server.map_script(**EPSTEIN)
    cycle(server, sender, keeper, clock, 2)
    look = sky.Look({"sun": (200, 0, 0)})
    sender.push(keeper.show(sky.Scene("custom", "Custom", look, builtin=False), "page").command)
    cycle(server, sender, keeper, clock, 2)
    assert server.held["sun"] == (200, 0, 0)
    assert server.held["fogcolor"] == (90, 30, 10)                 # the map's, not 999
    assert server.colour("ceiling") == (20, 5, 5)


def test_timed_end_and_last_minute_send_the_maps_own_too():
    server, sender, keeper, clock = rig()
    server.map_script(**EPSTEIN)
    cycle(server, sender, keeper, clock, 2)
    sender.push(keeper.show(by_key(sky.BUILTIN_SCENES)["toxic"], "page", minutes=1).command)
    cycle(server, sender, keeper, clock, 2)
    clock.now += 61
    for step in keeper.tick(map_name="DM-EPSTEIN", players=1, settled=True, map_scene=None):
        if step.command is not None:
            sender.push(step.command)
    cycle(server, sender, keeper, clock, 2)
    assert server.held["sun"] == (20, 10, 15) and server.held["fogcolor"] == (90, 30, 10)
    # last minute after a map rule
    toxic = by_key(sky.BUILTIN_SCENES)["toxic"]
    server.map_load()
    server.map_script(**EPSTEIN)
    keeper.tick(map_name="Other", players=1, settled=True, map_scene=None)
    cycle(server, sender, keeper, clock, 2)
    for step in keeper.tick(map_name="Other", players=1, settled=True, map_scene=toxic):
        if step.command is not None:
            sender.push(step.command)
    cycle(server, sender, keeper, clock, 2)
    assert server.held["sun"] == (70, 110, 40)
    for step in keeper.tick(map_name="Other", players=1, settled=True, map_scene=toxic,
                            minutes_left=0, end_last_minute=True):
        if step.command is not None:
            sender.push(step.command)
    cycle(server, sender, keeper, clock, 2)
    assert server.held["sun"] == (20, 10, 15) and server.colour("ceiling") == (20, 5, 5)


def test_demo_end_sends_the_maps_own():
    server, sender, keeper, clock = rig()
    server.map_script(**EPSTEIN)
    cycle(server, sender, keeper, clock, 2)
    scenes = by_key(sky.BUILTIN_SCENES)
    keeper.start_demo([scenes["toxic"], scenes["zombie"]])
    for _ in range(int(sky.DEMO_STEP_SECONDS * 3)):
        for step in keeper.tick(map_name="DM-EPSTEIN", players=1, settled=True, map_scene=None):
            if step.command is not None:
                sender.push(step.command)
        cycle(server, sender, keeper, clock, 1)
    assert not keeper.demo_running()
    assert server.held["sun"] == (20, 10, 15) and server.held["fogcolor"] == (90, 30, 10)


# ---- fallback -----------------------------------------------------------------------------

class BrokenBlocks(FakeSkyServer):
    def read(self, address, size):
        if address == sky.MAP_OWN_FIRST:
            raise OSError("ReadProcessMemory failed")
        return super().read(address, size)


def test_a_failed_read_falls_back_to_todays_off_and_says_so_once():
    clock = Clock()
    server, sender = BrokenBlocks(), sky.Sender(clock=clock)
    keeper = sky.SkyKeeper(clock=clock)
    keeper.tick(map_name="DM-EPSTEIN", players=1, settled=True, map_scene=None)
    server.map_script(**EPSTEIN)
    logs = cycle(server, sender, keeper, clock, 3)
    assert len(logs) == 1 and "could not read the map's own colours" in logs[0]
    assert keeper.map_own == {}
    sender.push(keeper.show(by_key(sky.BUILTIN_SCENES)["toxic"], "page").command)
    cycle(server, sender, keeper, clock, 2)
    sender.push(keeper.off().command)
    cycle(server, sender, keeper, clock, 2)
    _code, colours, _fade = server.applied[-1]
    assert colours["sun"] == (999, 999, 999) and colours["fogcolor"] == (999, 999, 999)
    assert server.colour("ceiling") == (55, 55, 55)                # the .env copy, as before
    # a new map: one more line if it still fails there
    keeper.tick(map_name="Next", players=1, settled=True, map_scene=None)
    assert len(cycle(server, sender, keeper, clock, 3)) == 1


def test_recording_never_writes():
    class ReadOnly(FakeSkyServer):
        def write(self, address, data):
            if sky.MAP_OWN_FIRST <= address < sky.MAP_OWN_FIRST + sky.MAP_OWN_SIZE:
                raise AssertionError("wrote into the colour blocks")
            super().write(address, data)

    server = ReadOnly()
    server.map_script(**EPSTEIN)
    keeper = sky.SkyKeeper(clock=lambda: 0.0)
    keeper.tick(map_name="M", players=1, settled=True, map_scene=None)
    keeper.record_map_own(server, waiting=False)
    assert keeper.map_own["sun"] == (20, 10, 15)


# ---- the real reader ------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_read_map_own_through_the_real_reader():
    """The blocks read with weather.ProcessMemory (ReadProcessMemory) from a
    real process (this one), not only from a fake (Building.md, 2.10.36)."""
    from wolfrat import weather

    fake = FakeSkyServer()
    fake.map_script(**EPSTEIN)
    buffer = ctypes.create_string_buffer(bytes(fake.blocks), sky.MAP_OWN_SIZE)
    real = weather.ProcessMemory(os.getpid(), writable=False)
    try:
        class Moved:
            def read(self, address, size):
                assert address == sky.MAP_OWN_FIRST and size == sky.MAP_OWN_SIZE
                return real.read(ctypes.addressof(buffer), size)

        assert sky.read_map_own(Moved()) == {"fog": (90, 30, 10), "horizon": (90, 30, 10),
                                             "sun": (20, 10, 15), "ceiling": (20, 5, 5)}
    finally:
        real.close()


# ---- the Sky page ---------------------------------------------------------------------------

def test_page_off_on_epstein_gives_the_maps_own_back(qtbot, tmp_path):
    page, server, _said, logged, now = make_page(qtbot, tmp_path)
    settle(page, server, now)
    server.map_script(**EPSTEIN)
    settle(page, server, now)
    assert page.keeper.map_own["sun"] == (20, 10, 15)
    assert any("own script sets ceiling, fog, horizon, sun" in line for line in logged)
    page.minutes_spin.setValue(0)
    page._scene_clicked("bloodmoon")
    settle(page, server, now)
    assert server.held["sun"] == (100, 30, 30)
    page._off_clicked()
    settle(page, server, now)
    assert server.held["sun"] == (20, 10, 15) and server.held["fogcolor"] == (90, 30, 10)
    assert server.colour("ceiling") == (20, 5, 5)
    assert server.held["sky"] is None


def test_page_restart_keeps_the_maps_own_with_our_look_still_on(qtbot, tmp_path):
    page, server, _said, _logged, now = make_page(qtbot, tmp_path)
    settle(page, server, now)
    server.map_script(**EPSTEIN)
    settle(page, server, now)
    page.minutes_spin.setValue(0)
    page._scene_clicked("bloodmoon")
    settle(page, server, now)
    state = page.restart_state()
    assert state["map_own"]["sun"] == [20, 10, 15]
    # WolfRAT restarts on the same load with Blood Moon still showing
    (tmp_path / "again").mkdir()
    again, _server, _s, _l, now2 = make_page(qtbot, tmp_path / "again", server=server)
    again.take_up(state, True, "Map One")
    assert again.keeper.map_own["fog"] == (90, 30, 10)
    settle(again, server, now2)
    assert again.keeper.map_own["sun"] == (20, 10, 15)             # not Blood Moon's
    again._off_clicked()
    settle(again, server, now2)
    assert server.held["sun"] == (20, 10, 15) and server.colour("ceiling") == (20, 5, 5)


def test_page_with_unreadable_blocks_logs_once_and_off_is_as_before(qtbot, tmp_path):
    page, server, _said, logged, now = make_page(qtbot, tmp_path, server=BrokenBlocks())
    settle(page, server, now)
    settle(page, server, now)
    assert sum("could not read the map's own colours" in line for line in logged) == 1
    page.minutes_spin.setValue(0)
    page._scene_clicked("toxic")
    settle(page, server, now)
    page._off_clicked()
    settle(page, server, now)
    assert server.held["sun"] is None
