"""The daily tidy of the match records (wolfrat_matches.db), Dale 2026-12-16.

The records grow by about 1.1 MB a day (kills with positions, snapshots, ticks).
Once a day, between rounds, old rounds are removed with everything that belongs
to them (their kills, player spans, ticks and snapshots), plus old sessions:

* **A global box ticked (and a server key set):** only what the hub has
  CONFIRMED it took (``global_stats.Outbox`` writes that down when an upload is
  accepted), and only what ended before today (local midnight).  A round that
  has not reached the hub is NEVER removed: not one still in the queue, not one
  the hub refused, not one from before the box was ticked, not one played while
  both boxes were off.
  - With 'Use global TAC MMR' unticked (only the stats box), this PC's own
    rating still reads the records, so a confirmed round is also kept for
    KEEP_DAYS (90 days), as on a server with both boxes off.
* **Both boxes off:** this server's rating comes from its own records: the
  last KEEP_DAYS (90) days are kept, older rounds go (Dale via Wendy,
  2026-12-16).

What is never removed, whatever the rule: the open round, the newest ended
round, the newest session and the newest kill.  SQLite gives a new row the
highest id + 1, and the hub keys every upload by (server, local number), so
removing the newest row would let a new round take an old round's number and
overwrite it on the hub.  ``players`` and ``player_ips`` (names and scrambled
addresses for linked names) are small and stay.

Career totals (!stats, !rank, XP) are not in this file at all, so they never
change.  The local rating is worked out again from what is left.

After a tidy that removed anything, the file is compacted (VACUUM) and the
write-ahead log emptied, so it really gets smaller on disk.  The tidy runs on
the collector's own thread (the only writer), between rounds, so it never runs
while the collector writes.
"""

from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

KEEP_DAYS = 90
DAY = 86400.0
CHUNK = 500                     # ids per DELETE (SQLite's variable limit is 999 on old builds)
ROUND_TABLES = ("kills", "round_spans", "round_ticks", "snapshots")
LAST_DATE_KEY = "trimmed_on"    # meta: the local date of the last tidy (once a day)


@dataclass
class Plan:
    """What may go.  ``sent_rounds`` / ``sent_sessions``: ids the hub confirmed (None = no hub
    rule: the KEEP_DAYS rule alone).  ``keep_days``: None = no age floor beyond 'before today'."""
    sent_rounds: Optional[set] = None
    sent_sessions: Optional[set] = None
    keep_days: Optional[int] = KEEP_DAYS
    why: str = "both global boxes are off: the last %d days are kept" % KEEP_DAYS


@dataclass
class Result:
    rounds: int = 0
    sessions: int = 0
    loose_kills: int = 0
    size_before: int = 0
    size_after: int = 0
    compacted: bool = False
    problem: str = ""
    round_ids: list = field(default_factory=list)

    @property
    def removed(self) -> bool:
        return bool(self.rounds or self.sessions or self.loose_kills)


