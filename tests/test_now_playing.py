"""Now Playing (Dale, 2026-12-01): one picture of the running match for the
desktop tab - the zones and how firmly each is held, the hill, the flags, the
round clock and every player - and the words made from it.  The reads run
against a fake server memory; nothing here needs Qt."""

import struct

import pytest

from wolfrat import jo_players as jp
from wolfrat import now_playing as n
from wolfrat.now_playing import Bay, Feed, Flag, Hill, Player, Snapshot, TeamScore, Zone


# ---- a fake server memory -------------------------------------------------------
class Memory:
    """Blocks of bytes at addresses; anything else is unmapped."""

    def __init__(self):
        self.blocks = {}

    def put(self, address, data):
        self.blocks[address] = bytes(data)

    def read(self, address, size):
        for start, data in self.blocks.items():
            if start <= address and address + size <= start + len(data):
                return data[address - start:address - start + size]
        raise OSError("unmapped")


SLOTS, ZONE_VECTOR, ITEMS, POOL1, POOL3 = 0x10000000, 0x30000000, 0x31000000, 0x32000000, 0x33000000


def fixed(metres):
    return int(metres * 65536)


def base_memory(game_type, mission="AS-Test.npj", clock=62 * 600, limit=30, score_limit=100,
                max_score=5, hill=(7, 5), capacity=4):
    memory = Memory()
    memory.put(jp.GAME_TYPE_VA, struct.pack("<I", game_type))
    memory.put(jp.CAPACITY_VA, struct.pack("<II", capacity, SLOTS))
    memory.put(n.MISSION_VA, mission.encode().ljust(n.MISSION_LEN, b"\0"))
    memory.put(n.ROUND_CLOCK_VA, struct.pack("<i", clock))
    memory.put(n.TIME_LIMIT_VA, struct.pack("<i", limit))
    memory.put(n.SCORE_LIMIT_VA, struct.pack("<i", score_limit))
    memory.put(jp.MAX_SCORE_VA, struct.pack("<i", max_score))
    memory.put(jp.HILL_LIMIT_VA, struct.pack("<ii", *hill))
    memory.put(n.FLAG_RETURN_VA, struct.pack("<i", 0))
    for index in range(capacity):
        memory.put(SLOTS + index * jp.SLOT_STRIDE, bytes(n.SLOT_HEAD))
    for team in (1, 2):
        memory.put(jp.TEAM_RECORD_VA + jp.TEAM_RECORD_STRIDE * team, bytes(jp.TEAM_RECORD_STRIDE))
    return memory


def add_player(memory, index, name, team, entity, pos=(0, 0, 0), kills=0, deaths=0, points=0, caps=0,
               ping=40, alive=True, health=100, weapon=0, carried=0, state=6, hill_s=0, dead_body=False):
    slot = SLOTS + index * jp.SLOT_STRIDE
    head = bytearray(n.SLOT_HEAD)
    struct.pack_into("<I", head, 0, entity)
    head[4] = 1
    struct.pack_into("<I", head, jp.SLOT_STATE_OFFSET, state)
    head[jp.NAME_OFFSET:jp.NAME_OFFSET + len(name)] = name.encode()
    for field, value in ((n.STAT_KILLS, kills), (n.STAT_DEATHS, deaths), (n.STAT_POINTS, points),
                         (n.STAT_CAPS, caps)):
        struct.pack_into("<i", head, n.SLOT_STATS_OFFSET + 4 * field, value)
    head[n.SLOT_TEAM_OFFSET] = team
    memory.put(slot, head)
    memory.put(slot + n.SLOT_PING_OFFSET, struct.pack("<i", ping))
    memory.put(slot + n.SLOT_ALIVE_OFFSET, bytes([1 if alive else 0]))
    memory.put(slot + jp.SLOT_HILL_OFFSET, struct.pack("<i", hill_s))
    if entity:
        body = bytearray(n.ENTITY_HEAD)
        struct.pack_into("<iii", body, 4, *(fixed(v) for v in pos))
        struct.pack_into("<I", body, n.ENTITY_FLAGS_OFFSET, n.FLAG_DEAD if dead_body else 0)
        struct.pack_into("<h", body, n.ENTITY_HEALTH_OFFSET, health)
        struct.pack_into("<I", body, n.ENTITY_CARRIED_OFFSET, carried)
        struct.pack_into("<I", body, n.ENTITY_WEAPON_OFFSET, weapon)
        memory.put(entity, body)


