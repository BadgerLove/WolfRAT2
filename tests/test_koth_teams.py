"""King of the Hill (0x00001) is a two-team battle (Dale 2026-12-15): a kill on your own
side is a team kill there, never a spree / first-blood / streak kill.  The engine only
knows teams in game types with the 0x10000 bit (GameEvent_ProcessScoring, Kong
L266631-266638), so in KOTH it raises the killer's enemy-kill counter for a team kill
too (the fake server below does the same); WolfRAT takes it back out.

If a KOTH server ever puts everybody on team 1 (as deathmatch does), it is not taken
for a two-team round: every kill stays a kill.
"""

from wolfrat import first_blood_memory as fbm
from wolfrat import game_modes
from wolfrat import kill_feed_memory as kfm
from tests.test_kill_feed_memory import Clock, FakeReader, FakeServer, at, short

KOTH = 0x00001


def _feed(server, clock):
    f = kfm.KillFeedMemory(reader=FakeReader(server), clock=clock)
    f.start(new_map=False)
    return f


def test_game_modes_rules():
    assert game_modes.has_teams(KOTH) and game_modes.has_teams(KOTH, [1, 2])
    assert not game_modes.has_teams(KOTH, [1])
    assert not game_modes.has_teams(0x0) and not game_modes.has_teams(0x8)
    assert game_modes.has_teams(0x10000) and game_modes.has_teams(0x10001, [1])
    # the MMR rule (hub 2c4eb0c): only deathmatch, co-op and Redneck Christmas out
    assert not game_modes.round_counts_for_mmr(0x0, "dm-bridge.bms")
    assert not game_modes.round_counts_for_mmr(0x10020, "coop.bms")
    assert not game_modes.round_counts_for_mmr(0x10000, "DM-Redneck_Christmas.npj")
    for counted in (KOTH, 0x8, 0x10000, 0x10001, 0x90002, 0x77777):
        assert game_modes.round_counts_for_mmr(counted, "tdm-bridge.bms")
    # no game type recorded: out, as the hub's SQL (verify round 2 item 7)
    assert not game_modes.round_counts_for_mmr(None, "tdm-bridge.bms")


def test_koth_team_kill_is_not_a_kill_in_the_feed():
    server, clock = FakeServer(game_type=KOTH), Clock()
    feed = _feed(server, clock)
    server.join(1, "Red1", team=1)
    server.join(2, "Red2", team=1)
    server.join(3, "Blue1", team=2)
    assert feed.poll() == []
    server.die(1, 2, at(10.0))                     # Red1 kills his own team mate
    events = feed.poll()
    clock.now += 2.0                                # past HOLD_SECONDS
    events += feed.poll()
    assert [e for e in events if e.kind == "kill"] == []
    assert ("death", "Red2", "") in short(events)
    server.spawn(2)
    server.die(1, 3, at(20.0))                     # then a real kill
    events = feed.poll()
    assert ("kill", "Red1", "Blue1") in short(events)


def test_koth_with_everybody_on_team_one_counts_every_kill():
    server, clock = FakeServer(game_type=KOTH), Clock()
    feed = _feed(server, clock)
    server.join(1, "A", team=1)
    server.join(2, "B", team=1)
    feed.poll()
    server.die(1, 2, at(10.0))
    assert ("kill", "A", "B") in short(feed.poll())


def test_koth_team_kill_is_not_first_blood():
    server, clock = FakeServer(game_type=KOTH), Clock()
    w = fbm.FirstBloodMemory(reader=FakeReader(server), clock=clock)
    w.start()
    server.join(1, "Red1", team=1)
    server.join(2, "Red2", team=1)
    server.join(3, "Blue1", team=2)
    assert w.poll() == []
    server.die(1, 2, at(10.0))                     # team kill: counter goes up in KOTH
    assert w.poll() == []
    server.die(3, 1, at(12.0))                     # Blue1's enemy kill is first blood
    assert [k.name for k in w.poll()] == ["Blue1"]
