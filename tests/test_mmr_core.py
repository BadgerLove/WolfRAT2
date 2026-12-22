"""Tests for the round tracker behind the match records (mmr_core.py; no server needed).

Started as Jointops_64Hz/mmr/test_mmr_core.py, the collector that ran beside our own server from
2026-11-29.  Since 2026-12-22 Keep stats says what it wrote back (put_back.py), so the rejoin test
hands those notes over; its numbers are the same."""
import json
import unittest

from wolfrat import mmr_core
from wolfrat.mmr_core import Frame, Player, Tracker
from wolfrat.put_back import PutBack

K, D, XP, SHOTS, ZONES = (mmr_core.NAMED[c] - 1 for c in ('kills', 'deaths', 'xp', 'shots', 'zones'))


def counters(kills=0, deaths=0, xp=0, shots=0, zones=0):
    c = [0] * mmr_core.COUNTERS
    c[K], c[D], c[XP], c[SHOTS], c[ZONES] = kills, deaths, xp, shots, zones
    c[mmr_core.NOT_A_COUNT - 1] = 1
    return c


def player(slot, name, team, joined=1000, state=6, **stats):
    return Player(slot, name, state, team, joined, counters(**stats), ip='hash-' + name)


class Sim:
    """Feeds the tracker one look a second."""

    def __init__(self, db=None):
        self.db = db or mmr_core.open_db(':memory:')
        self.tracker = Tracker(self.db, log=lambda text: None)
        self.t = 1_000_000.0

    def look(self, players, over=0, mission='AS-Test.npj', game=0x10010, server='4010:1', winner=0, draw=0, extra=None,
             notes=()):
        self.t += 1.0
        self.tracker.step(Frame(self.t, server, mission, game, over, players, winner=winner, draw=draw, extra=extra), self.t, notes)

    def spans(self):
        rows = self.db.execute('SELECT round_id, name_lower, team, seconds, xp, xp_end, kills, deaths, zones, at_end,'
                               ' restored FROM round_spans ORDER BY round_id, name_lower, team').fetchall()
        return [dict(zip(('round', 'name', 'team', 'seconds', 'xp', 'xp_end', 'kills', 'deaths', 'zones', 'at_end',
                          'restored'), r)) for r in rows]

    def rounds(self):
        rows = self.db.execute('SELECT id, mission, winner, draw_flag, end_seen, end_reason, partial_start, seconds,'
                               ' players_1, players_2, zones_1, zones_2 FROM rounds ORDER BY id').fetchall()
        return [dict(zip(('id', 'mission', 'winner', 'draw', 'end_seen', 'reason', 'partial', 'seconds', 'p1', 'p2',
                          'z1', 'z2'), r)) for r in rows]


