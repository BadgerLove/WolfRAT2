"""The "Match records" box in the Players tab: the records tick box (on by default), the team
play tick box, three windows (Ratings table, Maps left out, Linked names) and a line that
always says what the collector is doing, or why it is not doing it (Dale 2026-12-11).

Owns the settings file and the ``MatchCollector`` (mmr_collector.py), which runs on its own
thread.  Nothing here talks to the server.
"""

from __future__ import annotations

import json
import os
from typing import Callable

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from wolfrat import safe_store
from wolfrat.mmr_collector import DATABASE_FILE, MatchCollector

SETTINGS_FILE = "wolfrat_matches.json"
TICK_MS = 2000


class MatchRecordsPanel(QGroupBox):
    def __init__(self, folder: str, log: Callable[[str], None] = lambda _text: None,
                 quiet: Callable[[], bool] = lambda: False, collector=None, parent=None) -> None:
        super().__init__("Match records", parent)
        self._path = os.path.join(folder, SETTINGS_FILE)
        self.collector = collector if collector is not None else MatchCollector(folder, log=log, quiet=quiet)
        settings = self._load()
        self.collector.enabled = settings.get("enabled", True) is not False
        self.team_play = settings.get("team_play", True) is not False
        self.maps_out = sorted({str(name).lower() for name in settings.get("maps_out") or () if str(name).strip()})
        self._configure()
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_status)
        self._timer.start(TICK_MS)

    # ---- settings file ----------------------------------------------------------
    _LABEL = "Match records settings (wolfrat_matches.json)"

    def _load(self) -> dict:
        # safe_store (review-1215 17-core pattern 1): BOM-tolerant; a damaged
        # file is kept as .damaged-<date> and the owner told, never read as
        # "no settings" and saved over.
        data = safe_store.load_data(self._path, label=self._LABEL)
        if "maps_out" in data:          # one wrong value: its own default, not a crash
            data["maps_out"] = safe_store.str_list(safe_store.pick(data, "maps_out", [], list,
                                                                    label=self._LABEL))
        return data

    def _save(self) -> None:
        safe_store.save(self._path, {"enabled": self.collector.enabled, "team_play": self.team_play,
                           "maps_out": self.maps_out}, label=self._LABEL)

    def _configure(self) -> None:
        """Tell the collector what goes into the rating."""
        configure = getattr(self.collector, "configure", None)
        if configure is not None:
            configure(team_play=self.team_play, maps_out=self.maps_out)

    # ---- UI -------------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.keep_box = QCheckBox("Keep match records (for the player rating)")
        self.keep_box.setChecked(self.collector.enabled)
        self.keep_box.setToolTip(
            "WolfRAT writes down every round on this server: who won, each player's stats\n"
            "for each side they were on, and every kill. The player rating (MMR) will be\n"
            "worked out from these records, so the sooner they start the better.\n"
            "It only reads the server, and it needs WolfRAT on the server's PC.\n"
            f"The records are kept on this PC, in {DATABASE_FILE} (IP addresses are not stored in it); with a Global TAC box ticked, rounds are also sent to the FMJ hub.\n"
            "Once a day, between rounds, old rounds are tidied away so the file stays small: with a\n"
            "Global TAC box ticked, rounds the hub has confirmed, from before today (90 days while\n"
            "'Use global TAC MMR' is unticked), and rounds that will never be sent, after 90 days;\n"
            "with both boxes off, rounds older than 90 days. A round still waiting to be sent is\n"
            "never removed. Stats, XP and ranks are not affected.")
        self.keep_box.toggled.connect(self._toggled)
        layout.addWidget(self.keep_box)
        self.team_box = QCheckBox("Count revives and zone captures in the rating (team play)")
        self.team_box.setChecked(self.team_play)
        self.team_box.setToolTip(
            "A player who revives more, or captures more zones, per hour than the server's\n"
            "average gets up to 60 points on top of the duel rating; one who does less loses\n"
            "up to 60. 4 points for each revive or capture an hour above the average.\n"
            "Team game types only. Unticked, the rating is duels alone.")
        self.team_box.toggled.connect(self._team_toggled)
        layout.addWidget(self.team_box)
        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)
        row = QHBoxLayout()
        self.table_btn = QPushButton("Ratings table...")
        self.table_btn.setToolTip("Every player's rating and what it is made of.")
        self.table_btn.clicked.connect(self._open_table)
        row.addWidget(self.table_btn)
        self.maps_btn = QPushButton("Maps left out...")
        self.maps_btn.setToolTip(
            "Maps whose kills do not count for the rating (a knife map, say).\n"
            "Their rounds are still kept in the match records.")
        self.maps_btn.clicked.connect(self._open_maps)
        row.addWidget(self.maps_btn)
        self.links_btn = QPushButton("Linked names...")
        self.links_btn.setToolTip(
            "Names that have joined from the same network are rated as one player, so a new\n"
            "account does not start again as NEW. Here you can see them, separate two people\n"
            "who share a network, and link an alt yourself.")
        self.links_btn.clicked.connect(self._open_links)
        row.addWidget(self.links_btn)
        row.addStretch(1)
        layout.addLayout(row)
        self.refresh_status()

    def _team_toggled(self, checked: bool) -> None:
        self.team_play = checked
        self._save()
        self._configure()

    def _open_table(self) -> None:
        from wolfrat.mmr_dialogs import RatingsTableDialog
        RatingsTableDialog(self.collector, self).exec()

    def _open_maps(self) -> None:
        from wolfrat.mmr_dialogs import MapsOutDialog
        dialog = MapsOutDialog(getattr(self.collector, "map_kills", {}) or {}, self.maps_out, self)
        if dialog.exec():
            self.set_maps_out(dialog.chosen())

    def set_maps_out(self, maps) -> None:
        self.maps_out = sorted({str(name).lower() for name in maps if str(name).strip()})
        self._save()
        self._configure()
        self.refresh_status()

    def _open_links(self) -> None:
        from wolfrat.mmr_alts_dialog import LinkedNamesDialog
        LinkedNamesDialog(self.collector, self).exec()

    def _toggled(self, checked: bool) -> None:
        self.collector.enabled = checked
        self._save()
        self.refresh_status()

    def refresh_status(self) -> None:
        if not self.collector.enabled:
            text = "Off: no match records are being kept."
        else:
            text = self.collector.status
        notice = getattr(self.collector, "notice", "")
        if notice:
            text += "\n" + notice
        ratings = getattr(self.collector, "ratings", None)
        if ratings is not None and self._ratings() is None:
            text += "\nRatings (MMR): none yet - not one duel has been recorded on this PC."
        elif ratings is not None:
            known = ratings.known()
            text += "\nRatings (MMR): %d player%s rated." % (known, "" if known == 1 else "s")
            linked = ratings.linked()
            if linked:
                text += " %d with linked names." % linked
            if not getattr(ratings, "settled", True):
                text += " Still settling: there are so many records that the numbers take a few rounds to stand still."
        if getattr(self.collector, "links_managed_centrally", False):
            text += ("\nUsing the global TAC MMR: the numbers, the maps left out, team play and linked names are "
                     "the hub's. The settings here count again when the box is off.")
        elif self.maps_out:
            text += "\nLeft out of the rating: %s." % ", ".join(self.maps_out)
        self.status_lbl.setText(text)

    def rating_text(self, name: str):
        """The number, "NEW", or None when there are no ratings (the web admin shows it)."""
        return self.collector.rating_text(name)

    def mmr_reply(self, name: str):
        """The !mmr answer for ``name`` (a list of coloured lines), or None when there are no
        ratings on this PC."""
        ratings = self._ratings()
        if ratings is None:
            return None
        from wolfrat import mmr_reply
        return mmr_reply.reply(ratings, name)

    def _ratings(self):
        """The collector's ratings, or None when there are none to speak of: no records open,
        or not one duel in them (a WolfRAT that cannot read the server).  Every place that asks
        "are there ratings?" asks this (04-players fault 19): ``!mmr``, ``!mycmd``, the phone."""
        usable = getattr(self.collector, "usable_ratings", None)
        if usable is not None:
            return usable()
        ratings = getattr(self.collector, "ratings", None)
        has_any = getattr(ratings, "any", None)
        return ratings if ratings is not None and (has_any is None or has_any()) else None

    def has_ratings(self) -> bool:
        return self._ratings() is not None

    def rating_parts(self, name: str):
        """"combat 1103, team play +52" or None (the web admin's player sheet shows it)."""
        ratings = self._ratings()
        return ratings.parts_text(name) if ratings is not None else None

    def balance_rating(self, name: str):
        """The rating the team balance uses, None with no ratings (auto_balance.py)."""
        return self.collector.balance_rating(name)

    def arrived(self, name: str):
        """When the player was first seen on the server, or None."""
        return self.collector.arrived(name)

    def joining(self, name: str):
        """(seconds since they took their slot, playing yet, slot key, slot state) for a player
        who joined in the last minute, else None."""
        return self.collector.joining(name)

    def round_state(self):
        """((kills, kills), (zones, zones)) by side for the round being kept, or None."""
        return self.collector.round_state()

    def round_now(self):
        """(round id, seconds since it started) or None."""
        return self.collector.round_now()

    # ---- life -------------------------------------------------------------------------
    def start(self) -> None:
        self.collector.start()

    def shutdown(self) -> None:
        self._timer.stop()
        self.collector.stop()
