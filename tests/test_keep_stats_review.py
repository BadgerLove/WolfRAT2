"""review-1215 tabs-players: Restore disconnected stats.

- #12: nothing is written into the server while Manual mode is quiet (a second WolfRAT
  on the same server is put in Manual mode by the per-server lock, so it no longer
  gives the score back a second time);
- #13: a saved score goes back only to the address the player left from;
- #17: the box says why it is waiting (the Weather tab's reason), not always
  'needs the server running on this PC'.
"""

from tests.test_keep_stats_hung import AWAY, HOME, join
from tests.test_keep_stats import Clock, FakeServer
from wolfrat.keep_stats import KILLS, StatsKeeper, status_text, waiting_text


def _keeper():
    clock = Clock()
    return StatsKeeper(clock=clock), clock


def test_manual_mode_writes_nothing(monkeypatch):
    server = FakeServer(capacity=8)
    keeper, _clock = _keeper()
    quiet = [True]
    keeper.quiet = lambda: quiet[0]
    seen = []
    keeper.watch = lambda slots, rebased: seen.append(len(slots))
    join(server, 1, "OscarMike")
    server.play(1, kills=30, deaths=5, points=240)
    keeper.tick(server)
    server.leave(1)
    keeper.tick(server)
    join(server, 2, "OscarMike")
    keeper.tick(server)
    keeper.tick(server)
    assert server.writes == []
    assert server.get(2, KILLS) == 0
    assert seen                                   # the stats box still counts
    assert status_text(keeper).startswith("Held - Manual mode")


def test_a_score_goes_back_only_to_the_same_address():
    server = FakeServer(capacity=8)
    keeper, _clock = _keeper()
    join(server, 1, "OscarMike", ip=HOME)
    server.play(1, kills=30, deaths=5, points=240)
    keeper.tick(server)
    server.leave(1)
    keeper.tick(server)
    join(server, 2, "OscarMike", ip=AWAY)        # somebody else under his name
    keeper.tick(server)
    keeper.tick(server)
    assert server.get(2, KILLS) == 0
    assert "OscarMike" in keeper.saved           # still kept for the real one
    server.leave(2)
    keeper.tick(server)
    join(server, 3, "OscarMike", ip=HOME)        # he comes back
    keeper.tick(server)
    keeper.tick(server)
    assert server.get(3, KILLS) == 30


def test_waiting_says_the_real_reason():
    keeper, _clock = _keeper()
    assert status_text(keeper, "This server's exe is not the Joint Ops build WolfRAT's memory map "
                               "was made for.").startswith("Waiting - This server's exe")
    assert status_text(keeper) == waiting_text("") == "Waiting - needs the server running on this PC."
