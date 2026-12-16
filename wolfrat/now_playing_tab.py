"""The Now Playing tab: the running match at a glance.

Map, game type, time left and the next map; each team's score against what
wins the round; the zones (who holds each, how firmly, who is inside), the
hill or the flags; a top-down drawing of them with the players as dots; what
just happened; and every player.

The tab only looks.  It reads the game server on this PC once a second while
it is the tab showing, and not at all while another tab is open.  With the
server on another PC it shows what the admin port gives: map, next map and
the player list.
"""

from __future__ import annotations

import logging
import math
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel,
                             QListWidget, QListWidgetItem, QSizePolicy, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from wolfrat import map_names
from wolfrat import now_playing as np_
from wolfrat import vote_rules
from wolfrat.map_timeline import MapClock
from wolfrat.now_playing import (MODE_COOP, MODE_DM, MODE_FLAG_ME, MODE_FLAGS, MODE_HILL_SOLO,
                                 MODE_HILL_TEAM, MODE_PLAIN, MODE_TARGETS, MODE_TDM, MODE_ZONES,
                                 TEAM_NAMES, TEAMS, Snapshot)

logger = logging.getLogger(__name__)

READ_MS = 1000
GRAPH_EVERY_S = 2.0
GRAPH_POINTS = 1800
FEED_ROWS = 200

GOLD, DIM, FAINT = "#e8c840", "#8a7a20", "#3a3410"
PANEL, EDGE = "#0a0a00", "#2a2a00"
TEAM_COLOUR = {1: "#4aa3ff", 2: "#ff5a4a", 0: "#8a8a8a"}
TONE_COLOUR = {"jo": TEAM_COLOUR[1], "reb": TEAM_COLOUR[2], "hot": "#ff9040",
               "up": "#40e040", "calm": GOLD, "": DIM}
NEEDS_SERVER = ("More detail (zones, the hill, flags, health, weapons) needs WolfRAT "
                "on the same PC as the game server.")


def _colour(team) -> QColor:
    return QColor(TEAM_COLOUR.get(team, TEAM_COLOUR[0]))


def _font(points: float, bold: bool = False) -> QFont:
    font = QFont("Segoe UI")
    font.setPointSizeF(points)
    font.setBold(bold)
    return font


# ---- the rows of the objective panel (no Qt in here) ---------------------------
@dataclass(frozen=True)
class Row:
    badge: str = ""               # a letter or a place number
    team: int = 0                 # the badge's colour
    title: str = ""
    bar: Optional[float] = None   # 0.0 .. 1.0, None = no bar
    note: str = ""                # small words on the right
    tone: str = ""                # the note's colour (TONE_COLOUR)
    plain: bool = False           # a line of words, no badge
    counts: Optional[tuple] = None    # (Joint Ops, Rebels) inside, drawn in the team colours
    colour: str = ""              # the badge's own colour, instead of the team's


def _names(players, limit: int = 3) -> str:
    names = [p.name for p in players]
    more = len(names) - limit
    return ", ".join(names[:limit]) + (f" +{more}" if more > 0 else "")


def objective_rows(snapshot: Snapshot, before: Optional[Snapshot] = None) -> list:
    """What the objective panel lists for this picture of the match."""
    mode = snapshot.mode
    rows = []
    if mode == MODE_ZONES:
        front = np_.front_line(snapshot)
        was = {zone.number: zone for zone in before.zones} if before is not None else {}
        for zone in snapshot.zones:
            words, tone = np_.zone_state(zone, front, was.get(zone.number))
            if zone.team in TEAMS:
                counts = (zone.friends, zone.enemies) if zone.team == 1 else (zone.enemies, zone.friends)
            else:
                here = np_.players_in(snapshot, zone.pos, zone.radius)
                counts = tuple(sum(1 for p in here if p.team == team) for team in TEAMS)
            rows.append(Row(zone.letter, zone.team, "inside" if any(counts) else "Nobody inside",
                            zone.secure if zone.team in TEAMS else 0.0, words, tone,
                            counts=counts if any(counts) else None))
        if not rows:
            rows.append(Row(title="This map has no zones.", plain=True))
    elif mode == MODE_HILL_TEAM:
        on_hill = {team: [] for team in TEAMS}
        for hill in snapshot.hills:
            for player in np_.players_in(snapshot, hill.pos, hill.radius, tall=False):
                if player.team in on_hill and player not in on_hill[player.team]:
                    on_hill[player.team].append(player)
        holding = [team for team in TEAMS if snapshot.teams.get(team, np_.TeamScore()).holders > 0]
        if len(holding) == 2:
            rows.append(Row(title="The hill is contested: both clocks are running", plain=True, tone="hot"))
        elif holding:
            rows.append(Row(title=f"{TEAM_NAMES[holding[0]]} hold the hill", plain=True,
                            tone="jo" if holding[0] == 1 else "reb"))
        else:
            rows.append(Row(title="Nobody is on the hill", plain=True))
        for team in TEAMS:
            score = snapshot.teams.get(team, np_.TeamScore())
            limit = snapshot.hill_limit_s
            rows.append(Row(str(score.holders), team,
                            _names(on_hill[team]) or "nobody on the hill",
                            min(1.0, score.hold_s / limit) if limit else None,
                            f"held {np_.clock_text(score.hold_s)}", "jo" if team == 1 else "reb"))
        for hill in snapshot.hills[:1]:
            rows.append(Row(title=f"The hill is {hill.radius * 2:.0f} m across.", plain=True))
    elif mode in (MODE_HILL_SOLO, MODE_DM, MODE_FLAG_ME):
        for place, (name, big, small) in enumerate(np_.leaders(snapshot), 1):
            rows.append(Row(str(place), 0, name, None, f"{big}  {small}", "calm" if place == 1 else ""))
        if not rows:
            rows.append(Row(title="No players on the server.", plain=True))
    if mode in (MODE_FLAGS, MODE_FLAG_ME):
        flag_rows = []
        for flag in snapshot.flags:
            words, tone = np_.flag_state(flag)
            away = np_.nearest_bay(flag, snapshot)
            if away is not None:
                words += f", {away:.0f} m from scoring"
            flag_rows.append(Row("B" if flag.team == 0 else "F", flag.carrier_team if flag.carrier else flag.team,
                                 np_.flag_name(flag), None, words, tone))
        rows = flag_rows + rows
        if mode == MODE_FLAGS and not snapshot.flags:
            rows.append(Row(title="No flag found on this map yet.", plain=True))
    if mode in (MODE_TDM, MODE_FLAGS, MODE_TARGETS, MODE_PLAIN):
        for team in TEAMS:
            best = sorted((p for p in snapshot.players if p.team == team),
                          key=lambda p: (-p.kills, p.deaths, p.name.casefold()))[:2 if mode == MODE_FLAGS else 3]
            for player in best:
                rows.append(Row(str(player.kills), team, player.name, None,
                                f"{np_.plural(player.kills, 'kill')}, {np_.plural(player.deaths, 'death')}", ""))
    if mode == MODE_COOP:
        for objective in snapshot.objectives:
            words, tone = np_.objective_state(objective)
            colour = TONE_COLOUR["up"] if objective.done else (GOLD if objective.shown else TEAM_COLOUR[0])
            rows.append(Row(str(objective.number), 0, objective.text, None, words, tone, colour=colour))
        if not snapshot.objectives and snapshot.coop:
            done, total = snapshot.coop
            rows.append(Row(str(done), 1, f"Objectives done: {done} of {total}", done / total if total else None))
        for text in snapshot.failed:
            rows.append(Row(title=f"Failed: {text}", plain=True, tone="hot"))
        if snapshot.ai:
            alive, start = snapshot.ai
            rows.append(Row(str(alive), 2, f"Enemies left: {alive} of {start}",
                            alive / start if start else None))
        if not rows:
            rows.append(Row(title="Nothing read for this co-op map yet.", plain=True))
    if not snapshot.from_memory:
        rows.append(Row(title=NEEDS_SERVER, plain=True))
    return rows