class RoundTests(unittest.TestCase):
    def test_a_plain_round_is_counted_and_the_winner_kept(self):
        s = Sim()
        s.look([], over=1)                                  # the collector starts on an end board
        s.look([player(1, 'Ann', 1), player(2, 'Bob', 2)])
        for i in range(1, 11):
            s.look([player(1, 'Ann', 1, kills=i, xp=5 * i, shots=3 * i), player(2, 'Bob', 2, deaths=i)])
        extra = lambda: {'zones': {1: 4, 2: 1}, 'zones_total': 5, 'team1': {'score': [1]}, 'team2': {'score': [0]}}
        s.look([player(1, 'Ann', 1, state=7, kills=10, xp=52, shots=30), player(2, 'Bob', 2, state=7, deaths=10)],
               over=1, winner=1, extra=extra)
        (r,) = s.rounds()
        self.assertEqual((r['winner'], r['end_seen'], r['reason'], r['partial'], r['p1'], r['p2'], r['z1'], r['z2']),
                         (1, 1, 'round_end', 0, 1, 1, 4, 1))
        self.assertEqual(r['seconds'], 10.0)
        ann, bob = s.spans()
        self.assertEqual((ann['kills'], ann['xp'], ann['xp_end'], ann['seconds'], ann['at_end']), (10, 52, 2, 10.0, 1))
        self.assertEqual((bob['deaths'], bob['team'], bob['at_end']), (10, 2, 1))

    def test_a_team_change_makes_two_spans_and_loses_nothing(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1)])
        s.look([player(1, 'Ann', 1, kills=6, xp=30)])
        s.look([player(1, 'Ann', 2)])                       # Server_ChangeEntityTeam wiped the record
        s.look([player(1, 'Ann', 2, kills=2, xp=10)])
        s.look([player(1, 'Ann', 2, state=7, kills=2, xp=10)], over=1, winner=2)
        one, two = s.spans()
        self.assertEqual((one['team'], one['kills'], one['xp'], one['at_end']), (1, 6, 30, 0))
        self.assertEqual((two['team'], two['kills'], two['xp'], two['at_end']), (2, 2, 10, 1))
        row = s.db.execute("SELECT kills, xp, seconds_1, seconds_2, team_at_end FROM round_players").fetchone()
        self.assertEqual(row, (8, 40, 1.0, 2.0, 2))

    def test_stats_written_back_after_a_rejoin_are_not_counted_twice(self):
        s = Sim()
        hers = counters(kills=7, deaths=3, xp=40, shots=90)
        s.look([], over=1)
        s.look([player(1, 'Ann', 1), player(2, 'Bob', 2)])
        s.t += 9.0                                          # three deaths take a real player a few seconds
        s.look([player(1, 'Ann', 1, kills=7, deaths=3, xp=40, shots=90), player(2, 'Bob', 2)])
        s.look([player(2, 'Bob', 2)])                       # Ann drops
        s.look([player(3, 'Ann', 1, joined=2000), player(2, 'Bob', 2)])                                   # back, empty
        s.look([player(3, 'Ann', 1, joined=2000, kills=7, deaths=3, xp=40, shots=90), player(2, 'Bob', 2)],
               notes=[PutBack('3:2000', '1:1000', counters(), hers)])                                      # restored
        s.look([player(3, 'Ann', 2, joined=2000), player(2, 'Bob', 2)])                                   # picks a team: wiped
        s.look([player(3, 'Ann', 2, joined=2000, kills=8, deaths=3, xp=45, shots=95), player(2, 'Bob', 2)],
               notes=[PutBack('3:2000', '3:2000', counters(), hers)])                                      # restored + 1 kill
        s.look([player(3, 'Ann', 2, joined=2000, state=7, kills=8, deaths=3, xp=45, shots=95), player(2, 'Bob', 2, state=7)],
               over=1, winner=2)
        ann = [x for x in s.spans() if x['name'] == 'ann']
        self.assertEqual([(x['team'], x['kills'], x['deaths'], x['xp']) for x in ann], [(1, 7, 3, 40), (2, 1, 0, 5)])
        self.assertEqual(sum(x['restored'] for x in ann), 2)

    def test_xp_can_go_down_but_kills_never_do(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1)])
        s.look([player(1, 'Ann', 1, kills=2, xp=10)])
        s.look([player(1, 'Ann', 1, kills=2, xp=4)])        # a penalty
        s.look([player(1, 'Ann', 1, state=7, kills=2, xp=4)], over=1)
        (ann,) = s.spans()
        self.assertEqual((ann['kills'], ann['xp']), (2, 4))

    def test_last_rounds_board_is_not_counted_into_the_next_round(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1)])
        s.look([player(1, 'Ann', 1, kills=9, xp=50)])
        s.look([player(1, 'Ann', 1, state=7, kills=9, xp=50)], over=1, winner=1)
        s.look([player(1, 'Ann', 1, state=7, kills=9, xp=50)], over=1, winner=1)
        s.look([player(1, 'Ann', 1, kills=9, xp=50)], mission='AS-Next.npj')      # latch down, record not wiped yet
        s.look([player(1, 'Ann', 1)], mission='AS-Next.npj')
        s.look([player(1, 'Ann', 1, kills=1, xp=5)], mission='AS-Next.npj')
        s.look([player(1, 'Ann', 1, state=7, kills=1, xp=5)], over=1, mission='AS-Next.npj')
        first, second = s.spans()
        self.assertEqual((first['kills'], second['kills'], second['xp']), (9, 1, 5))
        self.assertEqual([r['partial'] for r in s.rounds()], [0, 0])

    def test_a_round_found_under_way_is_marked_and_keeps_the_board(self):
        s = Sim()
        s.look([player(1, 'Ann', 1, kills=12, xp=70)])      # the collector's first look
        s.look([player(1, 'Ann', 1, state=7, kills=12, xp=70)], over=1, winner=1)
        (r,) = s.rounds()
        self.assertEqual(r['partial'], 1)
        self.assertEqual(s.spans()[0]['kills'], 12)

    def test_a_map_change_with_no_end_seen_closes_the_round_without_a_winner(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1)])
        s.look([player(1, 'Ann', 1, kills=1)])
        s.look([player(1, 'Ann', 1)], mission='AS-Other.npj')
        first = s.rounds()[0]
        self.assertEqual((first['reason'], first['end_seen'], first['winner']), ('map_changed_unseen', 0, None))

    def test_an_empty_server_leaves_no_rounds(self):
        s = Sim()
        s.look([], over=1)
        for mission in ('A.npj', 'B.npj'):
            s.look([], mission=mission)
            s.look([], mission=mission)
            s.look([], over=1, mission=mission)
        self.assertEqual(s.rounds(), [])

    def test_spectators_and_joiners_get_no_time(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1), player(2, 'Cam', 0), player(3, 'Dee', 1, state=3)])
        s.look([player(1, 'Ann', 1), player(2, 'Cam', 0), player(3, 'Dee', 1, state=3)])
        s.look([player(1, 'Ann', 1, state=7)], over=1)
        self.assertEqual([x['name'] for x in s.spans()], ['ann'])

    def test_a_restart_carries_the_round_on(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1)])
        for i in range(1, 21):
            s.look([player(1, 'Ann', 1, kills=i)])
        again = Sim(s.db)                                   # the collector restarts
        again.t = s.t + 10
        again.look([player(1, 'Ann', 1, kills=22)])
        again.look([player(1, 'Ann', 1, state=7, kills=22)], over=1, winner=1)
        (r,) = again.rounds()
        self.assertEqual((r['winner'], r['partial']), (1, 0))
        self.assertEqual(again.spans()[0]['kills'], 22)
        self.assertEqual(again.db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 1)

    def test_a_restart_much_later_closes_the_old_round(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1)])
        for i in range(1, 21):
            s.look([player(1, 'Ann', 1, kills=i)])
        again = Sim(s.db)
        again.t = s.t + 900
        again.look([player(1, 'Ann', 1, kills=40)])
        self.assertEqual([r['reason'] for r in again.rounds()], ['collector_stopped', None])

    def test_the_server_stopping_closes_the_round(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1)])
        s.look([player(1, 'Ann', 1, kills=3)])
        for i in range(40):
            s.t += 1
            s.tracker.step(None, s.t)
        self.assertEqual(s.rounds()[0]['reason'], 'server_stopped')

    def test_kills_go_to_the_open_round_and_the_last_one_to_the_round_just_ended(self):
        s = Sim()
        s.look([], over=1)
        s.look([player(1, 'Ann', 1), player(2, 'Bob', 2)])
        s.tracker.kill({'t': s.t + 0.5, 'how': 'kill', 'killer_lower': 'ann', 'victim_lower': 'bob'})
        s.look([player(1, 'Ann', 1, kills=1), player(2, 'Bob', 2, deaths=1)])
        s.look([player(1, 'Ann', 1, state=7, kills=2), player(2, 'Bob', 2, state=7, deaths=2)], over=1, winner=1)
        s.tracker.kill({'t': s.t - 0.3, 'how': 'kill', 'killer_lower': 'ann', 'victim_lower': 'bob'})
        s.tracker.kill({'t': s.t + 30, 'how': 'kill', 'killer_lower': 'ann', 'victim_lower': 'bob'})
        self.assertEqual([r[0] for r in s.db.execute('SELECT round_id FROM kills ORDER BY id')], [1, 1, None])

    def test_ticks_snapshots_sessions_and_ips(self):
        s = Sim()
        s.look([], over=1)
        extra = lambda: {'zones': {1: 2, 2: 3}, 'zones_total': 5, 'team1': {'score': [7]}, 'team2': {'score': [9]}}
        for i in range(70):
            s.look([player(1, 'Ann', 1, kills=i, xp=5 * i), player(2, 'Bob', 2)], extra=extra)
        s.look([player(2, 'Bob', 2)], extra=extra)
        ticks = s.db.execute('SELECT players_1, players_2, zones_1, zones_2, team2_json FROM round_ticks').fetchall()
        self.assertEqual(len(ticks), 3)
        self.assertEqual(ticks[0][:4], (1, 1, 2, 3))
        self.assertEqual(json.loads(ticks[0][4])['score'], [9])
        snap = s.db.execute("SELECT kills, xp FROM snapshots WHERE name_lower = 'ann'").fetchall()
        self.assertEqual(snap, [(60, 300)])
        left = s.db.execute("SELECT name_lower, left IS NOT NULL FROM sessions ORDER BY name_lower").fetchall()
        self.assertEqual(left, [('ann', 1), ('bob', 0)])
        self.assertEqual(s.db.execute("SELECT ip_hash, times FROM player_ips WHERE name_lower = 'ann'").fetchone(),
                         ('hash-Ann', 1))

    def test_ip_hash_hides_the_ip_and_is_steady(self):
        a = mmr_core.ip_hash(bytes([10, 1, 2, 3]), b'salt')
        self.assertEqual(a, mmr_core.ip_hash(bytes([10, 1, 2, 3]), b'salt'))
        self.assertNotEqual(a, mmr_core.ip_hash(bytes([10, 1, 2, 3]), b'other'))
        self.assertEqual(mmr_core.ip_hash(b'\0\0\0\0', b'salt'), '')
        self.assertEqual(len(a), 16)


if __name__ == '__main__':
    unittest.main()