def add_weapon(memory, index, name):
    memory.put(n.WEAPON_NAMES_VA + index * n.WEAPON_STRIDE + n.WEAPON_NAME_OFFSET,
               name.encode().ljust(n.WEAPON_NAME_LEN, b"\0"))


def add_zones(memory, zones):
    """zones: (number, team, secure 0..1, radius, friends, enemies, (x, y, z))."""
    vector = b""
    for index, (number, team, secure, radius, friends, enemies, pos) in enumerate(zones):
        entity, entry = 0x40000000 + index * 0x1000, 0x41000000 + index * 0x10
        body = bytearray(n.ZONE_HEAD)
        struct.pack_into("<iii", body, 4, *(fixed(v) for v in pos))
        struct.pack_into("<H", body, n.ZONE_RADIUS_OFFSET, radius)
        body[jp.ZONE_TEAM_OFFSET] = team
        body[jp.ZONE_TIER_OFFSET] = number
        struct.pack_into("<i", body, n.ZONE_SECURE_OFFSET, int(secure * 65536))
        body[n.ZONE_FRIENDS_OFFSET], body[n.ZONE_ENEMIES_OFFSET] = friends, enemies
        memory.put(entity, body)
        memory.put(entry, struct.pack("<II", entity, 0))
        vector += struct.pack("<I", entry)
    memory.put(ZONE_VECTOR, vector)
    memory.put(jp.ZONE_CHAIN_VA + 44, struct.pack("<II", ZONE_VECTOR, ZONE_VECTOR + len(vector)))


def add_pool(memory, pool, base, things, stride=n.ENTITY_HEAD):
    """things: (item id, (x, y, z), first dword, return clock). Returns their addresses."""
    table = bytearray(memory.blocks.get(n.POOL_LIST_VA, bytes(16 * n.POOL_COUNT)))
    struct.pack_into("<IIII", table, 16 * pool, base, stride, len(things), 64)
    memory.put(n.POOL_LIST_VA, table)
    block = bytearray(stride * len(things))
    addresses = []
    for index, (item_id, pos, first, back) in enumerate(things):
        item = ITEMS + (pool * 64 + index) * 0x100
        memory.put(item, bytes(n.ITEM_ID_OFFSET) + struct.pack("<I", item_id))
        offset = index * stride
        struct.pack_into("<I", block, offset, first)
        struct.pack_into("<iii", block, offset + 4, *(fixed(v) for v in pos))
        struct.pack_into("<I", block, offset + n.ENTITY_ITEM_OFFSET, item)
        struct.pack_into("<i", block, offset + n.ENTITY_RETURN_OFFSET, back)
        addresses.append(base + offset)
    memory.put(base, block)
    return addresses


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


# ---- the reads ---------------------------------------------------------------------
def test_an_advance_and_secure_map_reads_each_zone_with_how_firmly_it_is_held():
    memory = base_memory(n.GAME_AAS)
    add_zones(memory, [(2, 2, 0.25, 45, 1, 3, (100, 200, 30)), (1, 1, 1.0, 40, 0, 0, (-50, 60, 26))])
    snapshot = n.MatchReader().read(memory)
    assert snapshot.mode == n.MODE_ZONES and snapshot.mission == "AS-Test.npj"
    assert [zone.letter for zone in snapshot.zones] == ["A", "B"]          # in zone order
    b = snapshot.zones[1]
    assert (b.team, b.secure, b.radius, b.friends, b.enemies) == (2, 0.25, 45.0, 1, 3)
    assert b.pos == (100.0, 200.0, 30.0)
    assert snapshot.score_limit == 100 and snapshot.limit_min == 30


