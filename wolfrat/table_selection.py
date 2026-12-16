"""Keep the owner's pick on a table that refreshes by itself (review 2026-12-15, pattern 12).

The Players list, the Bans tab's "On the server now" and the Sett table are
rebuilt from the server every few seconds.  Before this helper each one read
the owner's pick as a ROW NUMBER at the moment a button was pressed, so a
player leaving above the pick moved it onto somebody else, and Ban / Kick /
Punt / Kill acted on that somebody (12-bans 3.4 proved an innocent player
getting a permanent name + address ban this way).

``KeptSelection`` remembers the picked row by WHO it is (a key: for players the
server's slot number + name; see ``player_key``), re-selects that player after
every rebuild, and clears the pick when he has gone.  A button reads
``picked()``: the item for the remembered key in the newest list, or None
("that player has left").  Missions already did the same for its queue
(``MissionsTab``, 2124-2160): this is that idea, shared.

How to use it on a table (QTableView with a model, or QTableWidget):

    self._kept = KeptSelection(self.table, player_key)
    ...
    def refresh(self, players):
        self._kept.rebuild(players, lambda: <fill the table from players>)
    ...
    def on_button(self):
        player = self._kept.picked()
        if player is None: <say "pick a player"> ; return
        <act on player at once>

Player actions (Kick / Ban / Kill / Zero Score / Warn / Swap) never ask first
(Dale 2026-12-16).  ``confirm`` is kept for the few other questions (Clear
log, a wide IP range); ``still_there`` for anything that waits before acting.

``rebuild`` must be given the items in the order they are drawn, row for row.
For a table filled elsewhere, call ``remember()`` before the data changes and
``restore(items)`` after.  The Sett table (kept outside git) uses it the same
way, keyed by ``player_key`` (slot + name) instead of the slot alone.
"""

from __future__ import annotations

from typing import Callable, Hashable, Optional, Sequence

from PyQt6.QtCore import QItemSelectionModel, QModelIndex
from PyQt6.QtWidgets import QAbstractItemView, QMessageBox


def _field(item, name, default=None):
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def player_key(item) -> Optional[tuple]:
    """(slot, name) of a player row: a dict from the player list ('id' / 'name'),
    a PlayerEntry ('server_id' / 'name'), or anything with 'slot' / 'name'.

    Both parts count: a slot taken over by another player is not the pick,
    and neither is another player with the same name in another slot."""
    if item is None:
        return None
    slot = _field(item, "id")
    if slot is None:
        slot = _field(item, "server_id")
    if slot is None:
        slot = _field(item, "slot")
    name = _field(item, "name", "")
    try:
        slot = int(str(slot).strip())
    except (TypeError, ValueError):
        slot = str(slot or "").strip()
    return slot, str(name or "")


class KeptSelection:
    """Remembers the picked row of ``view`` by ``key_of(item)`` across rebuilds."""

    def __init__(self, view: QAbstractItemView, key_of: Callable[[object], Optional[Hashable]] = player_key):
        self.view = view
        self.key_of = key_of
        self._items: list = []           # what each row shows now, row for row
        self._key: Optional[Hashable] = None
        self._restoring = False
        model = view.selectionModel()
        if model is not None:
            model.selectionChanged.connect(self._owner_picked)
        self._watched_model = model

    # ---- the owner picks -----------------------------------------------------
    def _selected_row(self) -> int:
        model = self.view.selectionModel()
        if model is None:
            return -1
        rows = model.selectedRows()
        if rows:
            return rows[0].row()
        index = model.currentIndex()
        return index.row() if index.isValid() and model.isSelected(index) else -1

    def _owner_picked(self, *_args) -> None:
        if self._restoring:
            return
        row = self._selected_row()
        self._key = self.key_of(self._items[row]) if 0 <= row < len(self._items) else None

    def _rewatch(self) -> None:
        """A view given a new model gets a new selection model: follow it."""
        model = self.view.selectionModel()
        if model is not self._watched_model and model is not None:
            model.selectionChanged.connect(self._owner_picked)
            self._watched_model = model

    # ---- around a rebuild ------------------------------------------------------
    def remember(self) -> None:
        """Note the pick from what the table shows now (before its data changes)."""
        self._rewatch()
        row = self._selected_row()
        if 0 <= row < len(self._items):
            self._key = self.key_of(self._items[row])

    def restore(self, items: Sequence) -> None:
        """The table now shows ``items``: pick the remembered player again, or
        nobody when he has gone."""
        self._rewatch()
        self._items = list(items or [])
        row = self.row_of(self._key)
        model = self.view.selectionModel()
        self._restoring = True
        try:
            if row is None:
                self._key = None
                if model is not None:
                    model.clearSelection()
                    model.setCurrentIndex(QModelIndex(), QItemSelectionModel.SelectionFlag.NoUpdate)
            elif model is not None:
                index = self.view.model().index(row, 0)
                model.setCurrentIndex(
                    index,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
        finally:
            self._restoring = False

    def rebuild(self, items: Sequence, fill: Callable[[], None]) -> None:
        """``remember()``, ``fill()`` the table, ``restore(items)``."""
        self.remember()
        self._restoring = True
        try:
            fill()
        finally:
            self._restoring = False
        self.restore(items)

    # ---- for the buttons -------------------------------------------------------
    def row_of(self, key) -> Optional[int]:
        if key is None:
            return None
        for row, item in enumerate(self._items):
            if self.key_of(item) == key:
                return row
        return None

    def picked(self):
        """The picked item in the newest list, or None (nothing picked, or gone)."""
        self._owner_picked()
        row = self.row_of(self._key)
        return None if row is None else self._items[row]

    def still_there(self, item) -> bool:
        """True while ``item``'s player is still in the newest list (check it
        again after a question: the list refreshes while the box is open)."""
        return self.row_of(self.key_of(item)) is not None

    @property
    def key(self):
        return self._key


def confirm(parent, title: str, question: str) -> bool:
    """One yes / no question (not for player actions: they act at once, Dale
    2026-12-16).  No is the default (Enter or Esc does nothing).  Tests
    replace this function."""
    answer = QMessageBox.question(
        parent, title, question,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


__all__ = ["KeptSelection", "player_key", "confirm"]
