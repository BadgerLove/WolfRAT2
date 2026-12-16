"""The "Automatic" row in the Players tab's Team Balance box.

Owns the settings file and the `Balancer`.  The main window gives it
``say(text)``, ``move(player, to_team)`` and ``set_jo_balance(bool)``, points
the three ``*_source`` callables at the Bans tab (game type), Map Voting
(current map, vote running) and feeds it players, chat and server settings.

Balance by rating (2026-12-11): a second row, "Also balance by player rating (MMR)"
and the score it acts at.  Three more sources - ``rating_source`` (name -> rating),
``round_source`` ((round id, seconds in) or None) and ``minutes_left_source`` - come
from the Match records box and the server's GameTime; with no ratings the balancer
works as it always did.
"""

from __future__ import annotations

import json
import os
import time
from typing import Callable, Optional

from PyQt6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout, QWidget

from wolfrat import coop_guard
from wolfrat import game_modes
from wolfrat import manual_mode
from wolfrat import chat_speaker
from wolfrat import safe_store
from wolfrat.auto_balance import (DEFAULT_GAP, DEFAULT_TRIGGER, FAIR_SCORE, MODE_JOINTOPS, MODE_LABELS,
                                  MODE_OFF, MODE_WOLFRAT, START_HOLD_SECONDS, TEAM_NAMES, VOLUNTEER,
                                  Balancer, Move, Note, Place, Say, Tell, extra_teams, is_team_game, teams)

TRIGGER_RANGE = (FAIR_SCORE, 100)

SETTINGS_FILE = "wolfrat_balance.json"