def test_players_come_with_score_health_weapon_and_place():
    memory = base_memory(n.GAME_TDM)
    add_weapon(memory, 7, "M4")
    add_player(memory, 1, "Mako", 1, 0x50000000, pos=(10, 20, 3), kills=9, deaths=4, points=95,
               ping=61, health=72, weapon=0x0307)
    add_player(memory, 2, "Hex", 2, 0x50001000, alive=True, dead_body=True)
    add_player(memory, 3, "Waiting", 2, 0, state=5)
    mako, hex_, waiting = n.MatchReader().read(memory).players
    assert (mako.name, mako.team, mako.kills, mako.deaths, mako.points, mako.ping) == ("Mako", 1, 9, 4, 95, 61)
    assert (mako.alive, mako.health, mako.weapon, mako.pos) == (True, 72, "M4", (10.0, 20.0, 3.0))
    assert hex_.alive is False                     # a dead body is dead whatever the slot says
    assert (waiting.playing, waiting.alive, waiting.pos) == (False, False, None)


def test_team_scores_come_from_the_teams_own_records():
    memory = base_memory(n.GAME_TDM)
    for team, kills in ((1, 58), (2, 61)):
        record = bytearray(jp.TEAM_RECORD_STRIDE)
        struct.pack_into("<i", record, n.TEAM_STATS_OFFSET + 4 * n.STAT_KILLS, kills)
        struct.pack_into("<ii", record, jp.TEAM_HOLDERS_OFFSET, team, 100 * team)
        memory.put(jp.TEAM_RECORD_VA + jp.TEAM_RECORD_STRIDE * team, record)
    teams = n.MatchReader().read(memory).teams
    assert (teams[1].kills, teams[2].kills) == (58, 61)
    assert (teams[2].holders, teams[2].hold_s) == (2, 200)


def test_the_hill_is_found_with_its_real_size():
    memory = base_memory(n.GAME_TKOTH, mission="TK-Test.bms")
    add_pool(memory, 3, POOL3, [(12345, (0, 0, 0), 0, 0), (106006, (559, -1437, 35), fixed(8), 0)])
    snapshot = n.MatchReader().read(memory)
    assert snapshot.hills == (Hill((559.0, -1437.0, 35.0), 8.0),)
    assert snapshot.hill_limit_s == 420 and snapshot.hill_delta == 5


def test_a_flag_is_at_its_base_carried_or_dropped():
    memory = base_memory(n.GAME_FB, mission="FB-Test.bms")
    ball, _bay = add_pool(memory, 1, POOL1, [(n.ITEM_NEUTRAL_FLAG, (5, 5, 1), 0, 210),
                                             (n.ITEM_RED_BAY, (-200, 0, 1), 0, 0)])
    add_player(memory, 1, "Hex", 2, 0x50000000, pos=(40, -8, 2))
    reader = n.MatchReader()
    flag = reader.read(memory).flags[0]
    assert (flag.team, flag.carrier, flag.dropped) == (0, "", False)

    add_player(memory, 1, "Hex", 2, 0x50000000, pos=(40, -8, 2), carried=ball)
    snapshot = reader.read(memory)
    flag = snapshot.flags[0]
    assert (flag.carrier, flag.carrier_team, flag.pos) == ("Hex", 2, (40.0, -8.0, 2.0))   # it is where he is
    assert snapshot.bays == (Bay(2, (-200.0, 0.0, 1.0)),)
    assert n.nearest_bay(flag, snapshot) == pytest.approx(240.13, abs=0.01)
    assert snapshot.flag_goal == {1: 5, 2: 5}

    add_player(memory, 1, "Hex", 2, 0x50000000, pos=(40, -8, 2))
    block = bytearray(memory.blocks[POOL1])
    struct.pack_into("<i", block, n.ENTITY_RETURN_OFFSET, 180)        # lying there, counting down
    memory.put(POOL1, block)
    flag = reader.read(memory).flags[0]
    assert (flag.carrier, flag.dropped, flag.back_in) == ("", True, 180)


def test_the_round_clock_is_timed_so_a_faster_server_still_reads_right():
    clock = Clock()
    memory = base_memory(n.GAME_TDM, clock=62 * 600)
    reader = n.MatchReader(clock=clock)
    assert reader.read(memory).seconds_left == pytest.approx(600.0)          # a stock server until measured
    clock.now += 20.0
    memory.put(n.ROUND_CLOCK_VA, struct.pack("<i", 62 * 600 - 1250))         # 62.5 a second
    assert reader.read(memory).seconds_left == pytest.approx((62 * 600 - 1250) / 62.5)
    memory.put(n.ROUND_CLOCK_VA, struct.pack("<i", 0))
    assert reader.read(memory).seconds_left is None


