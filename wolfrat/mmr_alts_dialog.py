"""The "Linked names" window (Players tab, Match records box): which names WolfRAT rates as one
player, and the owner's say over it (Dale 2026-12-11).

Names from the same network are linked by themselves.  Here the owner can say "these are
different people" (two players in one house), link an alt the network does not show, or take
either back.  It only ever changes the ``AltBook``; the collector's thread works the groups and
the ratings out again within a second or two, and this window shows them when they are ready.
"""

from __future__ import annotations

import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                             QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from wolfrat import mmr_alts

POLL_MS = 500
ROLE = Qt.ItemDataRole.UserRole


class LinkedNamesDialog(QDialog):
    def __init__(self, collector, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Linked names - one player, one rating")
        self.resize(660, 720)
        self._collector = collector
        self._shown = None                   # the Links object on screen
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(POLL_MS)
        self.refresh(force=True)

    # ---- UI ---------------------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Names that have joined from the same network are treated as one player: their duels "
            "make one rating, and a new name has that rating from its first second. "
            "If two of them are really different people, pick the name and press Separate.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Player / name", "Why", "Duels", "MMR"])
        self.tree.setRootIsDecorated(True)
        self.tree.itemSelectionChanged.connect(self._sync)
        layout.addWidget(self.tree, 3)
        row = QHBoxLayout()
        self.separate_btn = QPushButton("Separate - this name is a different person")
        self.separate_btn.clicked.connect(self._separate)
        row.addWidget(self.separate_btn)
        row.addStretch(1)
        layout.addLayout(row)

        layout.addWidget(QLabel("Kept apart:"))
        self.apart_list = QListWidget()
        self.apart_list.itemSelectionChanged.connect(self._sync)
        layout.addWidget(self.apart_list, 1)
        row = QHBoxLayout()
        self.join_btn = QPushButton("Link these two after all")
        self.join_btn.clicked.connect(self._join_selected)
        row.addWidget(self.join_btn)
        row.addStretch(1)
        layout.addLayout(row)

        layout.addWidget(QLabel("Not sure - a name that could belong to either of two people, so it is linked "
                                "to neither (pick it to link it below):"))
        self.unsure_list = QListWidget()
        self.unsure_list.itemSelectionChanged.connect(self._unsure_picked)
        layout.addWidget(self.unsure_list, 1)

        layout.addWidget(QLabel("Link two names yourself (an alt the network does not show):"))
        row = QHBoxLayout()
        self.first_combo, self.second_combo = QComboBox(), QComboBox()
        for combo in (self.first_combo, self.second_combo):
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            combo.currentTextChanged.connect(self._sync)
            row.addWidget(combo, 1)
        self.link_btn = QPushButton("Link")
        self.link_btn.clicked.connect(self._link_typed)
        row.addWidget(self.link_btn)
        layout.addLayout(row)

        layout.addWidget(QLabel("History - every link made and undone, newest first:"))
        self.history_list = QListWidget()
        layout.addWidget(self.history_list, 1)

        self.note_lbl = QLabel()
        self.note_lbl.setWordWrap(True)
        layout.addWidget(self.note_lbl)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)

    # ---- showing ------------------------------------------------------------------------------
    def _show_name(self, name: str) -> str:
        return mmr_alts.plain(self._collector.names.get(name, name))

    def refresh(self, force: bool = False) -> None:
        links = self._collector.links
        if links is self._shown and not force:
            return
        self._shown = links
        ratings = self._collector.ratings
        # What the owner had picked, picked again after the redraw (04-players fault 57).
        picked = self._picked_name()
        picked_name = picked[0] if picked else None
        apart_item = self.apart_list.currentItem()
        picked_apart = apart_item.data(ROLE) if apart_item is not None else None
        self.tree.clear()
        self.apart_list.clear()
        self.unsure_list.clear()
        self.history_list.clear()
        central = self._central()
        history = getattr(self._collector, "link_history", None)
        for when, what, a, b in (history() if history is not None else self._collector.alts.history()):
            stamp = time.strftime("%d %b %Y %H:%M", time.localtime(when))
            self.history_list.addItem(f"{stamp}   {self._show_name(a)}  and  {self._show_name(b)}:  {what}")
        if links is None or ratings is None:
            self.note_lbl.setText("No match records are open on this PC yet, so there is nothing to link.")
            self._sync()
            return
        for main, names in links.groups:
            top = QTreeWidgetItem([f"{self._show_name(main)}  ({len(names)} names)", "",
                                   str(ratings.duels(main)), ratings.text(main)])
            top.setData(0, ROLE, None)
            for name, why in names:
                child = QTreeWidgetItem([self._show_name(name), why, "", ""])
                child.setData(0, ROLE, (name, tuple(n for n, _w in names)))
                top.addChild(child)
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
        for column in range(4):
            self.tree.resizeColumnToContents(column)
        for a, b in links.apart:
            self._apart_row(a, b, "separated by you")
        for a, b in links.together_seen:
            self._apart_row(a, b, "same network, but they have played at the same time")
        for name, heads in getattr(links, "unsure", ()) or ():
            item = QListWidgetItem("%s   -   could be %s" % (
                self._show_name(name), " or ".join(self._show_name(head) for head in heads) or "?"))
            item.setData(ROLE, name)
            self.unsure_list.addItem(item)
        self._pick_again(picked_name, picked_apart)
        names = sorted(self._collector.names, key=lambda n: self._show_name(n).lower())
        for combo in (self.first_combo, self.second_combo):
            typed = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("", None)
            for name in names:
                combo.addItem(self._show_name(name), name)
            combo.setEditText(typed)
            combo.blockSignals(False)
        text = "%d player%s with more than one name." % (len(links.groups), "" if len(links.groups) == 1 else "s")
        if central:
            text += (" These are the global TAC hub's links, the same on every server using it: links are "
                     "managed centrally by the hub owner, so nothing can be changed here.")
        self.note_lbl.setText(text)
        self._sync()

    def _pick_again(self, name, apart) -> None:
        if name is not None:
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                for j in range(top.childCount()):
                    child = top.child(j)
                    data = child.data(0, ROLE)
                    if data and data[0] == name:
                        self.tree.setCurrentItem(child)
                        return self._pick_apart(apart)
        self._pick_apart(apart)

    def _pick_apart(self, apart) -> None:
        if apart is None:
            return
        for i in range(self.apart_list.count()):
            item = self.apart_list.item(i)
            if tuple(item.data(ROLE)) == tuple(apart):
                self.apart_list.setCurrentItem(item)
                return

    def _unsure_picked(self) -> None:
        """A 'not sure' name picked: put it in the first box of 'Link two names yourself'."""
        item = self.unsure_list.currentItem()
        if item is None or self._central():
            return
        self.first_combo.setEditText(self._show_name(item.data(ROLE)))
        self._sync()

    def _central(self) -> bool:
        """True while 'Use global TAC MMR' is on: the hub's links, shown read-only."""
        return bool(getattr(self._collector, "links_managed_centrally", False))

    def _apart_row(self, a: str, b: str, why: str) -> None:
        item = QListWidgetItem(f"{self._show_name(a)}   and   {self._show_name(b)}   -   {why}")
        item.setData(ROLE, (a, b))
        self.apart_list.addItem(item)

    def _picked_name(self):
        item = self.tree.currentItem()
        return item.data(0, ROLE) if item is not None else None

    def _typed(self, combo: QComboBox):
        """The name chosen or typed in a box, as the records know it, or None."""
        text = combo.currentText().strip()
        if not text:
            return None
        index = combo.findText(text, Qt.MatchFlag.MatchFixedString)
        if index >= 0 and combo.itemData(index):
            return combo.itemData(index)
        return text.lower() if text.lower() in self._collector.names else None

    def _sync(self) -> None:
        central = self._central()
        self.separate_btn.setEnabled(self._picked_name() is not None and not central)
        self.join_btn.setEnabled(self.apart_list.currentItem() is not None and not central)
        first, second = self._typed(self.first_combo), self._typed(self.second_combo)
        self.link_btn.setEnabled(bool(first and second and first != second) and not central)

    # ---- the owner's word ----------------------------------------------------------------------
    def _separate(self) -> None:
        picked = self._picked_name()
        if picked is None or self._central():
            return
        name, group = picked
        for other in group:
            if other != name:
                self._collector.alts.separate(name, other)
        self.note_lbl.setText(f"{self._show_name(name)} is rated on its own from now on. Working it out...")

    def _join_selected(self) -> None:
        item = self.apart_list.currentItem()
        if item is None or self._central():
            return
        a, b = item.data(ROLE)
        # One player again means one with ALL the names on either side: take away every
        # separation between the two sides, not only the pair that was picked.
        links = self._shown
        if links is not None:
            side_a, side_b = set(links.members(a)), set(links.members(b))
            for x, y in links.apart:
                if (x in side_a and y in side_b) or (x in side_b and y in side_a):
                    self._collector.alts.forget(x, y)
        self._collector.alts.link(a, b)
        self.note_lbl.setText(f"{self._show_name(a)} and {self._show_name(b)} are one player now. Working it out...")

    def _link_typed(self) -> None:
        first, second = self._typed(self.first_combo), self._typed(self.second_combo)
        if not first or not second or first == second or self._central():
            return
        self._collector.alts.link(first, second)
        self.first_combo.setEditText("")
        self.second_combo.setEditText("")
        self.note_lbl.setText(
            f"{self._show_name(first)} and {self._show_name(second)} are one player now. Working it out...")