# ---- painted parts ---------------------------------------------------------------
class ScoreStrip(QWidget):
    """Joint Ops v Rebels: the number that decides the round, its bar, a small line."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._sides: dict = {}
        self._headline = ""
        self._solo = ""

    def show_sides(self, sides: dict, headline: str, solo: str = "") -> None:
        self._sides, self._headline, self._solo = sides, headline, solo
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QColor(PANEL))
        painter.setPen(QPen(QColor(EDGE)))
        painter.drawRect(0, 0, w - 1, h - 1)
        if self._solo:
            painter.setPen(QColor(GOLD))
            painter.setFont(_font(13, True))
            painter.drawText(QRectF(10, 0, w - 20, h), Qt.AlignmentFlag.AlignCenter, self._solo)
            return
        half = w / 2
        for team, left in ((1, True), (2, False)):
            side = self._sides.get(team)
            if side is None:
                continue
            x = 12 if left else half + 12
            box = QRectF(x, 6, half - 24, h - 12)
            align = Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignRight
            painter.setPen(_colour(team))
            painter.setFont(_font(9.5, True))
            painter.drawText(box, align | Qt.AlignmentFlag.AlignTop, TEAM_NAMES[team].upper())
            painter.setFont(_font(24, True))
            metrics = painter.fontMetrics()
            big_w = metrics.horizontalAdvance(side.big)
            big_box = QRectF(box.left(), box.top() + 14, box.width(), 40)
            painter.drawText(big_box, align | Qt.AlignmentFlag.AlignVCenter, side.big)
            painter.setPen(QColor(DIM))
            painter.setFont(_font(9))
            unit_x = box.left() + big_w + 8 if left else box.left()
            unit_box = QRectF(unit_x, box.top() + 30, box.width() - big_w - 8, 20)
            painter.drawText(unit_box, align | Qt.AlignmentFlag.AlignVCenter, side.unit)
            painter.drawText(QRectF(box.left(), box.top() + 54, box.width(), 16),
                             align | Qt.AlignmentFlag.AlignVCenter, side.small)
            if side.share is not None:
                bar = QRectF(box.left(), h - 16, box.width(), 6)
                painter.fillRect(bar, QColor(FAINT))
                filled = bar.width() * max(0.0, min(1.0, side.share))
                start = bar.left() if left else bar.right() - filled
                painter.fillRect(QRectF(start, bar.top(), filled, bar.height()), _colour(team))
        painter.setPen(QColor(DIM))
        painter.setFont(_font(8.5, True))
        painter.drawText(QRectF(half - 60, 6, 120, 16), Qt.AlignmentFlag.AlignCenter, "V")
        painter.setPen(QColor(GOLD))
        painter.setFont(_font(9))
        painter.drawText(QRectF(half - 150, 22, 300, 18), Qt.AlignmentFlag.AlignCenter, self._headline)


class RoundGraph(QWidget):
    """The round so far: each team's number over time, two lines."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(44)
        self._points: list = []

    def show_points(self, points) -> None:
        self._points = list(points)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QColor(PANEL))
        painter.setPen(QPen(QColor(EDGE)))
        painter.drawRect(0, 0, w - 1, h - 1)
        painter.setPen(QColor(DIM))
        painter.setFont(_font(7.5))
        painter.drawText(QRectF(6, 2, 160, 12), Qt.AlignmentFlag.AlignLeft, "THE ROUND SO FAR")
        if len(self._points) < 2:
            return
        t0, t1 = self._points[0][0], self._points[-1][0]
        top = max(max(a, b) for _t, a, b in self._points)
        low = min(min(a, b) for _t, a, b in self._points)
        tall = max(1e-6, top - low)
        span = max(1e-6, t1 - t0)
        for index, team in ((1, 1), (2, 2)):
            line = QPolygonF([QPointF(6 + (w - 12) * (p[0] - t0) / span,
                                      h - 6 - (h - 24) * (p[index] - low) / tall) for p in self._points])
            painter.setPen(QPen(_colour(team), 1.6))
            painter.drawPolyline(line)