def test_a_process_that_is_not_the_game_gives_nothing():
    memory = base_memory(n.GAME_TDM)
    memory.put(jp.CAPACITY_VA, struct.pack("<II", 0, 0))
    assert n.MatchReader().read(memory) is None
    assert n.MatchReader().read(Memory()) is None


def test_the_admin_port_alone_still_gives_players_and_kills():
    snapshot = n.plain_snapshot([{"name": "Mako", "team": "1", "kills": "7", "deaths": "2", "ping": "44"},
                                 {"name": "Hex", "team": "2", "kills": "3", "deaths": "-", "ping": "-"},
                                 {"name": "", "team": "1"}])
    assert snapshot.from_memory is False and snapshot.mode == n.MODE_PLAIN
    assert [(p.name, p.team, p.kills, p.deaths, p.ping) for p in snapshot.players] == [
        ("Mako", 1, 7, 2, 44), ("Hex", 2, 3, 0, None)]
    assert n.sides(snapshot)[1].big == "7" and n.headline(snapshot) == "Joint Ops ahead by 4 kills"


# ---- a picture into words --------------------------------------------------------------
def zones(*rows):
    return tuple(Zone(number, team, secure, 40.0, friends, enemies, (100.0 * number, 0.0, 0.0))
                 for number, team, secure, friends, enemies in rows)


def test_every_game_type_has_a_name_a_mode_and_a_way_to_win():
    for game_type in (n.GAME_DM, n.GAME_KOTH, n.GAME_FLAG_ME, n.GAME_TDM, n.GAME_TKOTH, n.GAME_AD,
                      n.GAME_CTF, n.GAME_FB, n.GAME_AAS, n.GAME_CAC, n.GAME_SD, 0x10020):
        snapshot = Snapshot(game_type=game_type, score_limit=100, hill_limit_s=420, flag_goal={1: 5, 2: 5})
        assert n.game_name(game_type) and snapshot.mode != n.MODE_PLAIN and n.win_rule(snapshot)
    assert n.game_name(n.GAME_FLAG_ME) == "Flag Me" and n.mode_of(0x10020) == n.MODE_COOP
    assert n.win_rule(Snapshot(game_type=n.GAME_TDM, score_limit=100)).startswith("First team to 100 kills")
    assert n.win_rule(Snapshot(game_type=n.GAME_FB, flag_goal={1: 5, 2: 5})) == "First team to 5 goals wins."
    assert n.mode_of(None) == n.MODE_PLAIN


def test_the_front_line_is_where_the_two_sides_meet():
    held = zones((1, 1, 1, 0, 0), (2, 1, 1, 0, 0), (3, 1, 1, 0, 0), (4, 2, 1, 0, 0), (5, 2, 1, 0, 0))
    assert n.front_line(Snapshot(game_type=n.GAME_AAS, zones=held)) == {3, 4}
    assert n.front_line(Snapshot(game_type=n.GAME_CAC, zones=held)) == {1, 2, 3, 4, 5}
    middle = zones((1, 1, 1, 0, 0), (2, 0, 0, 0, 0), (3, 2, 1, 0, 0))
    assert n.front_line(Snapshot(game_type=n.GAME_AAS, zones=middle)) == {2}


def test_a_zone_row_says_what_is_happening_to_it():
    secure, attacked, open_, fresh = zones((1, 1, 1.0, 0, 0), (2, 1, 0.6, 1, 2), (3, 1, 0.0, 0, 2),
                                           (4, 2, 0.3, 2, 0))
    assert n.zone_state(secure, set()) == ("Secure", "")
    assert n.zone_state(secure, {1}) == ("On the front line", "calm")
    assert n.zone_state(attacked, {2}) == ("Under attack", "hot")
    assert n.zone_state(open_, {3})[0].startswith("Open")
    assert n.zone_state(fresh, {4}) == ("Rebels securing it", "up")
    assert n.zone_state(Zone(5, 0, 0.0, 40.0, 0, 0, (0, 0, 0)), set()) == ("Nobody holds it", "calm")
    falling = Zone(1, 1, 0.9, 40.0, 0, 0, (0, 0, 0))       # nobody counted inside, but it fell since the last look
    assert n.zone_state(falling, set(), before=secure) == ("Under attack", "hot")