def local_midnight(now: float) -> float:
    """The start of today (local time) for the time ``now``."""
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def local_date(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def global_plan(sent_rounds: Iterable[int], sent_sessions: Iterable[int], use_mmr: bool) -> Plan:
    """A server with a global box ticked: confirmed-sent only; the 90-day floor too while this
    PC's own rating is in use (MMR box unticked)."""
    return Plan(sent_rounds=set(int(i) for i in sent_rounds), sent_sessions=set(int(i) for i in sent_sessions),
                keep_days=None if use_mmr else KEEP_DAYS,
                why=("a global box is ticked: rounds the hub has confirmed, ended before today"
                     + ("" if use_mmr else ", and older than %d days (this PC's own rating still reads them)"
                        % KEEP_DAYS)))


def _file_size(path: Optional[str]) -> int:
    total = 0
    if not path:
        return 0
    for suffix in ("", "-wal"):
        try:
            total += os.path.getsize(path + suffix)
        except OSError:
            pass
    return total


def _chunks(ids):
    ids = list(ids)
    for i in range(0, len(ids), CHUNK):
        yield ids[i:i + CHUNK]


def trim(db: sqlite3.Connection, plan: Plan, now: float, open_round_id: Optional[int] = None,
         path: Optional[str] = None, compact: bool = True) -> Result:
    """Remove what ``plan`` allows (see the module text), then compact the file.  ``db`` is the
    collector's own connection; nothing else writes to the file meanwhile."""
    out = Result(size_before=_file_size(path))
    cutoff = local_midnight(now)
    if plan.keep_days is not None:
        cutoff = min(cutoff, now - plan.keep_days * DAY)
    newest_ended = db.execute("SELECT MAX(id) FROM rounds WHERE ended IS NOT NULL").fetchone()[0]
    if newest_ended is not None:
        rows = db.execute("SELECT id FROM rounds WHERE ended IS NOT NULL AND ended < ? AND id < ?"
                          " ORDER BY id", (cutoff, newest_ended)).fetchall()
        ids = [r[0] for r in rows if r[0] != open_round_id]
        if plan.sent_rounds is not None:
            ids = [i for i in ids if i in plan.sent_rounds]
        for part in _chunks(ids):
            marks = ",".join("?" * len(part))
            for table in ROUND_TABLES:
                db.execute("DELETE FROM %s WHERE round_id IN (%s)" % (table, marks), part)
            db.execute("DELETE FROM rounds WHERE id IN (%s)" % marks, part)
        out.rounds, out.round_ids = len(ids), ids
    newest_session = db.execute("SELECT MAX(id) FROM sessions").fetchone()[0]
    if newest_session is not None:
        rows = db.execute('SELECT id FROM sessions WHERE "left" IS NOT NULL AND "left" < ? AND id < ?',
                          (cutoff, newest_session)).fetchall()
        ids = [r[0] for r in rows]
        if plan.sent_sessions is not None:
            ids = [i for i in ids if i in plan.sent_sessions]
        for part in _chunks(ids):
            db.execute("DELETE FROM sessions WHERE id IN (%s)" % ",".join("?" * len(part)), part)
        out.sessions = len(ids)
    if plan.sent_rounds is None:
        # Kills between rounds (rare): on a server with both boxes off, by age alone.  On a
        # global server they are kept: the hub's confirmation of them is not recorded.
        newest_kill = db.execute("SELECT MAX(id) FROM kills").fetchone()[0]
        if newest_kill is not None:
            cur = db.execute("DELETE FROM kills WHERE round_id IS NULL AND t < ? AND id < ?", (cutoff, newest_kill))
            out.loose_kills = max(0, cur.rowcount or 0)
    db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (LAST_DATE_KEY, local_date(now)))
    db.commit()
    if out.removed and compact:
        try:
            db.execute("VACUUM")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            out.compacted = True
        except sqlite3.Error as exc:
            # Busy (another reader held the file): the rows are gone; the file shrinks at the
            # next day's tidy.  Never a reason to stop the collector.
            out.problem = "the file could not be compacted this time (%s)" % exc
    out.size_after = _file_size(path)
    return out


def due(db: sqlite3.Connection, now: float) -> bool:
    """True when today's tidy has not run yet."""
    try:
        row = db.execute("SELECT value FROM meta WHERE key = ?", (LAST_DATE_KEY,)).fetchone()
    except sqlite3.Error:
        return False
    return row is None or row[0] != local_date(now)


def describe(result: Result, plan: Plan) -> str:
    """One log line in plain words."""
    if not result.removed:
        return "match records: daily tidy, nothing old enough to remove (%s)" % plan.why
    mb = lambda n: n / 1_048_576
    text = ("match records: daily tidy removed %d round%s and %d session%s (%s)"
            % (result.rounds, "" if result.rounds == 1 else "s", result.sessions,
               "" if result.sessions == 1 else "s", plan.why))
    if result.loose_kills:
        text += ", %d kill%s between rounds" % (result.loose_kills, "" if result.loose_kills == 1 else "s")
    if result.compacted:
        text += "; file %.1f MB -> %.1f MB" % (mb(result.size_before), mb(result.size_after))
    elif result.problem:
        text += "; " + result.problem
    return text


__all__ = ["Plan", "Result", "trim", "due", "describe", "global_plan", "local_midnight", "KEEP_DAYS"]
