"""The daily tidy of the match records (wolfrat_matches.db), Dale 2026-12-16 ('no massive records').

The records grow by about 1.1 MB a day (kills with positions, snapshots, ticks).
Once a day, between rounds, old rounds are removed with everything that belongs
to them (their kills, player spans, ticks and snapshots), plus old sessions:

* **A global box ticked (and a server key set):**
  - what the hub has CONFIRMED it took (``global_stats.Outbox`` writes that down
    when an upload is accepted) goes once it ended before today (local midnight);
  - every other round goes once it is older than KEEP_DAYS (90 days), but ONLY
    when it can never be sent any more: at or below the link's 'sent' mark (the
    link only ever sends rounds above it; ticking a box again moves the mark past
    everything that started before the tick) and not waiting in the send queue.
    That covers rounds from before the first tick, a seeded server's imported
    history, rounds played while both boxes were off, rounds the hub refused and
    rounds sent before confirmations were written down (round 3b, Wendy for Dale).
  - Anything still in the queue, or above the marks (it WILL be sent), is never
    removed.  Before the hub has said hello (no mark yet) only confirmed rounds go.
  - With 'Use global TAC MMR' unticked (only the stats box), this PC's own
    rating still reads the records, so a confirmed round is also kept for
    KEEP_DAYS, as on a server with both boxes off.
* **Both boxes off (or no key):** this server's rating comes from its own records:
  the last KEEP_DAYS days are kept, older rounds go (Dale via Wendy, 2026-12-16).
  Ticking a box again never sends a round that started before the tick, so none
  of these can be sent later; the queue is still never touched.

What is never removed, whatever the rule: the open round, the newest ended
round, the newest session and the newest kill.  SQLite gives a new row the
highest id + 1, and the hub keys every upload by (server, local number), so
removing the newest row would let a new round take an old round's number and
overwrite it on the hub (and the link would take the file for a replaced one).
``players`` and ``player_ips`` (names and scrambled addresses for linked names)
are small and stay.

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
from typing import Iterable, Optional

KEEP_DAYS = 90
DAY = 86400.0
CHUNK = 500                     # ids per DELETE (SQLite's variable limit is 999 on old builds)
ROUND_TABLES = ("kills", "round_spans", "round_ticks", "snapshots")
LAST_DATE_KEY = "trimmed_on"    # meta: the local date of the last tidy (once a day)


@dataclass
class Plan:
    """What may go.

    ``sent_rounds`` / ``sent_sessions``: ids the hub confirmed; None = no hub rule (a server
    not on the hub: every row older than KEEP_DAYS goes).  ``keep_days``: the age floor for
    CONFIRMED rows (None = 'before today').  ``never_sent_round`` / ``never_sent_session`` /
    ``never_sent_kill``: the link's marks: rows at or below them are never sent again, so they
    go after KEEP_DAYS like on a local server (None = not known: only confirmed rows go).
    ``queued_*``: ids waiting in the send queue: never removed, whatever the rule.
    ``open_sessions``: sessions sent while still open (sent again when they end): never removed."""
    sent_rounds: Optional[set] = None
    sent_sessions: Optional[set] = None
    keep_days: Optional[int] = KEEP_DAYS
    never_sent_round: Optional[int] = None
    never_sent_session: Optional[int] = None
    never_sent_kill: Optional[int] = None
    queued_rounds: set = field(default_factory=set)
    queued_sessions: set = field(default_factory=set)
    queued_kills: set = field(default_factory=set)
    open_sessions: set = field(default_factory=set)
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


def _ints(values) -> set:
    out = set()
    for v in values or ():
        try:
            out.add(int(v))
        except (TypeError, ValueError):
            pass
    return out


def global_plan(sent_rounds: Iterable[int], sent_sessions: Iterable[int], use_mmr: bool,
                never_sent_round: Optional[int] = None, never_sent_session: Optional[int] = None,
                never_sent_kill: Optional[int] = None, queued_rounds=(), queued_sessions=(), queued_kills=(),
                open_sessions=()) -> Plan:
    """A server with a global box ticked (see the module text)."""
    why = "a global box is ticked: rounds the hub has confirmed, ended before today"
    if not use_mmr:
        why += ", and older than %d days (this PC's own rating still reads them)" % KEEP_DAYS
    why += "; rounds that will never be sent, older than %d days" % KEEP_DAYS
    if never_sent_round is None:
        why += " (not yet: the hub has not answered this run)"
    return Plan(sent_rounds=_ints(sent_rounds), sent_sessions=_ints(sent_sessions),
                keep_days=None if use_mmr else KEEP_DAYS,
                never_sent_round=never_sent_round, never_sent_session=never_sent_session,
                never_sent_kill=never_sent_kill, queued_rounds=_ints(queued_rounds),
                queued_sessions=_ints(queued_sessions), queued_kills=_ints(queued_kills),
                open_sessions=_ints(open_sessions), why=why)


def local_plan(queued_rounds=(), queued_sessions=(), queued_kills=()) -> Plan:
    """Both boxes off (or no key): KEEP_DAYS, never touching the send queue."""
    return Plan(queued_rounds=_ints(queued_rounds), queued_sessions=_ints(queued_sessions),
                queued_kills=_ints(queued_kills))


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


def _may_go(row_id: int, ended: float, sent: Optional[set], limit: Optional[int],
            confirmed_cutoff: float, old_cutoff: float) -> bool:
    if sent is None:                                  # not on the hub: age alone
        return ended < old_cutoff
    if row_id in sent and ended < confirmed_cutoff:
        return True
    return limit is not None and row_id <= limit and ended < old_cutoff


def choose(db: sqlite3.Connection, plan: Plan, now: float, open_round_id: Optional[int] = None) -> tuple:
    """(round ids, session ids, loose kill ids) the plan removes.  Reads only."""
    midnight = local_midnight(now)
    old_cutoff = min(midnight, now - KEEP_DAYS * DAY)
    confirmed_cutoff = midnight if plan.keep_days is None else min(midnight, now - plan.keep_days * DAY)
    rounds, sessions, kills = [], [], []
    newest = db.execute("SELECT MAX(id) FROM rounds WHERE ended IS NOT NULL").fetchone()[0]
    if newest is not None:
        for rid, ended in db.execute("SELECT id, ended FROM rounds WHERE ended IS NOT NULL AND id < ?"
                                     " ORDER BY id", (newest,)):
            if rid == open_round_id or rid in plan.queued_rounds:
                continue
            if _may_go(rid, ended, plan.sent_rounds, plan.never_sent_round, confirmed_cutoff, old_cutoff):
                rounds.append(rid)
    newest = db.execute("SELECT MAX(id) FROM sessions").fetchone()[0]
    if newest is not None:
        for sid, left in db.execute('SELECT id, "left" FROM sessions WHERE "left" IS NOT NULL AND id < ?'
                                    " ORDER BY id", (newest,)):
            if sid in plan.queued_sessions or sid in plan.open_sessions:
                continue
            if _may_go(sid, left, plan.sent_sessions, plan.never_sent_session, confirmed_cutoff, old_cutoff):
                sessions.append(sid)
    # Kills between rounds (rare): no confirmation is written down for them, so on the hub only
    # those at or below the kill mark (never sent again) go, after KEEP_DAYS.
    newest = db.execute("SELECT MAX(id) FROM kills").fetchone()[0]
    if newest is not None and (plan.sent_rounds is None or plan.never_sent_kill is not None):
        limit = newest - 1 if plan.sent_rounds is None else min(newest - 1, plan.never_sent_kill)
        for kid, in db.execute("SELECT id FROM kills WHERE round_id IS NULL AND t < ? AND id <= ? ORDER BY id",
                               (old_cutoff, limit)):
            if kid not in plan.queued_kills:
                kills.append(kid)
    return rounds, sessions, kills


def trim(db: sqlite3.Connection, plan: Plan, now: float, open_round_id: Optional[int] = None,
         path: Optional[str] = None, compact: bool = True) -> Result:
    """Remove what ``plan`` allows (see the module text), then compact the file.  ``db`` is the
    collector's own connection; nothing else writes to the file meanwhile."""
    out = Result(size_before=_file_size(path))
    rounds, sessions, kills = choose(db, plan, now, open_round_id)
    for part in _chunks(rounds):
        marks = ",".join("?" * len(part))
        for table in ROUND_TABLES:
            db.execute("DELETE FROM %s WHERE round_id IN (%s)" % (table, marks), part)
        db.execute("DELETE FROM rounds WHERE id IN (%s)" % marks, part)
    for part in _chunks(sessions):
        db.execute("DELETE FROM sessions WHERE id IN (%s)" % ",".join("?" * len(part)), part)
    for part in _chunks(kills):
        db.execute("DELETE FROM kills WHERE round_id IS NULL AND id IN (%s)" % ",".join("?" * len(part)), part)
    out.rounds, out.round_ids, out.sessions, out.loose_kills = len(rounds), rounds, len(sessions), len(kills)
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


__all__ = ["Plan", "Result", "trim", "choose", "due", "describe", "global_plan", "local_plan",
           "local_midnight", "KEEP_DAYS"]