def test_inside_a_zone_is_a_flat_circle_with_a_height_limit():
    centre = (0.0, 0.0, 10.0)
    assert n.inside((30.0, 20.0, 10.0), centre, 40.0)
    assert not n.inside((30.0, 30.0, 10.0), centre, 40.0)              # 42 m away
    assert not n.inside((0.0, 0.0, 31.0), centre, 40.0)                # more than half the radius above
    assert n.inside((0.0, 0.0, 31.0), centre, 40.0, tall=False)        # the hill has no height limit
    assert not n.inside(None, centre, 40.0)


def test_the_score_strip_follows_what_decides_the_round():
    players = (Player("Mako", 1), Player("Hex", 2), Player("Lynx", 2))
    held = zones((1, 1, 1, 0, 0), (2, 1, 1, 0, 0), (3, 2, 1, 0, 0))
    zone_sides = n.sides(Snapshot(game_type=n.GAME_AAS, zones=held, players=players,
                                  teams={1: TeamScore(kills=4), 2: TeamScore(kills=6)}))
    assert (zone_sides[1].big, zone_sides[1].unit, zone_sides[2].big, zone_sides[2].unit) == ("2", "zones", "1", "zone")
    assert zone_sides[2].small == "6 kills, 2 players" and zone_sides[1].share == pytest.approx(2 / 3)

    hill = Snapshot(game_type=n.GAME_TKOTH, hill_limit_s=420,
                    teams={1: TeamScore(hold_s=272, holders=2), 2: TeamScore(hold_s=14)})
    assert n.sides(hill)[1].big == "2:28" and n.sides(hill)[1].small.startswith("2 on the hill")
    assert n.headline(hill) == "Joint Ops ahead by 4:18 on the hill"

    ball = Snapshot(game_type=n.GAME_FB, flag_goal={1: 5, 2: 5}, teams={1: TeamScore(caps=2), 2: TeamScore(caps=3)})
    assert (n.sides(ball)[2].big, n.sides(ball)[2].unit, n.sides(ball)[2].share) == ("3", "of 5", 0.6)
    assert n.headline(ball) == "Rebels ahead by 1 goal"

    tdm = Snapshot(game_type=n.GAME_TDM, score_limit=100, teams={1: TeamScore(kills=50), 2: TeamScore(kills=50)})
    assert n.sides(tdm)[1].unit == "of 100" and n.headline(tdm) == "Level"


def test_where_a_player_is():
    held = zones((3, 1, 1, 0, 0))
    snapshot = Snapshot(game_type=n.GAME_AAS, zones=held,
                        flags=(Flag(team=0, pos=(0, 0, 0), carrier="Hex", carrier_team=2),),
                        hills=(Hill((900.0, 0.0, 0.0), 8.0),))
    assert n.where(Player("Mako", 1, pos=(310.0, 5.0, 0.0)), snapshot) == "in zone C"
    assert n.where(Player("Hex", 2, pos=(310.0, 5.0, 0.0)), snapshot) == "has the ball"
    assert n.where(Player("Rook", 1, pos=(903.0, 2.0, 50.0)), snapshot) == "on the hill"
    assert n.where(Player("Sol", 2, alive=False), snapshot) == "dead"
    assert n.where(Player("Wren", 2, playing=False, alive=False), snapshot) == "not in yet"
    assert n.where(Player("Pike", 2, pos=(0.0, 500.0, 0.0)), snapshot) == ""


def test_leaders_for_the_games_without_teams():
    players = (Player("A", 1, kills=3, deaths=5), Player("B", 1, kills=9, deaths=2, hill_s=30, caps=1),
               Player("C", 1, kills=9, deaths=1, hill_s=200, caps=4))
    assert [row[0] for row in n.leaders(Snapshot(game_type=n.GAME_DM, players=players))] == ["C", "B", "A"]
    hill = n.leaders(Snapshot(game_type=n.GAME_KOTH, players=players, hill_limit_s=420))
    assert hill[0][:2] == ("C", "3:40")
    assert n.leaders(Snapshot(game_type=n.GAME_FLAG_ME, players=players))[0][:2] == ("C", "4")