class AutoBalancePanel(QWidget):
    def __init__(self, folder: str, say: Callable[[str], None],
                 move: Callable[[dict, int], None], set_jo_balance: Callable[[bool], None],
                 clock: Callable[[], float] = time.time, rng=None, parent=None,
                 place: Optional[Callable[[dict, int], None]] = None,
                 log: Callable[[str], None] = lambda _text: None) -> None:
        super().__init__(parent)
        self._path = os.path.join(folder, SETTINGS_FILE)
        self._say, self._move, self._set_jo_balance = say, move, set_jo_balance
        # A joining player: the plain team swap (no kill), and a line for WolfRAT's own log.
        # No ``place`` = the feature cannot run (nobody is ever moved the ordinary way for it).
        self._place, self._log = place, log
        cfg = self._load()
        # pick: a hand-edited list / table there is not a mode, and must not
        # stop the panel (review-1215 verify N-S11).
        self.mode = safe_store.pick(cfg, "mode", MODE_OFF, str, choices=list(MODE_LABELS),
                                    label=self._LABEL)
        # What "!autobalance on" goes back to: the kind of balance the owner last had on.
        last = cfg.get("last_on")
        self.last_on = last if last in (MODE_JOINTOPS, MODE_WOLFRAT) else MODE_WOLFRAT
        if self.mode != MODE_OFF:
            self.last_on = self.mode
        self.balancer = Balancer(gap=int(cfg.get("gap", DEFAULT_GAP)), clock=clock, rng=rng)
        self.balancer.skill_on = cfg.get("skill", True) is not False
        self.balancer.place_on = place is not None and cfg.get("place", True) is not False
        self._place_wanted = cfg.get("place", True) is not False
        try:
            trigger = int(cfg.get("trigger", DEFAULT_TRIGGER))
        except (TypeError, ValueError, OverflowError):      # 'Infinity' / 1e999: N-S11
            trigger = DEFAULT_TRIGGER
        self.balancer.trigger = min(max(trigger, TRIGGER_RANGE[0]), TRIGGER_RANGE[1])
        # Balance by rating: set by the main window (the Match records box, the server's GameTime).
        self.rating_source: Callable[[str], Optional[float]] = lambda _name: None
        # False = the match records have no player with a duel yet (or no records at all): the
        # balance is then the old way, volunteers and random picks (review 2026-12-15 R3/B1).
        self.has_ratings_source: Callable[[], bool] = lambda: True
        self.round_source: Callable[[], Optional[tuple]] = lambda: None
        self.minutes_left_source: Callable[[], Optional[float]] = lambda: None
        self.round_state_source: Callable[[], Optional[tuple]] = lambda: None
        self.arrived_source: Callable[[str], Optional[float]] = lambda _name: None
        self.score_kept_source: Callable[[], bool] = lambda: False
        self.joining_source: Callable[[str], Optional[tuple]] = lambda _name: None
        # Coloured lines through the chat helper, set by the main window: one player only /
        # everybody (the second needs the name of any player on the server).  None = no helper.
        self.private_source: Optional[Callable[[str, str], bool]] = None
        self.broadcast_source: Optional[Callable[[str, str], bool]] = None
        self.balancer.rating_of = self._rating_of
        self.balancer.start_delay = lambda: self._start_delay
        self._start_delay: Optional[float] = None
        self.balancer.round_now = lambda: self.round_source()
        self.balancer.minutes_left = lambda: self.minutes_left_source()
        self.balancer.round_state = lambda: self.round_state_source()
        self.balancer.arrived_at = lambda name: self.arrived_source(name)
        self.balancer.score_kept = lambda: self.score_kept_source()
        self.balancer.joining = lambda name: self.joining_source(name)
        self.game_type_source: Callable[[], Optional[int]] = lambda: None
        self.current_map_source: Callable[[], Optional[str]] = lambda: None
        self.vote_active_source: Callable[[], bool] = lambda: False
        self._server_jo_balance: Optional[bool] = None
        self._players: list = []
        self._build()
        self.refresh_status()

    # ---- settings file ----------------------------------------------------------
    _LABEL = "Auto balance settings (wolfrat_balance.json)"

    def _load(self) -> dict:
        # safe_store + one check per value (review-1215 04-players 34,
        # 17-core pattern 1): a damaged file is kept aside and the owner told
        # (no silent switch-off); a gap outside 2-6 or not a number gets the
        # default.
        data = safe_store.load_data(self._path, label=self._LABEL)
        if "gap" in data:
            data["gap"] = safe_store.pick(data, "gap", DEFAULT_GAP, int, label=self._LABEL)
            if not 2 <= data["gap"] <= 6:
                safe_store.pick({"gap": None}, "gap", DEFAULT_GAP, int, label=self._LABEL)
                data["gap"] = DEFAULT_GAP
        return data

    def _save(self) -> None:
        safe_store.save(self._path, {"mode": self.mode, "gap": self.balancer.gap,
                                     "skill": self.balancer.skill_on, "trigger": self.balancer.trigger,
                                     "place": self._place_wanted, "last_on": self.last_on},
                        label=self._LABEL)

    # ---- UI -------------------------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Automatic:"))
        self.mode_combo = QComboBox()
        for key in (MODE_OFF, MODE_JOINTOPS, MODE_WOLFRAT):
            self.mode_combo.addItem(MODE_LABELS[key], key)
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(self.mode))
        self.mode_combo.setToolTip(
            "Joint Ops' own balance only runs as a new map starts.\n"
            "WolfRAT's runs during the round and warns 30 s before it moves anybody.\n"
            "With 'Also balance by player rating' ticked and ratings on this PC, WolfRAT\n"
            "picks who moves by rating and nobody is asked to volunteer.\n"
            f"Without (box unticked, or no ratings yet), players can volunteer with {VOLUNTEER};\n"
            "volunteers move first, then players picked at random.")
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        row.addWidget(self.mode_combo, 1)
        row.addWidget(QLabel("when a team has"))
        self.gap_spin = QSpinBox()
        self.gap_spin.setRange(2, 6)
        self.gap_spin.setValue(self.balancer.gap)
        self.gap_spin.valueChanged.connect(self._gap_changed)
        row.addWidget(self.gap_spin)
        row.addWidget(QLabel("more players"))
        layout.addLayout(row)
        skill_row = QHBoxLayout()
        self.skill_box = QCheckBox("Also balance by player rating (MMR)")
        self.skill_box.setChecked(self.balancer.skill_on)
        self.skill_box.setToolTip(
            "Needs WolfRAT's automatic balance above, and the match records (WolfRAT on the\n"
            "server's PC). WolfRAT works out one score for the teams: the gap between the two\n"
            "sides' average rating, plus up to 50 for each player one side has more (the full\n"
            "50 on small teams, about 25 at nine a side).\n"
            "With this ticked nobody is asked to volunteer: WolfRAT picks who moves, by rating,\n"
            "and tells each moved player why in a private line. A side's top players are never\n"
            "moved (the top two on a side of six or more) and nobody is moved twice in a round.\n"
            "With the numbers level and the score at the figure\n"
            "on the right or more, WolfRAT warns 30 s ahead and swaps one player each way.\n"
            "A difference in numbers alone never starts a swap: the ratings must be apart too.\n"
            "The side that is winning the round is never made stronger. Once a round, and once\n"
            "more only if somebody joining leaves it badly out (score past 100). Never in a\n"
            f"round's first {START_HOLD_SECONDS} seconds and never in its last 5 minutes.\n"
            "On our own server's records a side 50 or more ahead a minute into the round went\n"
            "on to win 18 rounds of 21. A lower figure swaps more often, and more often for nothing.")
        self.skill_box.toggled.connect(self._skill_toggled)
        skill_row.addWidget(self.skill_box, 1)
        skill_row.addWidget(QLabel("act at a score of"))
        self.trigger_spin = QSpinBox()
        self.trigger_spin.setRange(*TRIGGER_RANGE)
        self.trigger_spin.setSingleStep(5)
        self.trigger_spin.setValue(self.balancer.trigger)
        self.trigger_spin.valueChanged.connect(self._trigger_changed)
        skill_row.addWidget(self.trigger_spin)
        layout.addLayout(skill_row)
        self.place_box = QCheckBox("Put a joining player on the side that needs them, while they load in")
        self.place_box.setChecked(self._place_wanted)
        self.place_box.setToolTip(
            "Needs the balance by rating above. The server gives a joining player a side on\n"
            "numbers alone: with level teams it is always the Rebels. While the player is still\n"
            "loading in, WolfRAT works out the score with them on each side and, when the other\n"
            "side is the fairer one, swaps them across. They have not spawned yet, so nobody is\n"
            "killed, nothing is said in chat and the player lands on their side as normal.\n"
            "With the two sides about the same, they go to the side that is losing the round.\n"
            "With uneven numbers the server has already put them on the short side: left alone.\n"
            "Never once they are in the game. WolfRAT's log says what was done with each join.")
        self.place_box.toggled.connect(self._place_toggled)
        layout.addWidget(self.place_box)
        self._follow_mode()
        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

    def _mode_changed(self) -> None:
        old, new = self.mode, self.mode_combo.currentData()
        if new == old:
            return
        self.mode = new
        if new != MODE_OFF:
            self.last_on = new
        self.balancer.reset()
        self._save()
        if new == MODE_JOINTOPS:
            self._set_jo_balance(True)
        elif old == MODE_JOINTOPS:
            self._set_jo_balance(False)
        self._follow_mode()
        self.refresh_status()

    def _follow_mode(self) -> None:
        """The rating row only means something with WolfRAT's own balance chosen."""
        on = self.mode == MODE_WOLFRAT
        self.gap_spin.setEnabled(on)                   # the gap means nothing with Off or Joint Ops' own
        self.skill_box.setEnabled(on)
        self.trigger_spin.setEnabled(on and self.balancer.skill_on)
        self.place_box.setEnabled(on and self.balancer.skill_on and self._place is not None)

    def _place_toggled(self, checked: bool) -> None:
        self._place_wanted = checked
        self.balancer.place_on = checked and self._place is not None
        self._save()
        self.refresh_status()

    def _skill_toggled(self, checked: bool) -> None:
        self.balancer.skill_on = checked
        self.balancer.reset()
        self._save()
        self._follow_mode()
        self.refresh_status()

    def _trigger_changed(self, value: int) -> None:
        self.balancer.trigger = value
        self._save()
        self.refresh_status()

    def _gap_changed(self, value: int) -> None:
        self.balancer.gap = value
        self._save()
        self.refresh_status()

    # ---- the moderators' switches (!autobalance, !mmrbalance) --------------------------
    def chat_switch(self, command: str, word: str, by: str) -> tuple:
        """``!autobalance on|off`` / ``!mmrbalance on|off`` typed by ``by``.  Returns
        (changed, line): changed = True and the line for everybody, or False and a line
        for the one who typed it (the state, or why nothing was done).  What is switched is
        the same thing the Players tab shows, and it stays that way until somebody
        switches it back (Dale 2026-12-11)."""
        word = str(word or "").strip().lower()
        mmr = command == "!mmrbalance"
        what = "MMR balance" if mmr else "Auto-balance"
        is_on = (self.mode == MODE_WOLFRAT and self.balancer.skill_on) if mmr else self.mode != MODE_OFF
        if word not in ("on", "off"):
            if mmr and self.balancer.skill_on and self.mode != MODE_WOLFRAT:
                return False, "MMR balance is OFF: auto-balance is off."
            return False, f"{what} is {'ON' if is_on else 'OFF'}. {command} on / off"[:59]
        want = word == "on"
        if mmr:
            if want and self.mode != MODE_WOLFRAT:
                return False, "Turn auto-balance on first: !autobalance on"
            if want == self.balancer.skill_on:
                return False, f"{what} is already {'ON' if want else 'OFF'}."
            self.skill_box.setChecked(want)            # saves, resets a running warning
        else:
            if want == is_on:
                return False, f"{what} is already {'ON' if want else 'OFF'}."
            target = self.last_on if want else MODE_OFF
            self.mode_combo.setCurrentIndex(self.mode_combo.findData(target))
        return True, f"{what} {'ON' if want else 'OFF'} by {by}"[:59]

    # ---- feeding --------------------------------------------------------------------
    def _team_game(self) -> bool:
        return is_team_game(self.game_type_source(), self.current_map_source())

    def _rating_of(self, name: str) -> Optional[float]:
        try:
            if not self.has_ratings_source():
                return None
        except Exception:
            return None
        return self.rating_source(name)

    def manual_moved(self, names) -> None:
        """Balance Teams / Mix Teams has just moved these players (review 2026-12-15 B11)."""
        self.balancer.manual_moves(names)
        self.refresh_status()

    def on_players(self, players) -> None:
        self._players = list(players or [])
        allowed = (self.mode == MODE_WOLFRAT and self._team_game()
                   and not extra_teams(self._players)
                   and not self.vote_active_source()
                   and not manual_mode.quiet())
        self._do(self.balancer.tick(self._players, allowed))
        self.refresh_status()

    def on_chat(self, messages) -> None:
        """Volunteers (!1) in the NEW chat lines.  The server manager hands each
        line over once with its checked speaker (review 2026-12-15 patterns 7
        and 11): no seen-set of our own, so an old !1 never comes back as new
        (04-players fault 27), and 'a: !1' or a wrapped tail is nobody's."""
        for msg in messages or []:
            who, said = chat_speaker.speaker_and_said(msg, self._players)
            if not who:
                continue                 # WolfRAT's own line, a console line, a wrapped tail
            if said.strip().lower() == VOLUNTEER:
                if manual_mode.skip("Auto-balance"):
                    continue
                self._do(self.balancer.volunteer(who))
        if messages:
            self.refresh_status()

    def reset_chat(self) -> None:
        """Called on every new admin connection (app.py connects it to connected_signal).
        Which chat lines are new is the server manager's job; the balancer starts afresh:
        a warning or a move left over from before the map change is dropped, and with the
        round's start unknown nobody is moved in the first seconds (review 2026-12-15 B2)."""
        self.balancer.new_connection()
        self.refresh_status()

    def on_settings(self, settings: dict) -> None:
        lower = {str(k).lower(): v for k, v in (settings or {}).items()}
        value = lower.get("autobalanceonrecycle")
        self._server_jo_balance = None if value is None else str(value).lower() in ("1", "true", "on")
        delay = lower.get("startdelay")
        try:
            self._start_delay = float(str(delay).strip().rstrip("s")) if delay is not None else None
        except ValueError:
            self._start_delay = None
        self.refresh_status()

    def _do(self, actions) -> None:
        for action in actions:
            if isinstance(action, Move):
                self._move(action.player, action.to_team)
            elif isinstance(action, Place):
                if self._place is not None:
                    self._place(action.player, action.to_team)
            elif isinstance(action, Note):
                try:
                    self._log(action.text)
                except Exception:
                    pass
            elif isinstance(action, Tell):
                self._tell(action.name, action.text)
            elif isinstance(action, Say):
                if not (action.colour and self._broadcast(f"<c{action.colour}>{action.text}")):
                    self._say(action.text)

    def _tell(self, name: str, text: str) -> bool:
        """One coloured line to one player.  No helper = nothing (the line for everybody
        already says who was moved)."""
        if self.private_source is None:
            return False
        try:
            return bool(self.private_source(name, text))
        except Exception:
            return False

    def _broadcast(self, text: str) -> bool:
        """One coloured line to everybody through the helper; False = say it the plain way."""
        if self.broadcast_source is None:
            return False
        for player in [p for p in self._players if str(p.get("id", "")) != "0"][:3]:
            try:
                if self.broadcast_source(str(player.get("name", "")), text):
                    return True
            except Exception:
                pass
        return False

    # ---- status line ----------------------------------------------------------------
    def status_text(self) -> str:
        jo = {True: "on", False: "off", None: "not read yet"}[self._server_jo_balance]
        if self.mode == MODE_OFF:
            extra = " (Joint Ops' own balance is still ON on the server)" if self._server_jo_balance else ""
            return "Automatic balance is off." + extra
        if self.mode == MODE_JOINTOPS:
            return f"Joint Ops balances teams as each new map starts. Server setting: {jo}."
        game_type = self.game_type_source()
        if game_type is not None and coop_guard.is_coop(game_type):
            return "Paused - co-op map."
        if not self._team_game():
            if game_type is not None and game_modes.has_teams(game_type):
                # King of the Hill (0x00001) is two teams (Dale 2026-12-15); whether the automatic
                # balance should run on it is not decided yet: it does not, as before.
                return "Paused - WolfRAT's automatic balance does not run on King of the Hill."
            if game_type is None:
                return ("Paused - not a team game, going by the map's name "
                        f"({self.current_map_source() or 'no map yet'}). WolfRAT can only read the "
                        "game type with the server on this PC.")
            return "Paused - not a team game."
        if extra_teams(self._players):
            return ("Off for this game - it has more than two teams, and WolfRAT and the "
                    "server's swap only know Joint Ops and Rebels.")
        if self.vote_active_source():
            return "Paused - map vote running."
        sides = teams(self._players)
        score = f"{TEAM_NAMES[1]} {len(sides[1])} v {TEAM_NAMES[2]} {len(sides[2])}"
        if manual_mode.quiet():
            # 06-settings M5: the panel never moves anyone in Manual mode
            return f"Held: Manual mode ({score}). Nobody is moved until you pick Full."
        rating = self._rating_text()
        if game_type is None:
            rating += (" Team game going by the map's name: WolfRAT can only read the game "
                       "type with the server on this PC.")
        if self._server_jo_balance:
            rating += " Joint Ops' own balance is also ON on the server."
        if self.balancer.pending():
            return f"Moving players - waiting for the server to show the move ({score}).{rating}"
        state = self.balancer.state
        skill = self.balancer.why == "skill"
        if state == "countdown":
            n = len(self.balancer.volunteers)
            what = "Swapping one player each way" if skill else "Balancing"
            if self.balancer.auto:
                return (f"{what} in {self.balancer.seconds_left()}s - "
                        f"players picked by rating ({score}).{rating}")
            return (f"{what} in {self.balancer.seconds_left()}s - "
                    f"{n} volunteer{'s' if n != 1 else ''} ({score}).{rating}")
        if state == "settling":
            what = "Teams uneven on rating" if skill else "Teams uneven"
            return f"{what} ({score}) - warning the players shortly.{rating}"
        if state == "cooldown":
            done = f": {self.balancer.last_result}" if self.balancer.last_result else ""
            return f"Just balanced{done} ({score}) - watching again in a moment.{rating}"
        return f"Watching: {score}.{rating}"

    def _rating_text(self) -> str:
        """The second sentence of the status: where the score stands."""
        balancer = self.balancer
        if not balancer.skill_on:
            return ""
        if balancer.score is None:
            sides = teams(self._players)
            if not sides[1] or not sides[2]:
                return ""
            return (" Rating: no ratings here yet (needs the match records on the server's PC and "
                    f"players with duels in them) - players can volunteer with {VOLUNTEER}, the rest are "
                    "picked at random.")
        value = int(round(abs(balancer.score)))
        if value == 0:
            text = " Rating: level"
        else:
            ahead = TEAM_NAMES[1 if balancer.score > 0 else 2]
            text = f" Rating: {ahead} ahead by {value}"
        text += f" (acts at {balancer.trigger})"
        if balancer.held and balancer.state in ("idle", "countdown"):
            text += f" - {balancer.held}"
        text += "."
        if balancer.place_on and balancer.last_join:
            text += f" Last join: {balancer.last_join}."
        return text

    def refresh_status(self) -> None:
        self.status_lbl.setText(self.status_text())
