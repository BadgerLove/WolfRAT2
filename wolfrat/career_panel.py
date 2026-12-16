"""The "Stats, XP and ranks" box in the Players tab.

Owns the settings file, the totals database and the `CareerTracker`.  The Save
player stats box reads the server once a second and hands every player on
(``KeepStatsPanel.set_watcher``); the Mods tab asks this box for the !stats and
!rank replies; the main window gives it somewhere to log and to announce.
"""

from __future__ import annotations

import json
import os
import time
from typing import Callable, Optional

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                             QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout)

from wolfrat import safe_store
from wolfrat import career
from wolfrat.career import CareerStore, CareerTracker, Rank, build_ranks
from wolfrat.kill_feed_memory import KillFeedMemory

SETTINGS_FILE = "wolfrat_career.json"
DATABASE_FILE = "wolfrat_career.db"
FLUSH_MS = 10000
LINKED_SECONDS = 5.0
SETTLE_SECONDS = 180.0     # global stats: a finished round the hub has not counted by then never will be
DEFAULTS = {"track": True, "stats": True, "rank": True, "announce": True, "announce_from": 6,
            "tone": True}


class RanksDialog(QDialog):
    """Every rank: its name and the XP it needs.  The number is its place in XP order."""

    def __init__(self, ranks, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Player ranks")
        self.resize(420, 620)
        layout = QVBoxLayout(self)
        note = QLabel("Ranks are numbered in XP order. The first rank always starts at 0 XP.\n"
                      "XP is the game's own exp points, as on the end-of-round board.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Rank name", "XP needed"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        self._fill((rank.name, rank.xp) for rank in ranks)
        row = QHBoxLayout()
        for text, slot in (("Add rank", self._add), ("Remove selected", self._remove),
                           ("Back to the default ranks", self._defaults)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.problem_lbl = QLabel()
        self.problem_lbl.setWordWrap(True)
        self.problem_lbl.setStyleSheet("color: #c03030;")
        layout.addWidget(self.problem_lbl)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self) -> None:
        """Never close with a row that can't be read: it would be dropped without a word."""
        bad = self.bad_rows()
        if bad:
            self.table.clearSelection()
            for at in bad:
                self.table.selectRow(at)
            self.problem_lbl.setText(
                "Row " + ", ".join(str(at + 1) for at in bad) + ": the XP must be a whole number "
                "(for example 5000, 5,000 or 5k). Fix or remove the marked rows, then press OK.")
            return
        super().accept()

    def _fill(self, rows) -> None:
        self.table.setRowCount(0)
        for name, xp in rows:
            self._append(name, xp)

    def _append(self, name: str, xp: int) -> None:
        at = self.table.rowCount()
        self.table.insertRow(at)
        self.table.setItem(at, 0, QTableWidgetItem(str(name)))
        self.table.setItem(at, 1, QTableWidgetItem(str(xp)))

    def _add(self) -> None:
        rows = self.rows()
        top = max((xp for _name, xp in rows), default=0)
        self._append("New rank", top + 1000)
        self.table.scrollToBottom()

    def _remove(self) -> None:
        for at in sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(at)

    def _defaults(self) -> None:
        self._fill(career.DEFAULT_RANKS)

    @staticmethod
    def parse_xp(text: str) -> Optional[int]:
        """'5000', '5,000', '9 000', '5k', '1.5k', '2m' -> the number; anything else None."""
        raw = str(text or "").replace(",", "").replace(" ", "").replace(" ", "").lower()
        scale = 1
        if raw.endswith("k"):
            raw, scale = raw[:-1], 1000
        elif raw.endswith("m"):
            raw, scale = raw[:-1], 1000000
        if not raw or not raw.isascii():
            return None
        try:
            value = float(raw) * scale
        except ValueError:
            return None
        if value < 0 or value != value or value > 10 ** 12 or (scale == 1 and not raw.isdigit()):
            return None
        return int(round(value))

    def _row(self, at: int) -> tuple:
        name = self.table.item(at, 0).text().strip() if self.table.item(at, 0) else ""
        xp = self.parse_xp(self.table.item(at, 1).text() if self.table.item(at, 1) else "")
        return name, xp

    def bad_rows(self) -> list:
        """Rows with a name but an XP that can't be read (an empty row is just left out)."""
        bad = []
        for at in range(self.table.rowCount()):
            name, xp = self._row(at)
            raw = self.table.item(at, 1).text().strip() if self.table.item(at, 1) else ""
            if (name or raw) and (not name or xp is None):
                bad.append(at)
        return bad

    def rows(self) -> list:
        found = []
        for at in range(self.table.rowCount()):
            name, xp = self._row(at)
            if name and xp is not None:
                found.append((name, xp))
        return found


class _HandleReader:
    """KillFeedMemory's reader, on a server handle somebody else holds (never released here)."""

    def __init__(self, source: Callable[[], object]) -> None:
        self._source = source
        self.status = "Server's memory not read on this PC."

    def handle(self):
        try:
            return self._source()
        except Exception:
            return None

    @property
    def pid(self):
        mem = self.handle()
        if mem is None:
            return None
        return getattr(mem, "pid", None) or id(mem)     # a new handle = a new count

    def release(self, _why: str) -> None:
        pass


class CareerPanel(QGroupBox):
    def __init__(self, folder: str, log: Callable[[str], None] = lambda _text: None,
                 announce: Callable[[str], None] = lambda _text: None,
                 chat_limit: Callable[[], int] = lambda: 59,
                 colour: Callable[[], bool] = lambda: False,
                 tone: Callable[[str, str], bool] = lambda _name, _text: False,
                 parent=None) -> None:
        super().__init__("Stats, XP and ranks", parent)
        self._path = os.path.join(folder, SETTINGS_FILE)
        self._log = log
        self._announce = announce
        self._chat_limit = chat_limit
        self._colour = colour            # long chat server: the lines go out in colour
        self._tone = tone                # (name, line) -> True when the line went out with the sound
        saved = self._load()
        self._settings = {key: saved.get(key, default) for key, default in DEFAULTS.items()}
        self._ranks = build_ranks(saved.get("ranks") or career.DEFAULT_RANKS)
        self._observed_at: Optional[float] = None
        self.store: Optional[CareerStore] = None
        self.tracker: Optional[CareerTracker] = None
        # Global TAC stats and ranks (global_stats.GlobalLink): with the box ticked, !stats, !rank,
        # !kd, rank ups and the web admin read the hub's totals and ladder.  This PC's totals are
        # still counted, so unticking falls back at once.
        self.global_link = None
        # The server handle the Save player stats box reads with (main window wiring): the best
        # streak comes from the kill feed in the order things happened (Dale 2026-12-15).
        self.memory_source: Callable[[], object] = lambda: None
        self.waiting_reason: Callable[[], str] = lambda: ""     # why there's no server (04 #17)
        self._feed = KillFeedMemory(reader=_HandleReader(lambda: self.memory_source()))
        self._offsets: dict = {}          # name_lower -> {version, hub XP, XP here the hub has not counted yet}
        self._announced: dict = {}        # name_lower -> highest rank announced (global mode, this run)
        self._deferred: dict = {}         # name_lower -> rank reached in a round the hub will not count (yet)
        try:
            self.store = CareerStore(os.path.join(folder, DATABASE_FILE))
            self.tracker = CareerTracker(self.store, ranks=self.ranks, ranked_up=self._ranked_up,
                                         xp_offset=self._xp_offset, log=self._log)
        except Exception as exc:                 # a locked or broken file: the rest of WolfRAT still runs
            self._log(f"could not open {DATABASE_FILE}: {exc}")
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._flush)
        self._timer.start(FLUSH_MS)

    # ---- settings file ----------------------------------------------------------
    _LABEL = "Your ranks and XP settings (wolfrat_career.json)"

    def _load(self) -> dict:
        # safe_store (review-1215 17-core pattern 1): BOM-tolerant; a damaged
        # file is kept as .damaged-<date> and the owner told, never read as
        # "no settings" and saved over.
        # One wrong value falls back to its own default (04-players: the
        # owner's ranks are never swapped for the 50 defaults because of it).
        data = safe_store.load_data(self._path, label=self._LABEL)
        for key, default in DEFAULTS.items():
            if key in data:
                data[key] = safe_store.pick(data, key, default, type(default), label=self._LABEL)
        if "ranks" in data and not isinstance(data["ranks"], list):
            safe_store.pick(data, "ranks", [], list, label=self._LABEL)      # one log line
            del data["ranks"]
        elif "ranks" in data:
            data["ranks"] = [row for row in data["ranks"]
                             if isinstance(row, list) and len(row) == 2 and isinstance(row[0], str)]
        return data

    def _save(self) -> None:
        data = dict(self._settings)
        data["ranks"] = [[rank.name, rank.xp] for rank in self._ranks]
        safe_store.save(self._path, data, label=self._LABEL)

    # ---- what the rest of WolfRAT asks ------------------------------------------
    @property
    def tracking(self) -> bool:
        return bool(self._settings["track"]) and self.tracker is not None

    def ranks(self) -> tuple:
        view = self._global()
        return view.ranks if view is not None else self._ranks

    def _global(self):
        link = getattr(self, "global_link", None)
        if link is None:
            return None
        try:
            return link.view_stats()
        except Exception:
            return None

    def _xp_offset(self, name: str, gained: int = 0, new_round: bool = False) -> int:
        """Global XP beyond this PC's total (0 with the box off), so that this PC's XP + the offset = the
        hub's XP + what this server has earned that the hub has not counted yet.

        Review 2026-12-15, 04-players 37: the offset used to be worked out again from each new hub
        table, and a table that did not hold the open round yet threw away the XP earned in it, so
        most rank-ups were never seen on a busy hub.  Now the XP earned here is kept as 'not counted
        yet' (the open round, and finished rounds) and taken off only as the hub's number grows; a
        finished round the hub has still not counted SETTLE_SECONDS after everything reached it is
        one it will not count (fewer than 4 players, co-op), and is dropped."""
        view = self._global()
        if view is None:
            return 0
        key = name.strip().lower()
        now = time.monotonic()
        hub_xp = view.xp(name) or 0
        local = self.store.peek(name) if self.store is not None else None
        local_xp = local.xp if local is not None else 0
        st = self._offsets.get(key)
        if st is None:
            st = self._offsets[key] = {"version": view.version, "hub": hub_xp, "open": 0, "done": []}
        else:
            if new_round and st["open"]:
                st["done"].append([st["open"], now])
                st["open"] = 0
            if view.version != st["version"]:
                growth = hub_xp - st["hub"]
                st["version"], st["hub"] = view.version, hub_xp
                for chunk in st["done"]:                   # the hub counts the oldest rounds first
                    if growth <= 0:
                        break
                    take = min(max(chunk[0], 0), growth)
                    chunk[0] -= take
                    growth -= take
                if growth > 0 and st["open"] > 0:          # a leaver's upload carries the open round so far
                    st["open"] -= min(st["open"], growth)
            settled = self._hub_settled()
            st["done"] = [c for c in st["done"] if c[0] > 0 and not (settled and now - c[1] > SETTLE_SECONDS)]
        pending = st["open"] + sum(c[0] for c in st["done"])
        st["open"] += int(gained or 0)
        self._release_deferred(key, local.name if local is not None else name, hub_xp, hub_xp + pending)
        return hub_xp + pending - local_xp

    def _hub_settled(self) -> bool:
        link = getattr(self, "global_link", None)
        try:
            return bool(link is not None and link.settled())
        except Exception:
            return False

    def _round_counts(self) -> Optional[bool]:
        """Will the hub count the round being played (4 real players, not co-op)?  None = not known."""
        link = getattr(self, "global_link", None)
        try:
            return link.round_counts() if link is not None else None
        except Exception:
            return None

    def _release_deferred(self, key: str, name: str, hub_xp: int, estimate: int) -> None:
        """A rank reached in a round the hub would not count: announce it once the round counts (a 4th
        player came) or the hub's own number holds it; forget it when the XP turned out not to count."""
        held = self._deferred.get(key)
        if held is None:
            return
        if estimate < held.xp:
            del self._deferred[key]
            return
        if hub_xp >= held.xp or self._round_counts() is True:
            del self._deferred[key]
            self._ranked_up(name, held)

    def peek(self, name: str):
        """A player's totals for showing (web admin): the hub's with global stats on, else this PC's."""
        view = self._global()
        if view is not None:
            return view.career(name)
        return self.store.peek(name) if self.store is not None else None

    def observe(self, slots, rebased) -> None:
        """Every player in the server, once a second (keep_stats.StatsKeeper.watch)."""
        if not self.tracking:
            return
        self._observed_at = time.monotonic()
        slots = list(slots)
        rebased = frozenset(rebased)
        for slot in slots:
            if slot.key in rebased:              # old score written back: not kills made now
                try:
                    self._feed.restored(slot.name, slot.kills, slot.deaths)
                except Exception:
                    pass
        self.tracker.observe(slots, rebased)
        try:
            events = self._feed.poll()
        except Exception as exc:                 # the streak never stops the totals
            events = None
            self._log(f"kill feed for the best streak failed: {exc}")
        if events:
            self.tracker.feed(events)

    def switched_off(self, command: str) -> bool:
        """The owner has stats tracking on and this command's box unticked: the command is
        off, and nothing else (the old !kd line) answers in its place (04-players #10)."""
        return self.tracking and not self._settings.get(command.lstrip("!"), False)

    def tone_wanted(self) -> bool:
        """Rank-up lines should go out with the sound for the promoted player."""
        return self.tracking and bool(self._settings["announce"]) and bool(self._settings["tone"])

    def linked(self) -> bool:
        return self._observed_at is not None and time.monotonic() - self._observed_at < LINKED_SECONDS

    def reply(self, command: str, target: str, limit: int) -> Optional[list]:
        """The chat lines for !stats or !rank.  None = not answering: the command is
        switched off, or this WolfRAT has never read a server (not on the server's PC)."""
        if not self.tracking or not self._settings.get(command.lstrip("!"), False):
            return None
        view = self._global()
        if view is not None:
            found = view.find(target)
        else:
            if not self.tracker.seen and self.store.count() == 0:
                return None
            found = self.store.find(target)
        if found is None:
            line = f"No stats yet for {career.chat_safe(target)}"
            return [line if career.fits(line, limit) else "No stats yet for that player"]
        if command == "!rank":
            place, players = view.position(found.xp) if view is not None else self.store.position(found.xp)
            return [career.rank_line(found.name, place, players, found.xp, self.ranks(), limit, self._colour())]
        return career.stats_lines(found, limit, self._colour())

    def shutdown(self) -> None:
        if self.store is not None:
            self.store.close()
            self.store, self.tracker = None, None

    # ---- rank ups ---------------------------------------------------------------
    def _ranked_up(self, name: str, rank: Rank) -> None:
        if self._global() is not None:
            # a new hub table can move the global XP back a little (rounds still on their way):
            # a rank is announced once per run, never again on the way back up
            key = name.strip().lower()
            if rank.number <= self._announced.get(key, 0):
                return
            if self._round_counts() is False:
                # the hub will not count this round as it stands (fewer than 4 players, co-op): the line
                # waits until it does, so a rank is never announced that !rank then does not show
                held = self._deferred.get(key)
                if held is None or rank.number > held.number:
                    self._deferred[key] = rank
                    self._log(f"{name} reached rank {rank.number} {rank.name} here; announced once the hub "
                              f"counts the round")
                return
            self._deferred.pop(key, None)
            self._announced[key] = rank.number
        self._log(f"{name} reached rank {rank.number} {rank.name}")
        if self._settings["announce"] and self._settings["rank"] and rank.number >= int(self._settings["announce_from"]):
            line = career.rank_up_line(name, rank, self._chat_limit(), self._colour(), self.ranks())
            # The sound for the promoted player only, the same line for everyone else;
            # the normal chat line when the sound cannot go out.
            if self._settings["tone"] and self._tone(name, line):
                return
            self._announce(line)

    # ---- UI -------------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.track_box = self._tick_box(
            "Track player stats and XP", "track",
            "Adds up every player's kills, deaths, headshots, knife kills, medic revives and heals,\n"
            "zone takeovers, best kill streak, time played and XP, round after round.\n"
            "XP is the game's own exp points, the number on the end-of-round board.\n"
            "Needs the server running on this PC.\n"
            "Not the same as 'Enable stats tracking' on the Sprees tab: that one keeps the\n"
            "older kills / deaths numbers, used by !kd (and !stats) only when this box has\n"
            "nothing to read, for example on a WolfRAT that is not on the server's PC.")
        layout.addWidget(self.track_box)
        self.stats_box = self._tick_box(
            "!stats command", "stats",
            "Players type !stats (or !stats name) in chat to see their totals.\n!kd gives the same answer.")
        layout.addWidget(self.stats_box)
        self.rank_box = self._tick_box(
            "!rank command", "rank",
            "Players type !rank (or !rank name) to see their place on the server, their rank and their XP.")
        layout.addWidget(self.rank_box)
        row = QHBoxLayout()
        self.announce_box = self._tick_box(
            "Announce rank ups in chat, from rank", "announce",
            "A chat line when a player reaches a new rank. Lower ranks come quickly,\n"
            "so pick the first rank worth announcing.")
        row.addWidget(self.announce_box)
        self.from_spin = QSpinBox()
        self.from_spin.setRange(2, 999)
        self.from_spin.setValue(max(2, int(self._settings["announce_from"])))
        self.from_spin.valueChanged.connect(self._from_changed)
        row.addWidget(self.from_spin)
        self.ranks_btn = QPushButton("Edit ranks...")
        self.ranks_btn.clicked.connect(self._edit_ranks)
        row.addWidget(self.ranks_btn)
        row.addStretch(1)
        layout.addLayout(row)
        self.tone_box = self._tick_box(
            "Rank-up sound - only the player who ranks up hears it", "tone",
            "The game's own message sound plays for the promoted player; everyone else\n"
            "sees the same rank-up line without it. Needs the server on this PC;\n"
            "otherwise the rank up goes out as a normal chat line.")
        layout.addWidget(self.tone_box)
        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)
        self._follow_track()
        self.refresh_status()

    def _tick_box(self, text: str, key: str, tip: str) -> QCheckBox:
        box = QCheckBox(text)
        box.setChecked(bool(self._settings[key]))
        box.setToolTip(tip)
        box.toggled.connect(lambda checked, key=key: self._toggled(key, checked))
        return box

    def _toggled(self, key: str, checked: bool) -> None:
        self._settings[key] = bool(checked)
        self._save()
        self._follow_track()
        self.refresh_status()

    def _follow_track(self) -> None:
        on = bool(self._settings["track"])
        for widget in (self.stats_box, self.rank_box, self.announce_box, self.from_spin, self.tone_box):
            widget.setEnabled(on)

    def _from_changed(self, value: int) -> None:
        self._settings["announce_from"] = int(value)
        self._save()

    def _edit_ranks(self) -> None:
        dialog = RanksDialog(self._ranks, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._ranks = build_ranks(dialog.rows())
            self._save()
            self.refresh_status()

    def status_text(self) -> str:
        if self.tracker is None:
            return f"Off - could not open {DATABASE_FILE}."
        if not self._settings["track"]:
            return "Off - no stats or XP are being counted."
        players = self.store.count()
        table = f"{players} player{'' if players == 1 else 's'} in the table, {len(self._ranks)} ranks."
        if not self.linked():
            from wolfrat.keep_stats import waiting_text
            try:
                why = self.waiting_reason()
            except Exception:
                why = ""
            return f"{waiting_text(why)} {table}"
        count = self.tracker.tracking
        return f"On - counting {count} player{'' if count == 1 else 's'}. {table}"

    def refresh_status(self) -> None:
        text = self.status_text()
        view = self._global()
        if view is not None:
            text += ("\nShowing the global TAC numbers: %d players, the hub's %d ranks (this PC keeps counting "
                     "its own as well)." % (view.count(), len(view.ranks)))
        self.status_lbl.setText(text)

    def _flush(self) -> None:
        try:
            if self.store is not None:
                self.store.flush()
        except Exception as exc:                 # never let the timer die
            self._log(f"could not save stats: {exc}")
        self.refresh_status()
