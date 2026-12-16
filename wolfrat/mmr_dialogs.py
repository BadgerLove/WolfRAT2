"""Two small windows of the Match records box (Players tab):

* **Ratings table** - every player's rating and what it is made of: the duel part, the team play
  part, duels, revives and zone captures an hour.  Read-only; for watching how the numbers
  behave (Dale 2026-12-11: "we can watch and learn as it goes").
* **Maps left out** - the maps whose kills do not count for the rating.

Both only read what the collector's thread has already worked out (``ratings``, ``team_stats``,
``names``, ``map_kills``); neither touches the database.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                             QHBoxLayout, QTableWidget, QTableWidgetItem, QVBoxLayout)

from wolfrat import game_modes, mmr_alts, mmr_teamplay

HEADERS = ["#", "Player", "MMR", "Combat", "Team play", "Duels", "Revives / h", "Captures / h", "Names"]
MIN_SECONDS_FOR_RATE = 600.0       # under 10 minutes of team games a rate per hour says nothing


def rating_rows(collector) -> list:
    """The table as plain rows: rated players best first, then the NEW ones by duels."""
    ratings = getattr(collector, "ratings", None)
    if ratings is None:
        return []
    names = getattr(collector, "names", {}) or {}
    stats = getattr(collector, "team_stats", {}) or {}
    links = getattr(collector, "links", None)
    show = lambda name: mmr_alts.plain(names.get(name, name))
    rated = [name for _points, name, _duels in ratings.table()]
    new = sorted((name for name in ratings.players() if not ratings.rated(name)), key=lambda n: (-ratings.duels(n), n))
    rows = []
    for place, name in enumerate(rated + new, 1):
        is_rated = ratings.rated(name)
        seconds, revives, captures = stats.get(name, (0.0, 0, 0))
        per_hour = lambda count: "%.1f" % (count / seconds * 3600.0) if seconds >= MIN_SECONDS_FOR_RATE else "-"
        members = links.members(name) if links is not None else (name,)
        rows.append([str(place) if is_rated else "", show(name), ratings.text(name),
                     str(ratings.combat(name)) if is_rated else "", "%+d" % ratings.team(name) if is_rated else "",
                     str(ratings.duels(name)), per_hour(revives), per_hour(captures),
                     ", ".join(show(n) for n in members if n != name)])
    return rows


class RatingsTableDialog(QDialog):
    def __init__(self, collector, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ratings table")
        self.resize(860, 620)
        self._collector = collector
        layout = QVBoxLayout(self)
        self.note_lbl = QLabel()
        self.note_lbl.setWordWrap(True)
        layout.addWidget(self.note_lbl)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(refresh)
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        rows = rating_rows(self._collector)
        self.table.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c not in (1, 8):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        ratings = getattr(self._collector, "ratings", None)
        if ratings is None:
            self.note_lbl.setText("No match records are open on this PC yet.")
            return
        average = mmr_teamplay.averages(getattr(self._collector, "team_stats", {}) or {})
        team = ("Team play is counted: %.0f points for each revive or zone capture an hour above the server's "
                "average (%.1f revives, %.1f captures an hour), up to %.0f either way."
                % (mmr_teamplay.REVIVE_POINTS, average[0], average[1], mmr_teamplay.LIMIT)
                if getattr(self._collector, "team_play", False) else "Team play is not counted: the rating is duels alone.")
        self.note_lbl.setText("MMR = Combat (duels: who you beat) + Team play. 1000 is an average player. "
                              "NEW = under 100 duels. " + team)


class MapsOutDialog(QDialog):
    """Tick the maps to leave out of the rating.  ``map_kills``: map file name -> kills kept.

    Redneck Christmas is always out (Dale 2026-12-15, game_modes): it is listed ticked and greyed,
    and never saved in the owner's list.  A map that has not been played yet can be typed in."""

    ALWAYS_OUT = "   -   always left out"

    def __init__(self, map_kills, maps_out, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Maps left out of the rating")
        self.resize(520, 560)
        layout = QVBoxLayout(self)
        intro = QLabel("Kills on a ticked map do not count for the rating - for a map that is not normal play, "
                       "such as a knife map. Its rounds are still kept in the match records, so unticking it "
                       "later brings every kill back. Deathmatch, co-op and Redneck Christmas never count for "
                       "the rating, whatever is ticked here.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.list = QListWidget()
        chosen = {str(name).lower() for name in maps_out}
        self._total = sum(map_kills.values()) or 1
        seen = {str(name).lower(): (name, kills) for name, kills in map_kills.items()}
        for lower in chosen - set(seen):
            seen[lower] = (lower, 0)              # left out before, no kills in the records now
        for lower, (name, kills) in sorted(seen.items(), key=lambda kv: (-kv[1][1], kv[0])):
            self._add_row(lower, name, kills, lower in chosen)
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.add_edit = QLineEdit()
        self.add_edit.setPlaceholderText("A map not played yet, e.g. AS-KnifeOnly.npj")
        self.add_edit.returnPressed.connect(self.add_typed)
        row.addWidget(self.add_edit, 1)
        self.add_btn = QPushButton("Leave out")
        self.add_btn.clicked.connect(self.add_typed)
        row.addWidget(self.add_btn)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_row(self, lower: str, name: str, kills: int, ticked: bool) -> None:
        always = game_modes.is_redneck(lower)
        text = "%s   -   %d kills (%.0f %% of all)" % (name, kills, 100.0 * kills / self._total)
        item = QListWidgetItem(text + (self.ALWAYS_OUT if always else ""))
        item.setData(Qt.ItemDataRole.UserRole, lower)
        if always:
            item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Checked)
        else:
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
        self.list.addItem(item)

    def add_typed(self) -> None:
        """Leave out a map typed by its file name (with or without its ending), played or not."""
        text = self.add_edit.text().strip()
        if not text:
            return
        lower = text.lower()
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == lower:
                if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                    item.setCheckState(Qt.CheckState.Checked)
                self.add_edit.clear()
                return
        self._add_row(lower, text, 0, True)
        self.add_edit.clear()

    def chosen(self) -> list:
        """The owner's maps (Redneck Christmas is out by rule, so it is not in the list)."""
        return sorted(self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                      if self.list.item(i).checkState() == Qt.CheckState.Checked
                      and not game_modes.is_redneck(self.list.item(i).data(Qt.ItemDataRole.UserRole)))