class ObjectivePanel(QWidget):
    """The rows under the score: zones, the hill, flags or the leaders."""
    ROW_H = 24

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(self.ROW_H * 5)
        self._rows: list = []

    def show_rows(self, rows) -> None:
        self._rows = list(rows)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QColor(PANEL))
        painter.setPen(QPen(QColor(EDGE)))
        painter.drawRect(0, 0, w - 1, h - 1)
        if not self._rows:
            return
        row_h = max(18.0, min(float(self.ROW_H + 6), (h - 8) / len(self._rows)))
        y = 4.0
        for row in self._rows:
            if y + row_h > h + 1:
                break
            mid = y + row_h / 2
            if row.plain:
                painter.setPen(QColor(TONE_COLOUR.get(row.tone, DIM)) if row.tone else QColor(DIM))
                painter.setFont(_font(9, bool(row.tone)))
                painter.drawText(QRectF(10, y, w - 20, row_h),
                                 Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, row.title)
                y += row_h
                continue
            painter.setFont(_font(9, True))
            badge = QRectF(8, mid - 9, max(22.0, painter.fontMetrics().horizontalAdvance(row.badge) + 10.0), 18)
            colour = QColor(row.colour) if row.colour else _colour(row.team)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(colour))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(QColor("#000000"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, row.badge)
            x = badge.right() + 8.0
            if row.bar is not None:
                bar = QRectF(x, mid - 5, max(60.0, w * 0.22), 10)
                painter.fillRect(bar, QColor(FAINT))
                painter.fillRect(QRectF(bar.left(), bar.top(), bar.width() * max(0.0, min(1.0, row.bar)),
                                        bar.height()), colour)
                painter.setPen(QColor(GOLD))
                painter.setFont(_font(8))
                painter.drawText(QRectF(bar.right() + 4, y, 36, row_h),
                                 Qt.AlignmentFlag.AlignVCenter, f"{round(row.bar * 100)}%")
                x = bar.right() + 42
            painter.setFont(_font(9, True))
            for team, count in zip(TEAMS, row.counts or ()):
                text = str(count)
                painter.setPen(_colour(team) if count else QColor(FAINT))
                painter.drawText(QRectF(x, y, 30, row_h), Qt.AlignmentFlag.AlignVCenter, text)
                x += painter.fontMetrics().horizontalAdvance(text) + 4
                if team == 1:
                    painter.setPen(QColor(DIM))
                    painter.drawText(QRectF(x, y, 14, row_h), Qt.AlignmentFlag.AlignVCenter, "v")
                    x += painter.fontMetrics().horizontalAdvance("v") + 4
            painter.setPen(QColor(GOLD))
            painter.setFont(_font(9))
            room = max(10.0, w - x - 16)
            title_w = min(float(painter.fontMetrics().horizontalAdvance(row.title)) + 2,
                          room if not row.note else room * 0.62)
            title_box = QRectF(x, y, title_w, row_h)
            painter.drawText(title_box, Qt.AlignmentFlag.AlignVCenter,
                             painter.fontMetrics().elidedText(row.title, Qt.TextElideMode.ElideRight,
                                                              int(title_box.width())))
            painter.setPen(QColor(TONE_COLOUR.get(row.tone, DIM)))
            painter.setFont(_font(8.5, row.tone in ("hot", "up")))
            note_w = max(10.0, w - 8 - (x + title_w + 8))
            note_box = QRectF(w - note_w - 8, y, note_w, row_h)
            painter.drawText(note_box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                             painter.fontMetrics().elidedText(row.note, Qt.TextElideMode.ElideLeft,
                                                              int(note_box.width())))
            y += row_h


class Diagram(QWidget):
    """Top-down: the zones or the hill at their real place and size, flags,
    and every live player as a dot.  North is up; no ground is drawn."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(230, 200)
        self._snapshot: Optional[Snapshot] = None

    def show_snapshot(self, snapshot: Optional[Snapshot]) -> None:
        self._snapshot = snapshot
        self.update()

    @staticmethod
    def bounds(snapshot: Snapshot) -> Optional[tuple]:
        """(min x, min y, max x, max y) in metres: the objectives with room
        round them, or the players when the map has nothing to stand on."""
        points = [(z.pos[0], z.pos[1], z.radius) for z in snapshot.zones]
        points += [(hl.pos[0], hl.pos[1], hl.radius) for hl in snapshot.hills]
        points += [(f.pos[0], f.pos[1], 0.0) for f in snapshot.flags]
        points += [(b.pos[0], b.pos[1], 0.0) for b in snapshot.bays]
        if not points:
            points = [(p.pos[0], p.pos[1], 0.0) for p in snapshot.players if p.alive and p.pos]
            points += [(bot.pos[0], bot.pos[1], 0.0) for bot in snapshot.bots]
        if not points:
            return None
        x0 = min(x - r for x, _y, r in points)
        x1 = max(x + r for x, _y, r in points)
        y0 = min(y - r for _x, y, r in points)
        y1 = max(y + r for _x, y, r in points)
        biggest = max(r for _x, _y, r in points)
        room = max(0.12 * max(x1 - x0, y1 - y0), 2.5 * biggest if len(points) == 1 else 0.0, 25.0)
        return (x0 - room, y0 - room, x1 + room, y1 + room)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QColor("#050500"))
        painter.setPen(QPen(QColor(EDGE)))
        painter.drawRect(0, 0, w - 1, h - 1)
        snapshot = self._snapshot
        box = self.bounds(snapshot) if snapshot is not None and snapshot.from_memory else None
        if box is None:
            painter.setPen(QColor(DIM))
            painter.setFont(_font(9))
            words = ("Nothing to draw yet." if snapshot is None or snapshot.from_memory
                     else "The drawing needs WolfRAT on the game server's PC.")
            painter.drawText(QRectF(12, 0, w - 24, h),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, words)
            return
        x0, y0, x1, y1 = box
        pad = 10.0
        scale = min((w - 2 * pad) / max(1e-6, x1 - x0), (h - 2 * pad - 14) / max(1e-6, y1 - y0))
        off_x = pad + ((w - 2 * pad) - (x1 - x0) * scale) / 2
        off_y = pad + ((h - 2 * pad - 14) - (y1 - y0) * scale) / 2

        def place(pos) -> QPointF:
            return QPointF(off_x + (pos[0] - x0) * scale, off_y + (y1 - pos[1]) * scale)

        def clamp(point: QPointF) -> tuple:
            x = min(max(point.x(), 5.0), w - 5.0)
            y = min(max(point.y(), 5.0), h - 19.0)
            return QPointF(x, y), (x != point.x() or y != point.y())

        front = np_.front_line(snapshot)
        for zone in snapshot.zones:
            centre, radius = place(zone.pos), max(4.0, zone.radius * scale)
            colour = _colour(zone.team)
            fill = QColor(colour)
            fill.setAlpha(int(40 + 110 * zone.secure) if zone.team in TEAMS else 30)
            hot = zone.team in TEAMS and zone.enemies > 0
            pen = QPen(QColor(TONE_COLOUR["hot"]) if hot else colour, 2.2 if hot else 1.4)
            if zone.number in front and not hot:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(QBrush(fill))
            painter.drawEllipse(centre, radius, radius)
            painter.setPen(QColor("#ffffff"))
            painter.setFont(_font(9, True))
            painter.drawText(QRectF(centre.x() - 20, centre.y() - radius - 15, 40, 14),
                             Qt.AlignmentFlag.AlignCenter, zone.letter)
        for hill in snapshot.hills:
            centre, radius = place(hill.pos), max(4.0, hill.radius * scale)
            holding = [t for t in TEAMS if snapshot.teams.get(t, np_.TeamScore()).holders > 0]
            colour = _colour(holding[0]) if len(holding) == 1 else QColor(TONE_COLOUR["hot"] if holding else GOLD)
            fill = QColor(colour)
            fill.setAlpha(70)
            painter.setPen(QPen(colour, 2.0))
            painter.setBrush(QBrush(fill))
            painter.drawEllipse(centre, radius, radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for bay in snapshot.bays:
            point, _out = clamp(place(bay.pos))
            painter.setPen(QPen(_colour(bay.team), 1.6))
            painter.drawRect(QRectF(point.x() - 6, point.y() - 6, 12, 12))
        side = np_.players_side(snapshot)
        for bot in snapshot.bots:                       # co-op: the enemy solid, bots on the players' side hollow
            point, _out = clamp(place(bot.pos))
            colour = _colour(bot.team)
            if bot.team == side:
                painter.setPen(QPen(colour, 1.1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(colour))
            painter.drawEllipse(point, 2.4, 2.4)
        for player in snapshot.players:
            if not player.alive or not player.pos:
                continue
            point, outside = clamp(place(player.pos))
            colour = _colour(player.team)
            if outside:
                painter.setPen(QPen(colour, 1.2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(point, 2.5, 2.5)
            else:
                painter.setPen(QPen(QColor("#000000"), 0.8))
                painter.setBrush(QBrush(colour))
                painter.drawEllipse(point, 3.6, 3.6)
        for flag in snapshot.flags:
            point, _out = clamp(place(flag.pos))
            colour = QColor(GOLD) if flag.team == 0 else _colour(flag.team)
            painter.setPen(QPen(QColor("#ffffff"), 1.4))
            painter.drawLine(QPointF(point.x(), point.y() + 7), QPointF(point.x(), point.y() - 9))
            painter.setPen(QPen(QColor("#000000"), 0.6))
            painter.setBrush(QBrush(colour))
            painter.drawPolygon(QPolygonF([QPointF(point.x(), point.y() - 9), QPointF(point.x() + 10, point.y() - 5),
                                           QPointF(point.x(), point.y() - 1)]))
            if flag.carrier:
                painter.setPen(QPen(QColor(TONE_COLOUR["hot"]), 1.4))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(point, 8.0, 8.0)
        # the scale: a round number of metres about a fifth of the width
        want = (w * 0.22) / scale
        step = 10 ** math.floor(math.log10(max(1.0, want)))
        metres = max(m for m in (step, 2 * step, 5 * step) if m <= max(want, step))
        painter.setPen(QPen(QColor(DIM), 1.2))
        y = h - 8
        painter.drawLine(QPointF(10, y), QPointF(10 + metres * scale, y))
        painter.drawLine(QPointF(10, y - 3), QPointF(10, y + 3))
        painter.drawLine(QPointF(10 + metres * scale, y - 3), QPointF(10 + metres * scale, y + 3))
        painter.setFont(_font(7.5))
        painter.drawText(QRectF(16 + metres * scale, y - 7, 80, 14), Qt.AlignmentFlag.AlignVCenter,
                         f"{metres:.0f} m")
        painter.drawText(QRectF(w - 60, y - 7, 52, 14),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "north up")


# ---- the tab ------------------------------------------------------------------------
class NowPlayingTab(QWidget):
    """``reader`` is the Bans tab's jo_players.LocalServerPlayers (the tab
    asks it for its read-only handle); ``server_info`` gives what the admin
    port knows: {"map_title", "map_file", "next_title", "next_guessed",
    "left_min", "limit_min", "connected"}."""

    COLUMNS = ("Player", "K", "D", "Pts", "Ping", "HP", "Weapon", "Where")
    COLUMN_TIPS = ("", "Kills", "Deaths", "Points", "Ping", "Health", "The weapon in hand",
                   "The zone, the hill or the flag the player is on")

    def __init__(self, reader=None, server_info: Optional[Callable[[], dict]] = None,
                 clock: Callable[[], float] = time.time, match_reader=None, parent=None):
        super().__init__(parent)
        self._reader = reader
        self._server_info = server_info or (lambda: {})
        self._clock = clock
        if match_reader is None:
            # the round clock's rate is timed on a monotonic clock unless a test
            # gives its own (review 02-now-playing 13)
            match_reader = np_.MatchReader(clock=time.monotonic if clock is time.time else clock)
        self._match = match_reader
        self._admin_players: list = []
        self._shown_rows: dict = {}          # table index -> the rows last put in it
        self._away = False                   # the tab was hidden since the last picture
        self._remote_clock = MapClock()      # remote view: a 0 that was never seen running
        self._read_problem = ""
        self._last: Optional[Snapshot] = None
        self._feed = np_.Feed()
        self._graph: deque = deque(maxlen=GRAPH_POINTS)
        self._graph_at = 0.0
        self.snapshot: Optional[Snapshot] = None
        self._build_ui()
        self._timer = QTimer(self)
        self._timer.setInterval(READ_MS)
        self._timer.timeout.connect(self.refresh)
        self.show_snapshot(None, {})

    # ---- layout
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(6)

        head = QFrame()
        head.setStyleSheet(f"QFrame {{ background: {PANEL}; border: 1px solid {EDGE}; }}"
                           "QLabel { border: none; background: transparent; }")
        head_row = QHBoxLayout(head)
        head_row.setContentsMargins(10, 6, 10, 6)
        head_row.setSpacing(14)
        left = QVBoxLayout()
        left.setSpacing(1)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.type_lbl = QLabel("")
        self.type_lbl.setStyleSheet(f"background: {GOLD}; color: #000000; font-weight: bold; font-size: 8.5pt;"
                                    "padding: 2px 7px; border-radius: 3px;")
        self.map_lbl = QLabel("-")
        self.map_lbl.setStyleSheet("font-size: 15pt; font-weight: bold; color: #ffff00;")
        title_row.addWidget(self.type_lbl)
        title_row.addWidget(self.map_lbl, 1)
        left.addLayout(title_row)
        self.rule_lbl = QLabel("")
        self.rule_lbl.setStyleSheet(f"font-size: 9pt; color: {DIM};")
        self.rule_lbl.setWordWrap(True)
        left.addWidget(self.rule_lbl)
        head_row.addLayout(left, 1)
        next_col = QVBoxLayout()
        next_col.setSpacing(0)
        next_cap = QLabel("UP NEXT")
        next_cap.setStyleSheet(f"font-size: 7.5pt; color: {DIM}; font-weight: bold;")
        self.next_lbl = QLabel("-")
        self.next_lbl.setStyleSheet(f"font-size: 10.5pt; color: {GOLD}; font-weight: bold;")
        next_col.addWidget(next_cap)
        next_col.addWidget(self.next_lbl)
        head_row.addLayout(next_col)
        time_col = QVBoxLayout()
        time_col.setSpacing(0)
        self.time_cap = QLabel("TIME LEFT")
        self.time_cap.setStyleSheet(f"font-size: 7.5pt; color: {DIM}; font-weight: bold;")
        self.time_cap.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.time_lbl = QLabel("-")
        self.time_lbl.setStyleSheet("font-size: 20pt; font-weight: bold; color: #40e040;")
        self.time_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.time_lbl.setMinimumWidth(96)
        time_col.addWidget(self.time_cap)
        time_col.addWidget(self.time_lbl)
        head_row.addLayout(time_col)
        root.addWidget(head)

        body = QHBoxLayout()
        body.setSpacing(6)
        score_col = QVBoxLayout()
        score_col.setSpacing(6)
        self.strip = ScoreStrip()
        self.graph = RoundGraph()
        self.panel = ObjectivePanel()
        score_col.addWidget(self.strip)
        score_col.addWidget(self.graph)
        score_col.addWidget(self.panel, 1)
        body.addLayout(score_col, 5)
        self.diagram = Diagram()
        body.addWidget(self.diagram, 3)
        feed_col = QVBoxLayout()
        feed_col.setSpacing(2)
        feed_cap = QLabel("WHAT JUST HAPPENED")
        feed_cap.setStyleSheet(f"font-size: 7.5pt; color: {DIM}; font-weight: bold;")
        feed_col.addWidget(feed_cap)
        self.feed_list = QListWidget()
        self.feed_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.feed_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.feed_list.setMinimumWidth(190)
        self.feed_list.setWordWrap(True)
        self.feed_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.feed_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.feed_list.setStyleSheet(f"QListWidget {{ background: {PANEL}; border: 1px solid {EDGE};"
                                     " font-size: 9pt; } QListWidget::item { padding: 2px 4px; }")
        feed_col.addWidget(self.feed_list, 1)
        body.addLayout(feed_col, 3)
        root.addLayout(body, 3)

        lists = QHBoxLayout()
        lists.setSpacing(6)
        self._lists = lists
        self.list_caps, self.tables = [], []
        for _side in TEAMS:
            column = QVBoxLayout()
            column.setSpacing(2)
            cap = QLabel("")
            cap.setStyleSheet(f"font-size: 8pt; color: {DIM}; font-weight: bold;")
            table = QTableWidget(0, len(self.COLUMNS))
            table.setHorizontalHeaderLabels(self.COLUMNS)
            for index, tip in enumerate(self.COLUMN_TIPS):
                table.horizontalHeaderItem(index).setToolTip(tip)
            table.verticalHeader().setVisible(False)
            table.verticalHeader().setMinimumSectionSize(16)
            table.verticalHeader().setDefaultSectionSize(20)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            table.setMinimumHeight(110)
            table.setStyleSheet("QTableWidget { font-size: 9pt; } QTableWidget::item { padding: 0px 3px; }"
                                "QHeaderView::section { padding: 1px 4px; font-size: 8.5pt; }")
            header = table.horizontalHeader()
            header.setMinimumSectionSize(24)
            header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(len(self.COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
            column.addWidget(cap)
            column.addWidget(table, 1)
            lists.addLayout(column, 1)
            self.list_caps.append(cap)
            self.tables.append(table)
        root.addLayout(lists, 2)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet(f"font-size: 8.5pt; color: {DIM};")
        root.addWidget(self.status_lbl)

    # ---- feeding
    def on_players(self, players: list) -> None:
        """Every admin-port poll: kept for a server on another PC."""
        self._admin_players = list(players or [])

    def showEvent(self, event):
        super().showEvent(event)
        # the timer first: a failed first read must not leave the tab frozen
        # (review 02-now-playing 3)
        self._timer.start()
        self.refresh()

    def hideEvent(self, event):
        self._timer.stop()
        if self._last is not None:
            self._away = True
        super().hideEvent(event)

    def refresh(self) -> None:
        """One look at the match, then show it.  Never raises: an odd value in
        the server's memory becomes a status line, not a crash box once a
        second (review 02-now-playing 3)."""
        try:
            info = dict(self._server_info() or {})
        except Exception:
            info = {}
        try:
            snapshot, status = self._take(info)
            self.status_lbl.setText(status)
            self.show_snapshot(snapshot, info)
            self._read_problem = ""
        except Exception as exc:          # noqa: BLE001 - shown on the tab, and logged once
            problem = f"{type(exc).__name__}: {exc}"
            if problem != self._read_problem:
                self._read_problem = problem
                logger.warning("Now Playing could not read the match: %s", problem)
            try:
                self.status_lbl.setText(
                    "Could not read the match from the server's memory just now "
                    f"({problem[:120]}). Trying again every second.")
            except Exception:
                pass

    def _take(self, info: dict) -> tuple:
        if info.get("connected") is False:
            return None, "Not connected to a game server."
        handle = None
        if self._reader is not None:
            try:
                handle = self._reader.handle()
            except Exception:
                handle = None
        if handle is not None:
            snapshot = self._match.read(handle)
            if snapshot is not None:
                return snapshot, "Live from the game server on this PC, once a second while this tab is open."
            # the handle is fine but the match isn't there: the reader's own
            # status still holds its last success line (review 02-now-playing 12)
            why = ("The server's memory did not look like a running match just now "
                   "(a map may be loading).")
        else:
            why = getattr(self._reader, "status", "") if self._reader is not None else ""
        return np_.plain_snapshot(self._admin_players), ("From the admin port only. " + str(why or "")).strip()

    # ---- showing
    def show_snapshot(self, snapshot: Optional[Snapshot], info: Optional[dict] = None) -> None:
        info = info or {}
        self.snapshot = snapshot
        if snapshot is None:
            # Nothing old is SHOWN, but the last picture, the graph and the feed
            # are kept: every map change drops the admin link for a moment, and
            # a brief drop mid-round must not wipe the round graph.  A new map
            # starts them again when it arrives (review 02-now-playing 14).
            reconnecting = bool(info.get("reconnecting"))
            self.type_lbl.setVisible(False)
            self.map_lbl.setText(str(info.get("map_title") or "-"))
            self.rule_lbl.setText("")
            self.next_lbl.setText(str(info.get("next_title") or "-"))
            self.time_lbl.setText("-")
            self.strip.show_sides({}, "", "Map changing / reconnecting..." if reconnecting
                                  else "Not connected")
            if reconnecting:
                self.status_lbl.setText("Reconnecting to the game server (this happens at every map change).")
            self.graph.show_points(())
            self.panel.show_rows(())
            self.diagram.show_snapshot(None)
            for index, (cap, table) in enumerate(zip(self.list_caps, self.tables)):
                cap.setText("")
                cap.setVisible(True)
                table.setRowCount(0)
                table.setVisible(True)
                self._shown_rows.pop(index, None)
            self._lists.setStretch(1, 1)
            return
        before = self._last
        if before is not None and before.from_memory != snapshot.from_memory:
            before = None                    # another source (another server): nothing to compare
            self._feed.reset()
        if before is None or np_.new_round(before, snapshot):
            self._graph.clear()
        away, self._away = self._away, False
        self._header(snapshot, info)
        self._score(snapshot, info)
        self.panel.show_rows(objective_rows(snapshot, before))
        self.diagram.show_snapshot(snapshot)
        self._players(snapshot)
        for text, tone in self._feed.update(snapshot):
            if away:
                # found on opening the tab, not seen happen (review 02-now-playing 11)
                text = f"While this tab was closed: {text}"
            self._say(text, tone, snapshot)
        self._last = snapshot

    def _header(self, snapshot: Snapshot, info: dict) -> None:
        name = np_.game_name(snapshot.game_type)
        family = self._remote_family(snapshot, info)
        if not name and family not in (None, vote_rules.MODE_OTHER):
            # server on another PC: the game type from the map file's family,
            # as the web admin does (review 02-now-playing 8)
            name = vote_rules.MODE_LABELS.get(family, "")
        self.type_lbl.setText(name.upper())
        self.type_lbl.setVisible(bool(name))
        self.map_lbl.setText(self._map_title(snapshot, info))
        self.rule_lbl.setText(np_.win_rule(snapshot))
        nxt = str(info.get("next_title") or "")
        self.next_lbl.setText(nxt or "Not set")
        self.next_lbl.setToolTip("The map after this one in the list (nothing is queued)."
                                 if info.get("next_guessed") else "")
        limit = snapshot.limit_min if snapshot.limit_min is not None else info.get("limit_min")
        if snapshot.mode == MODE_COOP:
            # no round clock on co-op: how long the mission has been played instead
            self.time_lbl.setText(np_.clock_text(snapshot.running_s))
            self.time_cap.setText("MISSION TIME, NO LIMIT" if snapshot.running_s is not None else "NO TIME LIMIT")
        elif snapshot.seconds_left is not None:
            self.time_lbl.setText(np_.clock_text(snapshot.seconds_left))
            self.time_cap.setText(f"TIME LEFT OF {limit} MIN" if limit else "TIME LEFT")
        elif info.get("left_min") is not None:
            # A co-op map says "0/30" all game: a 0 only counts once this map's
            # clock was seen above 0 (MapClock, Dale 2026-11-01; review
            # 02-now-playing 8).
            now = self._clock()
            left = self._remote_clock.minutes_left(
                map_name=str(info.get("map_file") or snapshot.mission or ""),
                remaining=info.get("left_min"), read_at=now, now=now)
            if left is None:
                self.time_lbl.setText("-")
                self.time_cap.setText("NO TIME LIMIT SHOWN")
            else:
                self.time_lbl.setText(f"{left} min")
                self.time_cap.setText(f"TIME LEFT OF {limit} MIN" if limit else "TIME LEFT")
        else:
            self.time_lbl.setText("-")
            self.time_cap.setText("TIME LEFT")
        low = snapshot.seconds_left is not None and snapshot.seconds_left <= 300
        self.time_lbl.setStyleSheet("font-size: 20pt; font-weight: bold; color: %s;"
                                    % ("#ff6040" if low else "#40e040"))

    _CO_PREFIX = re.compile(r"^\s*CO[-_]", re.IGNORECASE)
    _TRAINING = re.compile(r"^\s*\d\dTR|training", re.IGNORECASE)

    @classmethod
    def _remote_coop(cls, snapshot: Snapshot, info: dict) -> str:
        """'Co-op' / 'Training' when the picture is from the admin port only
        and the map's NAME says so, else ''.  A guess (unverified): the admin
        port never gives the game type, so this is tabs-maps' shared name check
        (map_names.looks_coop_or_training: CP01-CP19, '00TR', 'co-op' in the
        file or title) plus a 'CO-' / 'CO_' file prefix (review 02-now-playing 8:
        a remote co-op map said 'Joint Ops ahead by 46 kills')."""
        if snapshot.from_memory:
            return ""
        file = str(info.get("map_file") or snapshot.mission or "")
        title = str(info.get("map_title") or "")
        if not (map_names.looks_coop_or_training(file, title) or cls._CO_PREFIX.match(file)):
            return ""
        if cls._TRAINING.search(file) or title.casefold().startswith("training:"):
            return "Training"
        return "Co-op"

    @staticmethod
    def _remote_family(snapshot: Snapshot, info: dict):
        """The map file's mode family when the picture is from the admin port
        only; None for a picture from the server's memory."""
        if snapshot.from_memory:
            return None
        return vote_rules.game_mode(info.get("map_file") or "")

    @staticmethod
    def _map_title(snapshot: Snapshot, info: dict) -> str:
        """The map's name.  From the server's memory when WolfRAT reads it: the
        admin list names a new map only once its load is over, so for a while
        its title is the OLD map's (weather_tab.py MapWatch note; review
        02-now-playing 7).  The admin list then only gives the title."""
        listed = str(info.get("map_title") or "")
        if snapshot.from_memory and snapshot.mission:
            listed_file = str(info.get("map_file") or "")
            if listed and (not listed_file or listed_file.casefold() == snapshot.mission.casefold()):
                return listed
            title_of = info.get("title_of")
            if callable(title_of):
                try:
                    found = title_of(snapshot.mission)
                except Exception:
                    found = None
                if found:
                    return str(found)
            return snapshot.mission
        return listed or snapshot.mission or str(info.get("map_file") or "") or "-"

    def _score(self, snapshot: Snapshot, info: Optional[dict] = None) -> None:
        mode = snapshot.mode
        family = self._remote_family(snapshot, info or {})
        coop = self._remote_coop(snapshot, info or {})
        if coop:
            # Server on another PC on a co-op / training map: the players are
            # all on one side against the bots, so no 'ahead by N kills'
            # (review 02-now-playing 8).  Objectives are read only from the
            # server's memory, on the server's own PC.
            self.strip.show_sides({}, "", f"{coop}  -  {np_.plural(len(snapshot.players), 'player')}")
            self._graph.clear()
            self.graph.show_points(())
            self.graph.setVisible(False)
            return
        if family in (vote_rules.MODE_AS, vote_rules.MODE_TKOTH, vote_rules.MODE_CTF, vote_rules.MODE_FB):
            # Server on another PC on a mode that is not won on kills: the admin
            # port has no zones / hill / flags, so no "ahead by N kills"
            # (review 02-now-playing 8).
            counts = [sum(1 for p in snapshot.players if p.team == team) for team in TEAMS]
            self.strip.show_sides({}, "", f"{TEAM_NAMES[1]} {np_.plural(counts[0], 'player')}, "
                                          f"{TEAM_NAMES[2]} {np_.plural(counts[1], 'player')}")
            self._graph.clear()
            self.graph.show_points(())
            self.graph.setVisible(False)
            return
        if mode in (MODE_DM, MODE_HILL_SOLO, MODE_FLAG_ME):
            best = np_.leaders(snapshot, rows=1)
            solo = f"{best[0][0]} leads" if best else "Every player for himself"
            self.strip.show_sides({}, "", solo)
        elif mode == MODE_COOP:
            done = "Co-op"
            if snapshot.coop:
                done = ("All objectives done" if snapshot.coop[0] >= snapshot.coop[1]
                        else f"{snapshot.coop[0]} of {snapshot.coop[1]} objectives done")
            if snapshot.ai:
                done += f"  -  {np_.enemies_text(snapshot.ai[0]).lower()}"
            self.strip.show_sides({}, "", done)
        else:
            self.strip.show_sides(np_.sides(snapshot), np_.headline(snapshot))
        numbers = np_.number_now(snapshot)
        now = self._clock()
        if numbers is None:
            self._graph.clear()
        elif now - self._graph_at >= GRAPH_EVERY_S or not self._graph:
            self._graph.append((now, numbers[0], numbers[1]))
            self._graph_at = now
        self.graph.show_points(self._graph)
        self.graph.setVisible(numbers is not None)

    def player_lists(self, snapshot: Snapshot) -> list:
        """[(caption, colour, players), (caption, colour, players)]: Joint Ops
        and Rebels side by side, or the one list in two halves when the game
        has no teams."""
        order = lambda p: (-p.kills, p.deaths, p.name.casefold())
        if snapshot.mode == MODE_COOP:               # the other side is the bots: one list, full width
            everyone = sorted(snapshot.players, key=order)
            return [(f"PLAYERS ({len(everyone)})", GOLD, everyone), ("", GOLD, [])]
        if snapshot.mode in (MODE_DM, MODE_HILL_SOLO, MODE_FLAG_ME):
            if snapshot.mode == MODE_HILL_SOLO:
                order = lambda p: (-p.hill_s, -p.kills, p.name.casefold())
            elif snapshot.mode == MODE_FLAG_ME:
                order = lambda p: (-p.caps, -p.kills, p.name.casefold())
            everyone = sorted(snapshot.players, key=order)
            half = (len(everyone) + 1) // 2
            second = f"PLAYERS {half + 1} TO {len(everyone)}" if len(everyone) > half else ""
            return [(f"PLAYERS 1 TO {half}" if everyone else "PLAYERS", GOLD, everyone[:half]),
                    (second, GOLD, everyone[half:])]
        lists = []
        for team in TEAMS:
            mine = sorted((p for p in snapshot.players if p.team == team), key=order)
            lists.append([team, TEAM_COLOUR[team], mine, 0])
        for player in sorted((p for p in snapshot.players if p.team not in TEAMS), key=order):
            # joining / no team yet: under the shorter list, and counted apart in
            # its caption so the number matches the names (review 02-now-playing 10)
            entry = min(lists, key=lambda e: len(e[2]))
            entry[2].append(player)
            entry[3] += 1
        out = []
        for team, colour, players, teamless in lists:
            count = len(players) - teamless
            caption = f"{TEAM_NAMES[team].upper()} ({count})"
            if teamless:
                caption = f"{TEAM_NAMES[team].upper()} ({count}) + {teamless} WITH NO TEAM YET"
            out.append((caption, colour, players))
        return out

    def _players(self, snapshot: Snapshot) -> None:
        live = snapshot.from_memory
        one_list = snapshot.mode == MODE_COOP
        self.list_caps[1].setVisible(not one_list)
        self.tables[1].setVisible(not one_list)
        self._lists.setStretch(1, 0 if one_list else 1)
        team_game = snapshot.mode not in (MODE_DM, MODE_HILL_SOLO, MODE_FLAG_ME)
        for index, ((caption, colour, players), cap, table) in enumerate(
                zip(self.player_lists(snapshot), self.list_caps, self.tables)):
            cap.setText(caption)
            cap.setStyleSheet(f"font-size: 8pt; color: {colour}; font-weight: bold;")
            rows = []
            for player in players:
                health = "-"
                if live and player.alive and player.health is not None and 0 < player.health <= 1000:
                    health = str(player.health)
                name = player.name
                if team_game and player.team not in TEAMS and snapshot.mode != MODE_COOP:
                    name = f"{name} (no team yet)"
                cells = (name, str(player.kills), str(player.deaths),
                         str(player.points) if live else "-", str(player.ping) if player.ping is not None else "-",
                         health, player.weapon if live and player.alive else "",
                         np_.where(player, snapshot) if live else "")
                if live and not player.alive:
                    colours = (DIM,) * len(cells)
                elif player.team in TEAMS and team_game:
                    colours = (TEAM_COLOUR[player.team],) + (None,) * (len(cells) - 1)
                else:
                    colours = (None,) * len(cells)
                rows.append(tuple(zip(cells, colours)))
            self._fill(index, table, rows)

    def _fill(self, index: int, table: QTableWidget, rows: list) -> None:
        """Put ``rows`` (each a tuple of (text, colour or None)) into ``table``,
        touching only the cells that changed, and nothing at all when no cell
        did.  Rebuilding every cell each second made Qt measure each column
        again per cell: 0.5 s a second at 64 players (review 02-now-playing 2)."""
        before = self._shown_rows.get(index)
        if before == rows and table.rowCount() == len(rows):
            return
        header = table.horizontalHeader()
        sized = [column for column in range(table.columnCount())
                 if header.sectionResizeMode(column) == QHeaderView.ResizeMode.ResizeToContents]
        table.setUpdatesEnabled(False)
        for column in sized:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        try:
            if table.rowCount() != len(rows):
                table.setRowCount(len(rows))
            for row, cells in enumerate(rows):
                old = before[row] if before is not None and row < len(before) else None
                for column, (text, colour) in enumerate(cells):
                    item = table.item(row, column)
                    if item is not None and old is not None and old[column] == (text, colour):
                        continue
                    if item is None:
                        item = QTableWidgetItem()
                        if 1 <= column <= 5:
                            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                        table.setItem(row, column, item)
                    if item.text() != text:
                        item.setText(text)
                    if colour:
                        item.setForeground(QColor(colour))
                    else:
                        item.setData(Qt.ItemDataRole.ForegroundRole, None)
        finally:
            for column in sized:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            table.setUpdatesEnabled(True)
        self._shown_rows[index] = rows

    def _say(self, text: str, tone: str, snapshot: Snapshot) -> None:
        if snapshot.seconds_left is not None:
            stamp = np_.clock_text(snapshot.seconds_left)             # time left on the round
        elif snapshot.running_s is not None:
            stamp = np_.clock_text(snapshot.running_s)                # co-op: time into the mission
        else:
            stamp = time.strftime("%H:%M:%S", time.localtime(self._clock()))
        item = QListWidgetItem(f"{stamp}  {text}")
        item.setForeground(QColor(TONE_COLOUR.get(tone) or GOLD))
        self.feed_list.insertItem(0, item)
        while self.feed_list.count() > FEED_ROWS:
            self.feed_list.takeItem(self.feed_list.count() - 1)


__all__ = ["Diagram", "NowPlayingTab", "ObjectivePanel", "RoundGraph", "Row", "ScoreStrip", "objective_rows"]