def test_clock_text():
    assert [n.clock_text(s) for s in (None, 0, 59, 61, 600.9, 3725)] == ["-", "0:00", "0:59", "1:01", "10:00", "1:02:05"]


# ---- what just happened -------------------------------------------------------------------
def texts(events):
    return [text for text, _tone in events]


def as_map(*rows, mission="AS-Test.npj"):
    return Snapshot(game_type=n.GAME_AAS, mission=mission, zones=zones(*rows))


def test_the_feed_tells_a_zone_changing_hands_from_start_to_finish():
    feed = Feed()
    assert feed.update(as_map((1, 1, 1.0, 0, 0), (2, 2, 1.0, 1, 0))) == []            # the first look only remembers
    assert texts(feed.update(as_map((1, 1, 1.0, 0, 0), (2, 2, 0.8, 1, 3)))) == [
        "Joint Ops are attacking zone B (3 inside)"]
    assert feed.update(as_map((1, 1, 1.0, 0, 0), (2, 2, 0.5, 1, 2))) == []             # said once
    assert texts(feed.update(as_map((1, 1, 1.0, 0, 0), (2, 2, 0.0, 0, 2)))) == [
        "Zone B is open: Joint Ops can take it"]
    events = feed.update(as_map((1, 1, 1.0, 0, 0), (2, 1, 0.0, 2, 0)))
    assert events == [("Joint Ops took zone B", n.TONE_JO)]
    assert texts(feed.update(as_map((1, 1, 1.0, 0, 0), (2, 1, 1.0, 2, 0)))) == ["Joint Ops secured zone B"]
    assert texts(feed.update(as_map((1, 1, 1.0, 0, 1), (2, 1, 1.0, 2, 0)))) == [
        "Rebels are attacking zone A (1 inside)"]


def test_a_new_map_is_said_and_nothing_is_compared_across_it():
    feed = Feed()
    feed.update(as_map((1, 1, 1.0, 0, 0)))
    assert texts(feed.update(as_map((1, 2, 1.0, 0, 0), mission="AS-Other.npj"))) == ["New map: AS-Other.npj"]


def test_the_feed_follows_the_hill_the_ball_and_the_lead():
    feed = Feed()
    hill = lambda a, b: Snapshot(game_type=n.GAME_TKOTH, mission="TK", teams={1: TeamScore(holders=a),
                                                                                2: TeamScore(holders=b)})
    feed.update(hill(0, 0))
    assert texts(feed.update(hill(2, 0))) == ["Joint Ops hold the hill"]
    assert texts(feed.update(hill(2, 1))) == ["The hill is contested"]
    assert texts(feed.update(hill(0, 0))) == ["Nobody is on the hill"]

    feed = Feed()
    ball = lambda flag, caps=0: Snapshot(game_type=n.GAME_FB, mission="FB", flags=(flag,), flag_goal={1: 5, 2: 5},
                                         teams={1: TeamScore(), 2: TeamScore(caps=caps)})
    feed.update(ball(Flag(0, (0, 0, 0))))
    assert texts(feed.update(ball(Flag(0, (0, 0, 0), carrier="Hex", carrier_team=2)))) == ["Hex picked up the ball"]
    assert texts(feed.update(ball(Flag(0, (0, 0, 0), dropped=True, back_in=200)))) == ["Hex dropped the ball"]
    assert texts(feed.update(ball(Flag(0, (0, 0, 0))))) == ["The ball is back at its base"]
    assert texts(feed.update(ball(Flag(0, (0, 0, 0)), caps=1))) == ["Rebels scored (1 of 5)"]

    feed = Feed()
    tdm = lambda a, b: Snapshot(game_type=n.GAME_TDM, mission="TD", teams={1: TeamScore(kills=a), 2: TeamScore(kills=b)})
    feed.update(tdm(5, 5))
    assert texts(feed.update(tdm(5, 6))) == ["Rebels take the lead, 6 to 5"]
    assert feed.update(tdm(5, 7)) == []
