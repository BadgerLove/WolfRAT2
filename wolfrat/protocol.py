"""Compatibility facade over the typed retail admin session.

Runtime code talks to :class:`ServerManager`; only the explicit raw-console
entry point can submit untyped text.  Socket ownership, framing, authentication,
request ordering, reply correlation, and snapshots all live in
``RetailAdminSession``.
"""

from __future__ import annotations

from concurrent.futures import Future, InvalidStateError
from dataclasses import dataclass, replace
import errno
import logging
import random
import threading
from typing import Callable, Iterable, Mapping, Optional

from .admin_commands import (
    AdminCommands,
    set_parse_warning_sink,
    AdminOperation,
    AvailableMission,
    CommandSpec,
    GameSettings,
    MAX_CHAT_LEN,
    MAX_CHAT_TOKENS,
    chat_limit,
    extended_chat,
    MissionEntry,
    PlayerEntry,
    SETTING_SCHEMA,
    WeaponEntry,
    WeaponMode,
)
from . import chat_markup, chat_out, wire_text
from . import login_help
from .coop_guard import REFUSAL as COOP_REFUSAL
from . import chat_speaker
from . import map_names
from .admin_session import (
    CommandResult,
    RawResult,
    RequestPriority,
    RetailAdminSession,
)


CHAT_MAX_LEN = MAX_CHAT_LEN
_LOGGER = logging.getLogger("wolfrat.protocol")
_SECRET_SETTING_NAMES = frozenset(
    key.casefold()
    for key, kind in SETTING_SCHEMA.items()
    if kind == "secret"
)


class _MissionNotFoundError(ValueError):
    """A mission target is absent, rather than present but ambiguous."""


def _connect_refused(error: BaseException) -> bool:
    """True when a connect failed because nothing listens on the admin port
    (the game server is not running), not because it was slow to answer."""

    return (
        isinstance(error, ConnectionRefusedError)
        or getattr(error, "errno", None) == errno.ECONNREFUSED
        or getattr(error, "winerror", None) == 10061
    )


@dataclass(frozen=True)
class TeamWorkflow:
    """One planned team mutation and the messages describing that plan."""

    messages: tuple[str, ...]
    completion: Future


import datetime as _datetime
import os
import re as _re
import sys
import time as _time

# Wire log: a "logs" folder next to WolfRAT2.exe, one file per run and per
# day (Dale, 2026-11-21: SgtMudd's single wolfrat_wire.log, which only ever
# grew, had reached 3.5 GB). Each file is named after the local date and time
# it starts, wolfrat_wire_2026-11-21_14-32.log, so the files sort in order. A
# new file starts when WolfRAT starts and again at the first line after local
# midnight (the PC's own time zone). Files older than WIRE_LOG_KEEP_DAYS go
# when a file starts. The old single wolfrat_wire.log is moved into the
# folder once, as wolfrat_wire_until_<date>_<time>.log, and ages out the same
# way. Lines stay few because the 5 s poll replies are only written when they
# change (ServerManager._wire_changed) and a line repeated back to back is
# folded into one "repeated" note.
WIRE_LOG_KEEP_DAYS = 30
_WIRE_FILE_DATE = _re.compile(r"^wolfrat_wire_(?:until_)?(\d{4}-\d{2}-\d{2})(?:_[\d-]+)?\.log$")
_wire_lock = threading.Lock()
_wire_day = None          # local date of the current file, for the midnight switch
_wire_file = None         # path of the file being written
_wire_last = None         # last message written (without its time stamp)
_wire_repeats = 0         # how many times _wire_last repeated since
_wire_repeat_time = ""    # time of the latest repeat


_wire_dir = None          # set_wire_dir: WolfRAT's data folder when run from source


def set_wire_dir(folder) -> None:
    """Where the wire log goes when WolfRAT runs from source: its data folder
    (review-1215 fault 30: it went to whatever folder Python was started in,
    and --data-dir did not move it).  The exe keeps its own folder."""
    global _wire_dir, _wire_file
    folder = str(folder) if folder else None
    with _wire_lock:
        if folder != _wire_dir:
            _wire_dir = folder
            _wire_file = None             # the next line starts this run's file there


def _wire_base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    if _wire_dir:
        return _wire_dir
    return os.getcwd()


def _wire_log_dir():
    return os.path.join(_wire_base_dir(), 'logs')


def _wire_legacy_path():
    """Where versions up to 2.10.24 kept their one, ever-growing log."""
    return os.path.join(_wire_base_dir(), 'wolfrat_wire.log')


def _wire_log_path(now=None):
    """The file a run or day that starts at ``now`` writes to."""
    now = now or _time.localtime()
    return os.path.join(
        _wire_log_dir(), f"wolfrat_wire_{_time.strftime('%Y-%m-%d_%H-%M', now)}.log"
    )


def _wire_housekeeping(now) -> None:
    """Make the folder, move the old single log in, delete expired files."""
    folder = _wire_log_dir()
    os.makedirs(folder, exist_ok=True)
    legacy = _wire_legacy_path()
    if os.path.isfile(legacy):
        target = os.path.join(
            folder, f"wolfrat_wire_until_{_time.strftime('%Y-%m-%d_%H-%M', now)}.log"
        )
        if not os.path.exists(target):
            os.replace(legacy, target)
    today = _datetime.date(now.tm_year, now.tm_mon, now.tm_mday)
    cutoff = today - _datetime.timedelta(days=WIRE_LOG_KEEP_DAYS)
    for name in os.listdir(folder):
        match = _WIRE_FILE_DATE.match(name)
        if not match:
            continue
        try:
            started = _datetime.date.fromisoformat(match.group(1))
        except ValueError:
            continue
        if started < cutoff:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


def _wire_append(path, lines) -> None:
    with open(path, 'a', encoding='utf-8') as f:
        f.write("\n".join(lines) + "\n")


def wire_log(message: str) -> None:
    """Append one line to today's wire log (logs/wolfrat_wire_<date>_<time>.log)."""
    global _wire_day, _wire_file, _wire_last, _wire_repeats, _wire_repeat_time
    now = _time.localtime()
    stamp = _time.strftime('%H:%M:%S', now)
    try:
        with _wire_lock:
            if message == _wire_last:
                _wire_repeats += 1
                _wire_repeat_time = stamp
                return
            lines = []
            day = _time.strftime('%Y-%m-%d', now)
            switching = _wire_file is None or day != _wire_day
            if _wire_repeats:
                times = "once more" if _wire_repeats == 1 else f"{_wire_repeats} more times"
                note = f"[{_wire_repeat_time}] (line above repeated {times})"
                if switching and _wire_file is not None:
                    _wire_append(_wire_file, [note])  # it belongs to the old day
                else:
                    lines.append(note)
            if switching:
                _wire_housekeeping(now)
                _wire_file = _wire_log_path(now)
                _wire_day = day
                lines.append(f"---------- {_time.strftime('%A %d %B %Y', now)} ----------")
            lines.append(f"[{stamp}] {message}")
            _wire_last, _wire_repeats = message, 0
            _wire_append(_wire_file, lines)
    except Exception as e:
        print(f"WIRE LOG ERROR: {e}")
    _LOGGER.debug("%s", message)


# No line is written on import any more: main() first says where the log goes
# (set_wire_dir), then writes the run's first line, "=== WolfRAT ... STARTED ==="
# (review-1215 fault 30).


class _ProtocolView:
    """Read-only compatibility view for extensions checking connectivity."""

    __slots__ = ("_manager",)

    def __init__(self, manager: "ServerManager") -> None:
        object.__setattr__(self, "_manager", manager)

    @property
    def connected(self) -> bool:
        return self._manager.is_connected

    def __setattr__(self, name, value) -> None:
        raise AttributeError("protocol compatibility view is read-only")


class ServerManager:
    """Qt-friendly adapter over one mandatory :class:`RetailAdminSession`.

    Submitting a semantic mutation commits its complete mutation/readback
    workflow. Cancelling the returned Future only detaches that observer; it
    cannot safely retract bytes already sent or leave a multi-step workflow
    half applied.
    """

    def __init__(
        self,
        *,
        session_factory: Callable[..., RetailAdminSession] = RetailAdminSession,
        verification_attempts: int = 5,
        verification_delay: float = 0.2,
    ) -> None:
        if verification_attempts < 1:
            raise ValueError("verification_attempts must be positive")
        if verification_delay < 0:
            raise ValueError("verification_delay cannot be negative")
        self._session_factory = session_factory
        self._verification_attempts = int(verification_attempts)
        self._verification_delay = float(verification_delay)
        self._session: Optional[RetailAdminSession] = None
        self._protocol_view = _ProtocolView(self)
        self._poll_timer: Optional[threading.Timer] = None
        self._poll_interval = 5.0
        self._polling = False
        self._lock = threading.RLock()
        self._mutation_tail = completed_future(None)
        self._closed = False
        self._connection_generation = 0
        # Map Weapons: (next map, weapon entries) -> [(mode, entry or None)],
        # sent just before every MISSION CYCLE (see map_weapons.py).
        self.before_cycle: Optional[Callable] = None
        self._last_poll_success: float = 0.0
        # Last quiet poll reply written to the wire log, per operation.
        self._wire_seen: dict = {}
        self._stale_watchdog_timer: Optional[threading.Timer] = None
        # Must survive several failed poll cycles. The socket timeout is 15s
        # and JO freezes 5-15s during map loads, so 20s tripped on ordinary
        # map changes and forced a needless reconnect.
        self._stale_threshold = 60.0  # seconds without poll response = dead

        self.players: list[dict[str, object]] = []
        self.missions: list[str] = []
        self.chat_messages: list[dict[str, object]] = []
        self.game_settings: dict[str, str] = {}
        self.game_state: dict[str, str] = {}
        self.available_maps_data = ""
        self.weapons: list[dict[str, object]] = []
        self._last_raw_chat_lines: tuple[str, ...] = ()
        self._last_raw_chat_own: tuple[bool, ...] = ()
        self._chat_message_id = 0
        # One chat reader for every tab (review 2026-12-15, patterns 7 + 11):
        # each line gets a checked speaker here, once, and every listener is
        # handed only the lines it has not had (see _apply_chat).
        self._chat_lock = threading.RLock()
        self._chat_queue: list = []        # new lines waiting for a fresher player list
        self._chat_server = None           # (host, port) the chat memory belongs to
        self._chat_primed = False          # False: the next window is old chat, not new
        self._players_version = 0          # +1 per player list read
        self._recent_names: dict = {}      # name -> when last on a player list
        # +1 each time the chat starts belonging to another server: memory chat
        # read before that is the old server's and is refused (verify N-S1).
        self._chat_epoch = 0
        self._chat_last_window = 0.0       # monotonic time of the last chat window
        self._chat_history: list = []      # the last CHAT_HISTORY raw lines seen, in order
        # Lines WolfRAT sent with CHAT SEND, waiting to come back in CHAT GET
        # (the server hands them back with no name in front).  A line that
        # matches one is marked "own": nothing reads it as a player's words
        # or as a command.
        self._own_chat_lock = threading.Lock()
        self._own_chat: list[tuple[str, float]] = []
        # Chat read from the server's memory (memory_feed.py, 2026-12-09).
        # While it is live the poll does not send CHAT GET and a CHAT GET
        # reply is not used: one source at a time, or lines would double.
        self._memory_chat_until = 0.0
        self._memory_chat_applied = 0.0

        self._on_players = None
        self._on_chat = None
        self._on_raw_chat = None
        self._on_gamestate = None
        self._on_missions = None
        self._on_settings = None
        self._on_available_maps = None
        self._on_weapons = None
        self._on_log = None
        self._on_disconnect_ui = None
        self._on_connect_done = None
        # Called on the connecting thread once logged in, before the first
        # player list and chat are read (Manual mode decides here).
        self.on_session_ready = None
        self._parse_warnings_seen: set[str] = set()
        # coop_guard.CoopGuard, set by the Chat Bot tab. Every swap asks it.
        self.swap_guard = None
        # For the phone page's "game server down" alert, read by the web
        # server's thread.  connect_refused: the last connect attempt found
        # nothing listening on the admin port (False again once connected).
        # disconnected_on_purpose: the admin pressed Disconnect on the PC
        # (the Server tab sets it; False again when he connects).
        self.connect_refused = False
        self.disconnected_on_purpose = False
        # The last connect failed because the server did not accept the
        # admin user name / password (or they can never work): the Server
        # tab stops auto-reconnect instead of writing them into the server's
        # admin log every 30 s for ever (review 2026-12-15, Server 8).
        self.login_rejected = False
        # What the last connect failure was, for the Server tab's plain words
        # (login_help kinds: no_listener, ip_blocked, wrong_login, ...);
        # None after a good connect.  (host, port, username, error text) too.
        self.last_failure: Optional[str] = None
        self.last_failure_info: Optional[tuple] = None
        # The admin user's rights, read once per (host, port, user) per run
        # with a word the server does not know (login_help.rights_from_usage):
        # (host, port, user) -> the rights bits WolfRAT needs that it has.
        self._rights_checked: dict = {}
        self.rights_warning: Optional[str] = None

    @property
    def proto(self) -> _ProtocolView:
        return self._protocol_view

    @property
    def is_connected(self) -> bool:
        session = self._session
        return bool(session is not None and session.connected)

    @property
    def mission_entries(self) -> tuple[MissionEntry, ...]:
        return self._snapshot_collection("missions")

    @property
    def available_mission_entries(self) -> tuple[AvailableMission, ...]:
        return self._snapshot_collection("available_missions")

    @property
    def weapon_entries(self) -> tuple[WeaponEntry, ...]:
        return self._snapshot_collection("weapons")

    @property
    def player_entries(self) -> tuple[PlayerEntry, ...]:
        return self._snapshot_collection("players")

    def _snapshot_collection(self, name: str) -> tuple:
        session = self._session
        if session is None:
            return ()
        return tuple(getattr(session.snapshot, name))

    def set_callbacks(
        self,
        on_players=None,
        on_chat=None,
        on_gamestate=None,
        on_missions=None,
        on_settings=None,
        on_available_maps=None,
        on_log=None,
        on_disconnect_ui=None,
        on_connect_done=None,
        on_weapons=None,
    ) -> None:
        self._on_players = on_players
        self._on_chat = on_chat
        self._on_gamestate = on_gamestate
        self._on_missions = on_missions
        self._on_settings = on_settings
        self._on_available_maps = on_available_maps
        self._on_log = on_log
        self._on_disconnect_ui = on_disconnect_ui
        self._on_connect_done = on_connect_done
        self._on_weapons = on_weapons
        # Parser warnings (a map title with a line break, a row skipped) go
        # to the console once each; the 3 s polls would otherwise repeat
        # them forever.  The set is cleared on every connect.
        set_parse_warning_sink(self._parse_warning)

    def _parse_warning(self, message: str) -> None:
        with self._lock:
            if message in self._parse_warnings_seen:
                return
            self._parse_warnings_seen.add(message)
        self._log(f"WARNING: {message}")

    def set_raw_chat_callback(self, callback) -> None:
        self._on_raw_chat = callback

    def connect(self, host, port=4000, username="", password=""):
        generation = self.disconnect()
        self.login_rejected = False
        self.last_failure = None
        self.last_failure_info = None
        with self._lock:
            if self._closed:
                return False, "Connection failed: server manager is closed"
        session = None
        try:
            session = self._session_factory(
                host, port, username, password
            )
            with self._lock:
                if (
                    self._closed
                    or generation != self._connection_generation
                ):
                    cancelled = True
                else:
                    self._session = session
                    cancelled = False
            if cancelled:
                session.close()
                return False, "Connection failed: server manager is closed"
            first = session.execute(AdminCommands.game_state()).result()
            if not first.accepted:
                session.close()
                with self._lock:
                    if self._session is session:
                        self._session = None
                        self._mutation_tail = completed_future(None)
                detail = first.replies[-1] if first.replies else "rejected"
                return False, f"Connection failed: {detail}"
            if not self._connection_is_current(session, generation):
                session.close()
                return False, "Connection failed: connection was cancelled"
            # From here a drop ends this session: the Server tab reconnects
            # (new session, Manual mode, polls), nothing logs in behind it.
            stay_down = getattr(session, "stay_down_after_drop", None)
            if stay_down is not None:
                stay_down()
            with self._lock:
                # Log the full picture once per connection.
                self._wire_seen.clear()
            self._chat_connected_to(host, port)
            self.connect_refused = False
            self._check_rights(session, host, port, username)
            self._apply_result(first)
            self._log(f"Connected to {host}:{port}")
            if self.on_session_ready is not None:
                try:
                    self.on_session_ready()
                except Exception as error:
                    self._log(f"Session-ready hook failed: {error}")
            if (
                self._on_connect_done
                and self._connection_is_current(session, generation)
            ):
                self._on_connect_done()
            if not self._connection_is_current(session, generation):
                session.close()
                return False, "Connection failed: connection was cancelled"
            self.refresh_all()
            self.start_polling(self._poll_interval)
            if not self._connection_is_current(session, generation):
                session.close()
                return False, "Connection failed: connection was cancelled"
            return True, f"Connected to {host}:{port}"
        except Exception as error:
            with self._lock:
                if self._session is session:
                    self._session = None
                    self._mutation_tail = completed_future(None)
            if session is not None:
                session.close()
            self.connect_refused = _connect_refused(error)
            self.last_failure = login_help.classify(error)
            self.last_failure_info = (host, port, username, str(error))
            self.login_rejected = self.last_failure in login_help.STOP_KINDS
            self._log(f"Connection failed: {error}")
            return False, f"Connection failed: {error}"

    def _check_rights(self, session, host, port, username) -> None:
        """Once per (host, port, user) per run: may this admin user do
        everything WolfRAT does?  A user with rights 3F (the old wiki's
        advice) logs in fine and then every CHAT is refused without a word.
        The answer is a USAGE line; nothing on the server changes (its admin
        log notes 'User command (name) - HELP').  Never fails the connect."""
        key = (str(host).lower(), int(port), str(username).lower())
        if key in self._rights_checked:
            bits = self._rights_checked[key]
        else:
            bits = None
            try:
                result = session.execute(AdminCommands.rights()).result(timeout=20)
                replies = tuple(getattr(result, "replies", ()) or ())
                bits = login_help.rights_from_usage(replies[-1]) if replies else None
            except Exception as error:
                self._log(f"Admin rights check skipped: {error}")
            if bits is None:
                self.rights_warning = None
                return
            self._rights_checked[key] = bits
        self.rights_warning = login_help.rights_warning(bits, username)
        if self.rights_warning:
            self._log(f"WARNING: {self.rights_warning}")

    def disconnect(self) -> int:
        """Disconnect and return the generation that invalidated prior work."""

        self.stop_polling()
        with self._lock:
            self._connection_generation += 1
            generation = self._connection_generation
            session, self._session = self._session, None
            self._mutation_tail = completed_future(None)
        if session is not None:
            session.close()
        return generation

    def close(self) -> None:
        """Permanently close this manager and invalidate pending connects."""

        with self._lock:
            self._closed = True
        self.disconnect()

    def _connection_is_current(
        self,
        session: RetailAdminSession,
        generation: int,
    ) -> bool:
        with self._lock:
            return (
                not self._closed
                and self._connection_generation == generation
                and self._session is session
            )

    def execute_raw(self, user_text: str) -> Future:
        """The sole untyped command entry point, for an explicit raw console."""

        long = self.long_map_in_raw(user_text)
        if long:
            # Round 2 N1: a typed MISSION SETNEXT n / CYCLE onto a 32+ row.
            raise ValueError("not sent: " + map_names.why(long))
        self._log(f">> RAW {_redact_raw_command(user_text)}")
        raw_chat = _re.fullmatch(
            r"\s*CHAT[ \t]+SEND[ \t]+(.+)", str(user_text or ""), _re.IGNORECASE
        )
        if raw_chat:
            self._remember_own_chat((raw_chat.group(1),))
        return self._serialize_mutation(
            lambda session: self._execute_raw_now(
                user_text, expected_session=session
            )
        )

    def _execute_raw_now(
        self,
        user_text: str,
        *,
        expected_session: RetailAdminSession,
    ) -> Future:
        with self._lock:
            session = self._require_session(expected_session)
            source = session.execute_raw(user_text)
        sanitized: Future = Future()

        def sanitize(done: Future) -> None:
            if sanitized.cancelled():
                return
            try:
                result = done.result()
                sanitized.set_result(RawResult(
                    command=_redact_raw_command(result.command),
                    replies=tuple(
                        _redact_setting_lines(reply)
                        for reply in result.replies
                    ),
                    accepted=result.accepted,
                ))
            except BaseException as error:
                sanitized.set_exception(error)

        source.add_done_callback(sanitize)
        sanitized.add_done_callback(
            lambda done: self._observe_raw_result(
                done, source_session=session
            )
        )
        return sanitized

    def _execute(
        self,
        spec: CommandSpec,
        *,
        confirm: Optional[Callable[[], Future]] = None,
        verify: Optional[Callable[[CommandResult, CommandResult], bool]] = None,
        quiet: bool = False,
        expected_session: Optional[RetailAdminSession] = None,
    ) -> Future:
        if (confirm is None) != (verify is None):
            raise ValueError(
                "confirmed mutations require an operation-specific verifier"
            )
        prefix = "__QUIET__" if quiet else ""
        # The 5 s poll commands go to the console only; their replies reach
        # the wire log when something changed (_apply_result).
        self._log(f"{prefix}>> {spec.operation.value}", to_file=not quiet)
        is_background_read = quiet and not spec.mutating
        with self._lock:
            session = self._require_session(expected_session)
            future = session.execute(
                spec,
                priority=(
                    RequestPriority.BACKGROUND
                    if is_background_read
                    else RequestPriority.INTERACTIVE
                ),
                coalesce_key=(
                    spec.operation if is_background_read else None
                ),
            )
        future.add_done_callback(
            lambda done: self._observe_result(
                done,
                quiet=quiet,
                source_session=session,
            )
        )
        if confirm is None:
            return future
        assert verify is not None

        def bound_confirmation() -> Future:
            with self._lock:
                self._require_session(session)
                return confirm()

        return self._confirm_mutation(
            future, bound_confirmation, verify
        )

    def _serialize_mutation(
        self,
        workflow_factory: Callable[[RetailAdminSession], Future],
    ) -> Future:
        """Commit one complete semantic workflow behind prior mutations."""

        observer: Future = Future()
        gate: Future = Future()
        with self._lock:
            session = self._require_session()
            predecessor = self._mutation_tail
            self._mutation_tail = gate

        def start(_previous: Future) -> None:
            try:
                with self._lock:
                    self._require_session(session)
                    workflow = workflow_factory(session)
            except BaseException as error:
                _settle_future(gate)
                _settle_future(observer, error=error)
                return

            def finish(done: Future) -> None:
                try:
                    result = done.result()
                except BaseException as error:
                    _settle_future(gate)
                    _settle_future(observer, error=error)
                else:
                    _settle_future(gate)
                    _settle_future(observer, result=result)

            workflow.add_done_callback(finish)

        predecessor.add_done_callback(start)
        return observer

    def _observe_result(
        self,
        future: Future,
        *,
        quiet: bool = False,
        source_session: Optional[RetailAdminSession] = None,
    ) -> None:
        with self._lock:
            if (
                source_session is not None
                and self._session is not source_session
            ):
                self._log(
                    "Ignored completion from a replaced retail session"
                )
                return
            try:
                result = future.result()
            except Exception as error:
                self._operation_failed(error)
                return
            self._apply_result(result, quiet=quiet)

    def _observe_raw_result(
        self,
        future: Future,
        *,
        source_session: Optional[RetailAdminSession] = None,
    ) -> None:
        with self._lock:
            if (
                source_session is not None
                and self._session is not source_session
            ):
                self._log(
                    "Ignored raw completion from a replaced retail session"
                )
                return
            try:
                result = future.result()
            except Exception as error:
                self._operation_failed(error)
                return
            # Each answer carries the command it belongs to: other tabs'
            # traffic lands between them (review 03-console 5).
            for reply in result.replies:
                text = _redact_setting_lines(reply).rstrip("\r\n")
                self._log(f"<< [{result.command}] {text}")
        if result.accepted and _raw_may_change_lists(result.command):
            # A typed console change (MISSION REMOVE 3, PLAYER KICK 5 ...)
            # shifts rows the tabs hold.  Re-read the lists now instead of
            # at the next 5 s poll, so a click right after acts on the new
            # rows (review 2026-12-15, pattern 8).
            self._refresh_after_raw_change()
        if result.accepted and not _raw_is_read(result.command):
            # 07-weapons A3: ANY changing raw command (even CMD say hello)
            # empties every list the session holds (admin_session
            # _apply_snapshot), and the 5 s poll never reads the weapon list
            # or the available maps again: Map Weapons' pre-switch step then
            # sent nothing and Save said 'connect first' until the next map.
            for refresh in (self.refresh_weapons, self.refresh_available_maps):
                try:
                    refresh(quiet=True)
                except Exception as error:
                    self._log(f"__QUIET__refresh after a console command failed: {error}")

    def _refresh_after_raw_change(self) -> None:
        for refresh in (self.refresh_missions, self.refresh_players):
            try:
                refresh(quiet=True)
            except Exception as error:      # disconnected meanwhile: the poll catches up
                self._log(f"__QUIET__refresh after a console command failed: {error}")

    def _operation_failed(self, error: Exception) -> None:
        self._log(f"Admin operation failed: {error}")
        if not self.is_connected and self._on_disconnect_ui:
            self._on_disconnect_ui()

    @staticmethod
    def _then(
        first: Future,
        next_factory: Callable[[object], Future],
    ) -> Future:
        output: Future = Future()

        def first_done(done: Future) -> None:
            try:
                first_result = done.result()
                if not _result_succeeded(first_result):
                    _settle_future(output, result=first_result)
                    return
                second = next_factory(first_result)
            except BaseException as error:
                _settle_future(output, error=error)
                return

            def second_done(followup: Future) -> None:
                try:
                    _settle_future(output, result=followup.result())
                except BaseException as error:
                    _settle_future(output, error=error)

            second.add_done_callback(second_done)

        first.add_done_callback(first_done)
        return output

    @staticmethod
    def _confirm_mutation(
        mutation: Future,
        confirm_factory: Callable[[], Future],
        verify: Callable[[CommandResult, CommandResult], bool],
    ) -> Future:
        """Confirm state while preserving the ACK and shielding the workflow."""

        output: Future = Future()

        def unverified(
            acknowledgement: CommandResult, detail: object
        ) -> CommandResult:
            message = str(detail).strip() or "confirmation failed"
            return replace(
                acknowledgement,
                verified=False,
                verification_error=f"retail confirmation failed: {message}",
            )

        def mutation_done(done: Future) -> None:
            try:
                acknowledgement = done.result()
            except BaseException as error:
                _settle_future(output, error=error)
                return
            if getattr(acknowledgement, "accepted", True) is False:
                _settle_future(output, result=acknowledgement)
                return
            try:
                confirmation = confirm_factory()
            except BaseException as error:
                _settle_future(
                    output,
                    result=unverified(acknowledgement, error),
                )
                return

            def confirmation_done(followup: Future) -> None:
                try:
                    confirmed = followup.result()
                    if getattr(confirmed, "accepted", True) is False:
                        detail = (
                            confirmed.replies[-1]
                            if confirmed.replies
                            else f"{confirmed.operation.value} was rejected"
                        )
                        result = unverified(acknowledgement, detail)
                    else:
                        verified = bool(verify(acknowledgement, confirmed))
                        result = replace(
                            acknowledgement,
                            verified=verified,
                            verification_error=(
                                None
                                if verified
                                else "retail readback did not confirm the requested effect"
                            ),
                        )
                    _settle_future(output, result=result)
                except BaseException as error:
                    _settle_future(
                        output,
                        result=unverified(acknowledgement, error),
                    )

            confirmation.add_done_callback(confirmation_done)

        mutation.add_done_callback(mutation_done)
        return output

    @staticmethod
    def _verify_acknowledgement(
        mutation: Future,
        verify: Callable[[CommandResult], bool],
    ) -> Future:
        """Mark command-specific ACKs without inventing a state readback."""

        output: Future = Future()

        def mutation_done(done: Future) -> None:
            try:
                acknowledgement = done.result()
                if getattr(acknowledgement, "accepted", True) is False:
                    result = acknowledgement
                else:
                    verified = bool(verify(acknowledgement))
                    result = replace(
                        acknowledgement,
                        verified=verified,
                        verification_error=(
                            None
                            if verified
                            else "retail reply was not the command-specific acknowledgement"
                        ),
                    )
                _settle_future(output, result=result)
            except BaseException as error:
                _settle_future(output, error=error)

        mutation.add_done_callback(mutation_done)
        return output

    @classmethod
    def _sequence(cls, factories: Iterable[Callable[[], Future]]) -> Future:
        chain = completed_future(None)
        for factory in factories:
            chain = cls._then(chain, lambda _result, make=factory: make())
        return chain

    # ---- canonical reads -------------------------------------------------

    def refresh_game_state(self, quiet=False) -> Future:
        return self._execute(AdminCommands.game_state(), quiet=quiet)

    def refresh_settings(self, quiet=False) -> Future:
        return self._execute(AdminCommands.game_settings(), quiet=quiet)

    def refresh_players(self, quiet=False) -> Future:
        return self._execute(AdminCommands.players(), quiet=quiet)

    def refresh_missions(self, quiet=False) -> Future:
        return self._execute(AdminCommands.missions(), quiet=quiet)

    def refresh_available_maps(self, quiet=False) -> Future:
        return self._execute(AdminCommands.available_missions(), quiet=quiet)

    def refresh_weapons(self, quiet=False) -> Future:
        return self._execute(AdminCommands.weapons(), quiet=quiet)

    def refresh_chat(self, quiet=False) -> Future:
        return self._execute(AdminCommands.chat(), quiet=quiet)

    def refresh_all(self) -> tuple[Future, ...]:
        return (
            self.refresh_game_state(quiet=True),
            self.refresh_players(quiet=True),
            self.refresh_missions(quiet=True),
            self.refresh_available_maps(quiet=True),
            self.refresh_settings(quiet=True),
            self.refresh_chat(quiet=True),
            self.refresh_weapons(quiet=True),
        )

    # ---- settings/chat ---------------------------------------------------

    def set_setting(self, key, value) -> Future:
        spec = AdminCommands.set_setting(key, value)
        parts = spec.text.split(" ", 2)
        canonical = parts[1]
        expected = parts[2] if len(parts) == 3 else ""
        return self._serialize_mutation(
            lambda session: self._execute(
                spec,
                confirm=self.refresh_settings,
                verify=lambda ack, readback: (
                    _ack_is(ack, "OK - Setting Changed.")
                    and _setting_matches(
                        canonical, expected, readback.value
                    )
                ),
                expected_session=session,
            )
        )

    def send_chat(self, message, quiet=False) -> Future:
        chunks = _split_chat_message(message)
        if extended_chat():
            # Regression guard (review 2026-12-15 pattern 3): WolfRAT's own lines go
            # through app.say_public and carry a colour; a white one shows up here.
            # Every piece of a split line, not only the first (verify C2).
            for chunk in chunks:
                if not _CHAT_TAG_RE.search(chunk):
                    wire_log(f"[WHITE] a chat line went out with no colour code: {chunk[:80]}")
                    break
        self._remember_own_chat(chunks)
        return self._serialize_mutation(
            lambda session: self._send_chat_chunks(
                chunks,
                quiet=quiet,
                session=session,
            )
        )

    def _send_chat_chunks(
        self,
        chunks: Iterable[str],
        *,
        quiet: bool,
        session: RetailAdminSession,
    ) -> Future:
        return self._sequence(
            lambda chunk=chunk: self._send_chat_chunk(
                chunk,
                quiet=quiet,
                expected_session=session,
            )
            for chunk in chunks
        )

    def _send_chat_chunk(
        self,
        message: str,
        *,
        quiet: bool,
        expected_session: RetailAdminSession,
    ) -> Future:
        return self._verify_acknowledgement(
            self._execute(
                AdminCommands.send_chat(message),
                quiet=quiet,
                expected_session=expected_session,
            ),
            lambda ack: _ack_is(ack, "OK - Chat sent."),
        )

    def announce(self, message: str) -> Future:
        return self.send_chat(message)

    def _say_tone(self, text: str, tone) -> Future:
        """A WolfRAT line from inside the server manager (Balance Teams, Mix):
        through the chat helper when it is loaded (coloured on any server, as
        app.say_public does), else admin CHAT SEND (review-1215 verify C5).
        The line describes an action that was already allowed, so it is never
        held for Manual mode."""
        line = chat_out.coloured(text, tone)
        try:
            sent = chat_out.route.to_everyone(line)
        except Exception:
            sent = None
        if sent is not None:
            wire_log(f"[CHAT] {text[:60]} (helper, everyone): {sent}")
            return completed_future(CommandResult(
                operation=AdminOperation.CHAT_SEND, replies=("sent by the chat helper",),
                accepted=True, verified=True))
        return self.send_chat(chat_out.for_admin(line, extended_chat()))

    def warn_player(self, player_id, message="You have been warned!") -> Future:
        player_target = self._resolve_player(player_id)
        chunks = _split_chat_message(_tone_line(
            f"WARNING to {player_target.name}: {message}", chat_out.WARN
        ))

        def workflow(session: RetailAdminSession) -> Future:
            self._resolve_current_player(player_target)
            return self._send_chat_chunks(
                chunks,
                quiet=False,
                session=session,
            )

        return self._serialize_mutation(workflow)

    # ---- player operations ----------------------------------------------

    def punt_player(self, player_id, message="") -> Future:
        target = self._resolve_player(player_id)

        def workflow(session: RetailAdminSession) -> Future:
            player = self._resolve_current_player(target)

            def predicate(readback):
                return _player_by_id(
                    readback.value, player.server_id
                ) is None

            return self._execute(
                AdminCommands.punt(player),
                confirm=lambda: self._eventual_confirmation(
                    self.refresh_players, predicate
                ),
                verify=lambda ack, readback: (
                    _ack_is(ack, "OK - Player punted.")
                    and predicate(readback)
                ),
                expected_session=session,
            )

        return self._serialize_mutation(workflow)

    def ban_player(self, player_id, message="") -> Future:
        target = self._resolve_player(player_id)

        def workflow(session: RetailAdminSession) -> Future:
            player = self._resolve_current_player(target)

            def predicate(readback):
                return _player_by_id(
                    readback.value, player.server_id
                ) is None

            return self._execute(
                AdminCommands.ban(player),
                confirm=lambda: self._eventual_confirmation(
                    self.refresh_players, predicate
                ),
                verify=lambda ack, readback: (
                    _terminal_ack_is(ack, "OK - Player Banned.")
                    and predicate(readback)
                ),
                expected_session=session,
            )

        return self._serialize_mutation(workflow)

    def kill_player(self, player_id) -> Future:
        target = self._resolve_player(player_id)
        return self._serialize_mutation(
            lambda session: self._kill_player_now(target, session)
        )

    def _kill_player_now(
        self,
        target: PlayerEntry,
        session: RetailAdminSession,
    ) -> Future:
        player = self._resolve_current_player(target)

        def predicate(readback):
            return _kill_readback_matches(player, readback.value)

        return self._execute(
            AdminCommands.kill(player),
            confirm=lambda: self._eventual_confirmation(
                self.refresh_players, predicate
            ),
            verify=lambda ack, readback: (
                _ack_is(ack, "OK - Player Killed.")
                and predicate(readback)
            ),
            expected_session=session,
        )

    def swap_player(self, player_id, *, allow_coop: bool = False) -> Future:
        target = self._resolve_player(player_id)
        return self._serialize_mutation(
            lambda session: self._swap_player_now(
                target, session, allow_coop=allow_coop
            )
        )

    def swaps_blocked(self) -> bool:
        """True on a co-op map while co-op protection is on."""
        guard = self.swap_guard
        return bool(guard is not None and guard.blocks_swaps())

    def _swap_player_now(
        self,
        target: PlayerEntry,
        session: RetailAdminSession,
        *,
        allow_coop: bool = False,
    ) -> Future:
        if self.swap_guard is not None:
            self.swap_guard.check(allow_coop)
        player = self._resolve_current_player(target)
        if player.team != target.team:
            raise ValueError(
                f"player {target.server_id} team changed while its "
                "swap was queued"
            )
        return self._execute(
            AdminCommands.swap_team(player),
            confirm=self.refresh_players,
            verify=lambda ack, readback: (
                _ack_is(ack, "OK - Player Swapped.")
                and (
                    (current := _player_by_id(
                        readback.value, player.server_id
                    ))
                    is not None
                    and current.team != player.team
                )
            ),
            expected_session=session,
        )

    def zero_player(self, player_id) -> Future:
        target = self._resolve_player(player_id)

        def workflow(session: RetailAdminSession) -> Future:
            player = self._resolve_current_player(target)
            return self._execute(
                AdminCommands.zero_score(player),
                confirm=self.refresh_players,
                verify=lambda ack, readback: (
                    _ack_is(ack, "OK - Player Zeroed.")
                    and _zero_readback_matches(
                        player.server_id, readback.value
                    )
                ),
                expected_session=session,
            )

        return self._serialize_mutation(workflow)

    def _eventual_confirmation(
        self,
        refresh_factory: Callable[[], Future],
        predicate: Callable[[CommandResult], bool],
    ) -> Future:
        """Retry an asynchronous retail effect without blocking its worker."""

        output: Future = Future()
        with self._lock:
            session = self._require_session()

        def attempt(remaining: int) -> None:
            try:
                with self._lock:
                    self._require_session(session)
                    refresh = refresh_factory()
            except BaseException as error:
                _settle_future(output, error=error)
                return

            def refreshed(done: Future) -> None:
                try:
                    result = done.result()
                    if getattr(result, "accepted", False) is False:
                        _settle_future(output, result=result)
                        return
                    complete = (
                        predicate(result)
                    )
                    if complete or remaining <= 1:
                        _settle_future(output, result=result)
                        return
                    if self._verification_delay:
                        timer = threading.Timer(
                            self._verification_delay,
                            lambda: attempt(remaining - 1),
                        )
                        timer.daemon = True
                        timer.start()
                    else:
                        attempt(remaining - 1)
                except BaseException as error:
                    _settle_future(output, error=error)

            refresh.add_done_callback(refreshed)

        attempt(self._verification_attempts)
        return output

    def swap_and_kill(self, player_id, name="", *, allow_coop: bool = False) -> Future:
        target = self._resolve_player(player_id)
        return self._serialize_mutation(
            lambda session: self._move_player_now(
                target, session, allow_coop=allow_coop
            )
        )

    def _move_player_now(
        self,
        target: PlayerEntry,
        session: RetailAdminSession,
        *,
        allow_coop: bool = False,
    ) -> Future:
        # Kill on the old team first, then swap. JO blames every death on
        # the victim's last attacker (entity +0x178). Its own team change
        # clears that before killing; PLAYER SWAPTEAM does not, so
        # swap-then-kill left the victim on their last attacker's team and
        # the server logged a team kill for the shooter - past
        # MaxFriendlyKills it punted them (Mix Teams kicked players).
        if self.swap_guard is not None:
            self.swap_guard.check(allow_coop)
        player = self._rebind_owned_player(
            target, session, expected_team=target.team
        )
        return self._then(
            self._kill_player_now(player, session),
            lambda _result: self._swap_player_now(
                self._rebind_owned_player(
                    player, session, expected_team=player.team
                ),
                session,
                allow_coop=allow_coop,
            ),
        )

    def _move_players_now(
        self,
        targets: Iterable[PlayerEntry],
        session: RetailAdminSession,
        expected_roster: Iterable[PlayerEntry],
    ) -> Future:
        for expected in expected_roster:
            try:
                current = self._resolve_current_player(expected)
            except ValueError as error:
                raise ValueError(
                    f"team plan is stale: {error}"
                ) from error
            if current.team != expected.team:
                raise ValueError(
                    "team plan is stale because "
                    f"{expected.name} changed teams"
                )
        return self._sequence(
            lambda target=target: self._move_player_now(
                self._rebind_owned_player(
                    target,
                    session,
                    expected_team=target.team,
                ),
                session,
            )
            for target in targets
        )

    def _rebind_owned_player(
        self,
        target: PlayerEntry,
        session: RetailAdminSession,
        *,
        expected_team: Optional[int] = None,
    ) -> PlayerEntry:
        """Adopt readback identity only inside an already-owned workflow."""

        with self._lock:
            self._require_session(session)
            current = next(
                (
                    item
                    for item in self.player_entries
                    if item.server_id == target.server_id
                ),
                None,
            )
            if current is None:
                raise ValueError(
                    f"player id {target.server_id} disappeared during "
                    "the committed workflow"
                )
            if current.name != target.name:
                raise ValueError(
                    f"player id {target.server_id} changed from "
                    f"{target.name!r} to {current.name!r} during "
                    "the committed workflow"
                )
            if (
                expected_team is not None
                and current.team != expected_team
            ):
                raise ValueError(
                    f"player {target.name} changed teams during "
                    "the committed workflow"
                )
            return current

    def _resolve_player(self, value) -> PlayerEntry:
        if isinstance(value, PlayerEntry):
            current = next(
                (
                    item
                    for item in self.player_entries
                    if item.server_id == value.server_id
                ),
                None,
            )
            if current is None:
                raise ValueError(
                    f"player id {value.server_id} is not in the "
                    "current snapshot"
                )
            if current.name != value.name:
                raise ValueError(
                    f"player id {value.server_id} changed from "
                    f"{value.name!r} to {current.name!r}"
                )
            target = value
        else:
            try:
                player_id = int(value)
            except (TypeError, ValueError) as error:
                raise ValueError("player target must be a numeric retail id") from error
            target = next(
                (item for item in self.player_entries if item.server_id == player_id),
                None,
            )
        if target is None:
            raise ValueError(f"player id {value!r} is not in the current snapshot")
        if target.server_id == 0:
            raise ValueError("player id 0 is the host and cannot be targeted")
        return target

    def _resolve_current_player(
        self, target: PlayerEntry
    ) -> PlayerEntry:
        current = next(
            (
                item
                for item in self.player_entries
                if item.server_id == target.server_id
            ),
            None,
        )
        if current is None:
            raise ValueError(
                f"player id {target.server_id} is missing"
            )
        if current.name != target.name:
            raise ValueError(
                f"player id {target.server_id} changed from "
                f"{target.name!r} to {current.name!r}"
            )
        return current

    # ---- mission operations ---------------------------------------------

    def add_mission(
        self,
        filename,
        *,
        auto_switch_sides=None,
        insert_at=None,
        one_shot=False,
    ) -> Future:
        target = self._resolve_available_mission(filename)
        AdminCommands.add_mission(
            target,
            auto_switch_sides=auto_switch_sides,
            insert_at=insert_at,
            one_shot=one_shot,
        )
        return self._serialize_mutation(
            lambda session: self._add_mission_now(
                target,
                auto_switch_sides=auto_switch_sides,
                insert_at=insert_at,
                one_shot=one_shot,
                session=session,
            )
        )

    def _add_mission_now(
        self,
        target: AvailableMission,
        *,
        auto_switch_sides,
        insert_at,
        one_shot: bool,
        session: RetailAdminSession,
    ) -> Future:
        mission = self._resolve_current_available_mission(target)
        before = tuple(self.mission_entries)
        expected_index = (
            int(insert_at)
            if insert_at is not None
            else max(
                (item.queue_index for item in before),
                default=-1,
            ) + 1
        )
        expected_double_time = (
            bool(auto_switch_sides)
            if auto_switch_sides is not None or insert_at is not None
            else None
        )
        # Retail's append clears x2 again on an objective (0x20000) or
        # non-team (no 0x10000) map: MissionRotation_Append @0x5019D0,
        # @0x501aa8..0x501ac1 (OpenNova novaworld-net-re.md 5.70.1). The map
        # IS added, so an appended x2 that reads back x1 is a success told in
        # the log, not a refusal (it used to read "Skipped ... not verified").
        # An insert (InsertEntryAtIndex) never clears it, so stays strict.
        x2_may_drop = expected_double_time is True and insert_at is None

        def verify(ack, readback) -> bool:
            if not _ack_is(ack, "OK - Entry Added"):
                return False

            def added(double_time):
                return _mission_add_readback_matches(
                    before,
                    readback.value,
                    mission.filename,
                    expected_index=expected_index,
                    expected_one_shot=bool(one_shot),
                    expected_double_time=double_time,
                )

            if added(expected_double_time):
                return True
            if x2_may_drop and added(False):
                self._log(
                    f"[MISSIONS] {mission.filename} added as x1: the server "
                    "does not allow x2 on this kind of map (Deathmatch, "
                    "King of the Hill, co-op objective)"
                )
                return True
            return False

        return self._execute(
            AdminCommands.add_mission(
                mission,
                auto_switch_sides=auto_switch_sides,
                insert_at=insert_at,
                one_shot=one_shot,
            ),
            confirm=self.refresh_missions,
            verify=verify,
            expected_session=session,
        )

    def remove_mission(self, index_or_entry) -> Future:
        target = self._resolve_mission(index_or_entry)

        def workflow(session: RetailAdminSession) -> Future:
            mission = self._resolve_current_mission(target)
            before = tuple(self.mission_entries)
            return self._execute(
                AdminCommands.remove_mission(mission),
                confirm=self.refresh_missions,
                verify=lambda ack, readback: (
                    _ack_is(ack, "OK - Mission Removed.")
                    and len(readback.value) == len(before) - 1
                    and sum(
                        item.filename.casefold()
                        == mission.filename.casefold()
                        for item in readback.value
                    )
                    == sum(
                        item.filename.casefold()
                        == mission.filename.casefold()
                        for item in before
                    ) - 1
                ),
                expected_session=session,
            )

        return self._serialize_mutation(workflow)

    def set_mission_side_switch(self, index_or_entry, switch_sides) -> Future:
        """Change a queued map between x1 and x2 (swap sides) in place.

        Retail keeps the side-switch flag (LIST's ``(2x)``) on the CATALOG
        row, not on the queue entry (OpenNova novaworld-net-re.md 5.70.2,
        ``HostDialog_SelectedMissionsTableEvent @0x557FB0``), and the only
        admin verb that writes it is ``MISSION ADD <file> <0|1>``
        (``CAdminServer_HandleMissionAdd @0x403D90``). So: append one copy
        with the new flag, then remove that copy again (the last index).
        Append never moves existing entries or the cursor, and removing the
        last entry steps no cursor (``MissionList_RemoveEntry @0x4FC6C0``),
        so the queue order is untouched. Append's regrow can drop a pending
        SETNEXT (``MissionRotation_Append @0x5019D0``); it is set again.
        Every queue entry of the same map shares the flag.
        """
        target = self._resolve_mission(index_or_entry)
        switch_sides = bool(switch_sides)
        available = self._resolve_available_mission(target.filename)
        AdminCommands.add_mission(available, auto_switch_sides=switch_sides)

        def workflow(session: RetailAdminSession) -> Future:
            mission = self._resolve_current_mission(target)
            before = tuple(self.mission_entries)
            pending_next = next(
                (item for item in before if item.is_next), None
            )
            output: Future = Future()

            def fail(error: BaseException) -> None:
                _settle_future(output, error=error)

            def restore_next(remove_result) -> None:
                if pending_next is None:
                    _settle_future(output, result=remove_result)
                    return
                try:
                    reread = self.refresh_missions(quiet=True)
                except BaseException as error:  # noqa: BLE001
                    fail(error)
                    return

                def reread_done(done: Future) -> None:
                    try:
                        entries = tuple(done.result().value or ())
                        still_next = any(
                            item.is_next
                            and item.queue_index == pending_next.queue_index
                            for item in entries
                        )
                        if still_next:
                            _settle_future(output, result=remove_result)
                            return
                        self._log(
                            "[MISSIONS] the queued next map was dropped by "
                            "the server; setting it again"
                        )
                        again = self._set_next_mission_now(
                            pending_next, session
                        )
                        again.add_done_callback(
                            lambda _d: _settle_future(
                                output, result=remove_result
                            )
                        )
                    except BaseException as error:  # noqa: BLE001
                        fail(error)

                reread.add_done_callback(reread_done)

            def added(add_done: Future) -> None:
                try:
                    add_result = add_done.result()
                    reread = self.refresh_missions(quiet=True)
                except BaseException as error:  # noqa: BLE001
                    fail(error)
                    return

                def check(done: Future) -> None:
                    try:
                        entries = tuple(done.result().value or ())
                        if len(entries) != len(before) + 1:
                            _settle_future(output, result=add_result)
                            return
                        last = max(entries, key=lambda item: item.queue_index)
                        if (
                            last.filename.casefold()
                            != mission.filename.casefold()
                        ):
                            raise ValueError(
                                "the copy added to change x1/x2 is not the "
                                "last map in the queue; not removing anything"
                            )
                        if last.double_time is not switch_sides:
                            self._log(
                                f"[MISSIONS] the server kept "
                                f"{mission.filename} at "
                                f"{'x2' if last.double_time else 'x1'} "
                                "(retail clears x2 on objective and "
                                "non-team maps)"
                            )
                        removing = self._execute(
                            AdminCommands.remove_mission(last),
                            confirm=self.refresh_missions,
                            verify=lambda ack, readback: (
                                _ack_is(ack, "OK - Mission Removed.")
                                and len(readback.value) == len(before)
                            ),
                            expected_session=session,
                        )

                        def removed(remove_done: Future) -> None:
                            try:
                                restore_next(remove_done.result())
                            except BaseException as error:  # noqa: BLE001
                                fail(error)

                        removing.add_done_callback(removed)
                    except BaseException as error:  # noqa: BLE001
                        fail(error)

                reread.add_done_callback(check)

            try:
                adding = self._execute(
                    AdminCommands.add_mission(
                        self._resolve_current_available_mission(available),
                        auto_switch_sides=switch_sides,
                    ),
                    expected_session=session,
                )
            except BaseException as error:  # noqa: BLE001
                fail(error)
                return output
            adding.add_done_callback(added)
            return output

        return self._serialize_mutation(workflow)

    def clear_missions(self) -> Future:
        return self._serialize_mutation(
            lambda session: self._execute(
                AdminCommands.clear_missions(),
                confirm=self.refresh_missions,
                verify=lambda ack, readback: (
                    _ack_is(ack, "OK - Mission list reset.")
                    and not readback.value
                ),
                expected_session=session,
            )
        )

    def set_next_mission(
        self, index_or_entry, *, add_if_missing=False
    ) -> Future:
        try:
            target = self._resolve_mission(index_or_entry)
        except _MissionNotFoundError:
            if not add_if_missing or not isinstance(index_or_entry, str):
                raise
            available = self._resolve_available_mission(index_or_entry)
            AdminCommands.add_mission(
                available, auto_switch_sides=False
            )
            return self._serialize_mutation(
                lambda session: self._then(
                    self._add_mission_now(
                        available,
                        auto_switch_sides=False,
                        insert_at=None,
                        one_shot=False,
                        session=session,
                    ),
                    lambda _result: self._set_next_mission_now(
                        self._resolve_mission(index_or_entry),
                        session,
                    ),
                )
            )

        if map_names.too_long(target.filename):   # 31-char check before queueing
            raise ValueError(map_names.why(target.filename))
        return self._serialize_mutation(
            lambda session: self._set_next_mission_now(
                target, session
            )
        )

    def _set_next_mission_now(
        self,
        target: MissionEntry,
        session: RetailAdminSession,
    ) -> Future:
        mission = self._resolve_current_mission(target)
        return self._execute(
            AdminCommands.set_next_mission(mission),
            confirm=self.refresh_missions,
            # Round 2 (verifier's unowned note): the OK alone proves nothing.
            # SETNEXT only moves the rotation's next-index
            # (MissionList_SetAltCursor @Kong.c L242161, rotation +4) and an
            # index it can't use is ignored with the same 'OK - Next Mission
            # Set.' (L40567-40571). MISSION LIST prints <NEXT MISSION> on the
            # row at that index (L38649-38652), so the read-back must show it.
            verify=lambda ack, readback: (
                _ack_is(ack, "OK - Next Mission Set.")
                and _setnext_readback_matches(readback, mission)
            ),
            expected_session=session,
        )

    def cycle_mission(self) -> Future:
        # The retail server deliberately lingers for 620 ticks after accepting
        # CYCLE, and a single-map queue can remain identical. Its specific ACK
        # is emitted only after the action call, so it is the reliable proof.
        self._refuse_long_next()
        return self._serialize_mutation(
            self._cycle_mission_now
        )

    def _refuse_long_next(self, next_name: Optional[str] = None) -> None:
        """Round 2 N1 (Dale: 'anything that sets a map'): a plain MISSION
        CYCLE (!next, a passed skip vote, the Console) loads the NEXT row.
        When that row's file name is over 31 characters (a game.cfg row) the
        server crashes as it loads, so the cycle is refused with the reason.
        WolfRAT does not skip to another row by itself: that would change
        the owner's rotation without him knowing. Unknown next map: allowed."""
        name = next_name or self._next_mission_filename()
        if name and map_names.too_long(name):
            raise ValueError("the next map would crash the server: " + map_names.why(name))

    def long_map_in_raw(self, user_text: str) -> Optional[str]:
        """The too-long map file a typed console command would load or queue
        (MISSION ADD name, MISSION SETNEXT n, MISSION CYCLE), else None."""
        words = str(user_text or "").split()
        if len(words) < 2 or words[0].upper() != "MISSION":
            return None
        verb = words[1].upper()
        if verb == "ADD" and len(words) >= 3:
            name = words[2]
        elif verb == "SETNEXT" and len(words) >= 3 and words[2].isdigit():
            index = int(words[2])
            name = next((m.filename for m in self.mission_entries or ()
                         if m.queue_index == index), None)
        elif verb == "CYCLE":
            name = self._next_mission_filename()
        else:
            return None
        return name if name and map_names.too_long(name) else None

    def _cycle_mission_now(
        self, session: RetailAdminSession, next_name: Optional[str] = None
    ) -> Future:
        steps = self._before_cycle_steps(next_name)

        def cycle() -> Future:
            return self._verify_acknowledgement(
                self._execute(
                    AdminCommands.cycle_mission(),
                    expected_session=session,
                ),
                lambda ack: _ack_is(ack, "OK - Server is cycling..."),
            )

        return self._steps_then(session, steps, cycle)

    def _next_mission_filename(self) -> Optional[str]:
        # One rule with Map Weapons' own (07-weapons A2): the NEXT row, else
        # the same map on an x2 first half (the server replays it), else the
        # row after the playing one; several rows marked playing = unknown.
        from .map_weapons import next_from_entries
        return next_from_entries(self.mission_entries or ())

    def _before_cycle_steps(self, next_name: Optional[str]) -> list:
        """``before_cycle(next map, weapon entries)`` -> [(mode, entry or None)]:
        Map Weapons' next-map weapons, sent just before MISSION CYCLE so
        players load in with them (a weapon menu is fixed at load)."""
        hook = self.before_cycle
        if hook is None:
            return []
        try:
            name = next_name or self._next_mission_filename()
            return list(hook(name, list(self.weapon_entries or ())) or ())
        except Exception as error:  # noqa: BLE001 - never block a map switch
            self._log(f"[MAP WEAPONS] could not prepare the next map: {error}")
            return []

    def _steps_then(
        self,
        session: RetailAdminSession,
        steps: list,
        final: Callable[[], Future],
    ) -> Future:
        """Send each weapon step in turn (a failed one is logged and skipped:
        the after-load apply checks again), then ``final()``."""
        output: Future = Future()
        failed: list = []

        def run(index: int) -> None:
            if index >= len(steps):
                if steps:
                    # 07-weapons A11: say what really happened to the steps.
                    if failed:
                        self._log(f"[MAP WEAPONS] before the switch: {len(steps) - len(failed)} of "
                                  f"{len(steps)} set, {len(failed)} failed ({failed[0]}); the "
                                  "after-load check tries again")
                    else:
                        self._log(f"[MAP WEAPONS] before the switch: {len(steps)} of {len(steps)} set")
                try:
                    last = final()
                except BaseException as error:
                    _settle_future(output, error=error)
                    return

                def done(finished: Future) -> None:
                    try:
                        _settle_future(output, result=finished.result())
                    except BaseException as error:
                        _settle_future(output, error=error)

                last.add_done_callback(done)
                return
            mode, entry = steps[index]
            try:
                spec = (AdminCommands.set_all_weapons(mode) if entry is None
                        else AdminCommands.set_weapon(entry, mode))
                pending = self._execute(spec, expected_session=session)
            except BaseException as error:  # noqa: BLE001
                self._log(f"[MAP WEAPONS] before the switch: {error}")
                failed.append(str(error))
                run(index + 1)
                return

            def step_done(finished: Future) -> None:
                try:
                    if getattr(finished.result(), "accepted", True) is False:
                        failed.append("refused by the server")
                except BaseException as error:  # noqa: BLE001
                    failed.append(str(error) or type(error).__name__)
                run(index + 1)

            pending.add_done_callback(step_done)

        run(0)
        return output

    def next_map(self) -> Future:
        return self.cycle_mission()

    def switch_mission(
        self, index_or_entry, *, add_if_missing=False
    ) -> Future:
        try:
            target = self._resolve_mission(index_or_entry)
            next_name = target.filename
            if map_names.too_long(target.filename):   # 31-char check before queueing
                raise ValueError(map_names.why(target.filename))
        except _MissionNotFoundError:
            if not add_if_missing or not isinstance(index_or_entry, str):
                raise
            available = self._resolve_available_mission(index_or_entry)
            next_name = available.filename
            AdminCommands.add_mission(
                available, auto_switch_sides=False
            )

            def prepare(session: RetailAdminSession) -> Future:
                return self._then(
                    self._add_mission_now(
                        available,
                        auto_switch_sides=False,
                        insert_at=None,
                        one_shot=False,
                        session=session,
                    ),
                    lambda _result: self._set_next_mission_now(
                        self._resolve_mission(index_or_entry),
                        session,
                    ),
                )
        else:
            def prepare(session: RetailAdminSession) -> Future:
                return self._set_next_mission_now(target, session)

        return self._serialize_mutation(
            lambda session: self._then(
                prepare(session),
                lambda _result: self._cycle_mission_now(session, next_name),
            )
        )

    def _resolve_mission(self, value) -> MissionEntry:
        if isinstance(value, MissionEntry):
            return self._resolve_current_mission(value)
        if isinstance(value, str) and not value.strip().isdigit():
            filename = value.casefold()
            matches = [
                item
                for item in self.mission_entries
                if item.filename.casefold() == filename
            ]
            if not matches:
                raise _MissionNotFoundError(
                    f"mission {value!r} is not in the current queue snapshot"
                )
            if len(matches) > 1:
                raise ValueError(
                    f"mission filename {value!r} is ambiguous in the "
                    "current queue; use a MissionEntry or queue index"
                )
            return matches[0]
        try:
            index = int(value)
        except (TypeError, ValueError) as error:
            raise ValueError("mission target must be a retail queue index") from error
        mission = next(
            (item for item in self.mission_entries if item.queue_index == index),
            None,
        )
        if mission is None:
            raise _MissionNotFoundError(
                f"mission queue index {index} is not in the current snapshot"
            )
        return mission

    def _resolve_current_mission(
        self, target: MissionEntry
    ) -> MissionEntry:
        current = next(
            (
                item
                for item in self.mission_entries
                if item.queue_index == target.queue_index
            ),
            None,
        )
        if current is None:
            raise ValueError(
                f"mission queue target {target.queue_index} is missing"
            )
        if current.filename.casefold() != target.filename.casefold():
            raise ValueError(
                f"mission queue target {target.queue_index} changed from "
                f"{target.filename!r} to {current.filename!r}"
            )
        return current

    def _resolve_available_mission(self, value) -> AvailableMission:
        if isinstance(value, AvailableMission):
            return self._resolve_current_available_mission(value)
        filename = str(value).casefold()
        mission = next(
            (
                item
                for item in self.available_mission_entries
                if item.filename.casefold() == filename
            ),
            None,
        )
        if mission is None:
            raise ValueError(
                f"mission {value!r} is not in MISSION AVAILABLE snapshot"
            )
        return mission

    def _resolve_current_available_mission(
        self, target: AvailableMission
    ) -> AvailableMission:
        current = next(
            (
                item
                for item in self.available_mission_entries
                if item.catalog_index == target.catalog_index
            ),
            None,
        )
        if current is None:
            raise ValueError(
                f"available mission {target.catalog_index} is missing"
            )
        if current.filename.casefold() != target.filename.casefold():
            raise ValueError(
                f"available mission {target.catalog_index} changed from "
                f"{target.filename!r} to {current.filename!r}"
            )
        return current

    # ---- weapon operations ----------------------------------------------

    def set_weapon(self, id_or_entry, mode) -> Future:
        target = self._resolve_weapon(id_or_entry)
        expected_mode = _weapon_mode(mode)

        def workflow(session: RetailAdminSession) -> Future:
            weapon = self._resolve_current_weapon(target)
            return self._execute(
                AdminCommands.set_weapon(weapon, expected_mode),
                confirm=self.refresh_weapons,
                verify=lambda ack, readback: (
                    _ack_is(ack, "OK - Weapon availbility changed.")
                    and (
                        (current := _weapon_by_id(
                            readback.value, weapon.admdef_id
                        ))
                        is not None
                        and current.mode is expected_mode
                    )
                ),
                expected_session=session,
            )

        return self._serialize_mutation(workflow)

    def set_all_weapons(self, mode) -> Future:
        expected_mode = _weapon_mode(mode)
        return self._serialize_mutation(
            lambda session: self._execute(
                AdminCommands.set_all_weapons(expected_mode),
                confirm=self.refresh_weapons,
                verify=lambda ack, readback: (
                    _ack_is(
                        ack,
                        "OK - All weapons availbility changed.",
                    )
                    and bool(readback.value)
                    and all(
                        weapon.mode is expected_mode
                        for weapon in readback.value
                    )
                ),
                expected_session=session,
            )
        )

    def _resolve_weapon(self, value) -> WeaponEntry:
        if isinstance(value, WeaponEntry):
            return self._resolve_current_weapon(value)
        try:
            admdef_id = int(value)
        except (TypeError, ValueError) as error:
            raise ValueError("weapon target must be a retail AdmDef id") from error
        weapon = next(
            (item for item in self.weapon_entries if item.admdef_id == admdef_id),
            None,
        )
        if weapon is None:
            raise ValueError(
                f"weapon AdmDef id {admdef_id} is not in the current snapshot"
            )
        return weapon

    def _resolve_current_weapon(
        self, target: WeaponEntry
    ) -> WeaponEntry:
        current = _weapon_by_id(self.weapon_entries, target.admdef_id)
        if current is None:
            raise ValueError(
                f"weapon AdmDef id {target.admdef_id} is missing"
            )
        if current.name != target.name:
            raise ValueError(
                f"weapon AdmDef id {target.admdef_id} changed from "
                f"{target.name!r} to {current.name!r}"
            )
        return current

    # ---- CMD operations (retail exposes acceptance, not command output) --

    def set_time_of_day(self, hhmm) -> Future:
        spec = AdminCommands.tod(str(hhmm))
        return self._serialize_mutation(
            lambda session: self._execute(
                spec, expected_session=session
            )
        )

    def set_time_rate(self, minutes) -> Future:
        spec = AdminCommands.tod_rate(minutes)
        return self._serialize_mutation(
            lambda session: self._execute(
                spec, expected_session=session
            )
        )

    # ---- team workflows --------------------------------------------------

    @staticmethod
    def _completed_team_workflow(message: str) -> TeamWorkflow:
        return TeamWorkflow(
            (message,),
            completed_future(
                CommandResult(
                    AdminOperation.PLAYER_SWAPTEAM,
                    (message,),
                    True,
                    verified=True,
                )
            ),
        )

    # A four-team game (kong.c 243910-243914: TDM, TKOTH and Flagball with the team count
    # set to 4): the admin swap only flips between teams 1 and 2 (kong.c 39047-39048).
    FOUR_TEAM_REFUSAL = ("This game has more than two teams - WolfRAT only balances "
                         "Joint Ops and Rebels")

    def _four_teams(self) -> bool:
        return any(player.team in (3, 4) for player in self.player_entries
                   if player.server_id != 0)

    def mix_teams(self) -> TeamWorkflow:
        if self.swaps_blocked():
            return self._completed_team_workflow(COOP_REFUSAL)
        if self._four_teams():
            return self._completed_team_workflow(self.FOUR_TEAM_REFUSAL)
        players = [
            player
            for player in self.player_entries
            if player.server_id != 0
        ]
        team_one = [player for player in players if player.team == 1]
        team_two = [player for player in players if player.team == 2]
        if len(team_one) + len(team_two) < 2:
            return self._completed_team_workflow(
                "Need at least 2 players to mix"
            )
        if abs(len(team_one) - len(team_two)) <= 1:
            return self._completed_team_workflow(
                "Teams are already balanced (within 1 player)"
            )
        larger = team_one if len(team_one) > len(team_two) else team_two
        moves = random.sample(
            larger, (abs(len(team_one) - len(team_two))) // 2
        )
        targets = tuple(moves)
        expected_roster = tuple(players)
        completion = self._serialize_mutation(
            lambda session: self._move_players_now(
                targets, session, expected_roster
            )
        )
        # Said once the moves are done (review 2026-12-15 B17: Balance Teams moved players
        # without a word).  The line rides beside the result: a refused chat line never
        # makes moves that were made look failed.
        to_team = "Rebels" if larger is team_one else "Joint Ops"
        line = (f"Teams balanced: {', '.join(player.name for player in moves)} "
                f"moved to {to_team}")

        def say_moved(done: Future) -> None:
            try:
                if _result_succeeded(done.result()):
                    self._say_tone(line, chat_out.ADMIN)
            except Exception as error:         # the moves stand; only the line is lost
                wire_log(f"[BALANCE] Balance Teams line not sent: {error}")

        completion.add_done_callback(say_moved)
        return TeamWorkflow(
            tuple(f"Swapping {player.name}" for player in moves),
            completion,
        )

    def shuffle_teams(self) -> TeamWorkflow:
        """Randomly shuffle ALL players across both teams."""
        if self.swaps_blocked():
            return self._completed_team_workflow(COOP_REFUSAL)
        if self._four_teams():
            return self._completed_team_workflow(self.FOUR_TEAM_REFUSAL)
        all_players = [
            player
            for player in self.player_entries
            if player.server_id != 0
        ]
        if len(all_players) < 2:
            return self._completed_team_workflow("No players to shuffle")

        team1 = [p for p in all_players if p.team == 1]
        team2 = [p for p in all_players if p.team == 2]

        if not team1 or not team2:
            return self._completed_team_workflow(
                "Need players on both teams to shuffle"
            )

        # Deal everyone into two new teams at random (sizes within 1) and
        # move only the players whose team changes. The old code moved the
        # whole smaller team plus as many from the other, so the picked
        # groups stayed together: an even 2v2 just traded sides.
        targets = _shuffle_moves(team1, team2)
        if not targets:
            return self._completed_team_workflow(
                "Not enough players to mix teams"
            )

        names = [p.name for p in targets]
        name_list = ", ".join(names)

        # Pre-shuffle announcement
        self._say_tone(f"Mixing teams: {name_list}", chat_out.ADMIN)

        expected_roster = tuple(all_players)
        completion = self._serialize_mutation(
            lambda session: self._move_players_now(
                targets, session, expected_roster
            )
        )

        # Chain closing chat after all moves complete
        completion = self._then(
            completion,
            lambda _result: self._say_tone("Teams shuffled! Good luck all.", chat_out.ADMIN),
        )

        return TeamWorkflow(
            tuple(f"Swapping {player.name}" for player in targets),
            completion,
        )

    def get_team_stats(self):
        players = [
            player
            for player in self.player_entries
            if player.server_id != 0
        ]
        team_one = [player for player in players if player.team == 1]
        team_two = [player for player in players if player.team == 2]
        score_one = sum(player.kills or 0 for player in team_one)
        score_two = sum(player.kills or 0 for player in team_two)
        return {
            "team_a_count": len(team_one),
            "team_b_count": len(team_two),
            "team_a_score": score_one,
            "team_b_score": score_two,
            "difference": abs(len(team_one) - len(team_two)),
            "score_diff": abs(score_one - score_two),
        }

    # ---- timer-driven polling -------------------------------------------

    def start_polling(self, interval=5.0) -> None:
        with self._lock:
            self._poll_interval = float(interval)
            if self._closed or self._session is None or self._polling:
                return
            session = self._session
            generation = self._connection_generation
            self._polling = True
            self._last_poll_success = _time.time()
        self._schedule_poll(self._poll_interval, session, generation)
        self._start_stale_watchdog()

    def stop_polling(self) -> None:
        with self._lock:
            self._polling = False
            timer, self._poll_timer = self._poll_timer, None
            stale_timer, self._stale_watchdog_timer = self._stale_watchdog_timer, None
        if timer is not None:
            timer.cancel()
        if stale_timer is not None:
            stale_timer.cancel()

    def _schedule_poll(
        self,
        delay: float,
        session: RetailAdminSession,
        generation: int,
    ) -> None:
        timer = threading.Timer(
            delay,
            lambda: self._poll_tick(session, generation),
        )
        timer.daemon = True
        with self._lock:
            if (
                not self._polling
                or self._closed
                or self._connection_generation != generation
                or self._session is not session
                or not session.connected
            ):
                return
            self._poll_timer = timer
        timer.start()

    def _start_stale_watchdog(self) -> None:
        """Start a watchdog that detects when the server stops responding."""
        with self._lock:
            if self._closed or not self._polling:
                return
            timer = threading.Timer(5.0, self._stale_watchdog_tick)
            timer.daemon = True
            self._stale_watchdog_timer = timer
        timer.start()

    def _stale_watchdog_tick(self) -> None:
        """Check if the server has stopped responding to polls."""
        with self._lock:
            if not self._polling or self._closed:
                return
            elapsed = _time.time() - self._last_poll_success
            if elapsed < self._stale_threshold:
                # Server is responding, schedule next check
                timer = threading.Timer(5.0, self._stale_watchdog_tick)
                timer.daemon = True
                self._stale_watchdog_timer = timer
                timer.start()
                return
        # Server is stale — trigger disconnect flow
        self._log(
            f"Server not responding for {elapsed:.0f}s "
            f"(threshold: {self._stale_threshold:.0f}s) — treating as disconnected"
        )
        # Tear the connection down for real, then tell the UI. disconnect()
        # closes the socket, clears _session and bumps the connection
        # generation, so ServerManager.is_connected becomes False. Without it
        # the UI reconnect tick sees is_connected == True and refuses to
        # reconnect, stranding the client silently.
        try:
            self.disconnect()
        except Exception as error:
            # (a worker stuck past the close wait) - the UI must still hear
            # about it, or it shows Connected and never reconnects (core 16).
            self._log(f"Disconnect after the stale watchdog failed: {error}")
        finally:
            if self._on_disconnect_ui:
                self._on_disconnect_ui()

    def _poll_tick(
        self,
        session: RetailAdminSession,
        generation: int,
    ) -> None:
        with self._lock:
            if (
                not self._polling
                or self._closed
                or self._connection_generation != generation
                or self._session is not session
                or not session.connected
            ):
                return
        try:
            # The mission list before the player list: a map change has to be
            # seen before that poll's scores are, or the first kill of the new
            # map is read against the old map's totals (first blood, 2026-11-08).
            # CHAT GET only while the chat is not read from the server's
            # memory (memory_feed.py): never both, or lines would double.
            specs = [
                AdminCommands.game_state(),
                AdminCommands.missions(),
                AdminCommands.players(),
            ]
            if not self.memory_chat_live:
                specs.append(AdminCommands.chat())
            specs.append(AdminCommands.game_settings())
            futures = tuple(
                self._execute(spec, quiet=True, expected_session=session)
                for spec in specs
            )
        except ConnectionError:
            # Keep the loop alive. _schedule_poll bails out by itself if the
            # session is genuinely gone, and the watchdog then takes over.
            self._schedule_poll(self._poll_interval, session, generation)
            return

        def _on_poll_cycle_done(_future):
            """Record poll success and schedule next cycle."""
            # Any accepted command proves the server is alive. Keying this off
            # game_settings alone meant one rejected settings read looked
            # identical to a dead server.
            for poll_future in futures:
                try:
                    result = poll_future.result(timeout=0)
                except Exception:
                    continue
                if getattr(result, 'accepted', True):
                    with self._lock:
                        self._last_poll_success = _time.time()
                    break
            self._schedule_poll(
                self._poll_interval,
                session,
                generation,
            )
        futures[-1].add_done_callback(_on_poll_cycle_done)

    # ---- result adaptation ----------------------------------------------

    def _apply_result(self, result: CommandResult, *, quiet: bool = False) -> None:
        log_prefix = "__QUIET__" if quiet else ""
        if not result.accepted:
            for reply in result.replies:
                text = _redact_setting_lines(reply)
                self._log(
                    f"{log_prefix}<< {text}",
                    to_file=not quiet or self._wire_changed(result.operation, text),
                )
            return
        value = result.value
        operation = result.operation
        if operation is AdminOperation.PLAYER_LIST:
            self.players = [
                _legacy_player(item) for item in value if item.server_id != 0
            ]
            if self._on_players:
                self._on_players(self.players)
            self._chat_players_changed()
        elif operation is AdminOperation.MISSION_LIST:
            self.missions = [_legacy_mission(item) for item in value]
            if self._on_missions:
                self._on_missions(self.missions)
        elif operation is AdminOperation.MISSION_AVAILABLE:
            self.available_maps_data = "\n".join(
                f"{item.catalog_index}. {item.filename} ({item.description})"
                for item in value
            )
            if self._on_available_maps:
                self._on_available_maps(self.available_maps_data)
        elif operation is AdminOperation.GET_GAMESETTINGS:
            settings = value.values if isinstance(value, GameSettings) else {}
            self.game_settings = {
                key.casefold(): setting for key, setting in settings.items()
            }
            if self._on_settings:
                self._on_settings(self.game_settings)
        elif operation is AdminOperation.GET_GAMESTATE:
            self.game_state = {"mode": str(value), "raw": str(value)}
            if self._on_gamestate:
                self._on_gamestate(self.game_state)
        elif operation is AdminOperation.CHAT_GET:
            if not self.memory_chat_live:
                self._apply_chat(tuple(value))
        elif operation is AdminOperation.WEAPON_LIST:
            self.weapons = [
                {
                    "id": item.admdef_id,
                    "name": item.name,
                    "mode": item.mode.value,
                }
                for item in value
            ]
            if self._on_weapons:
                self._on_weapons(list(self.weapon_entries))
        for reply in result.replies:
            text = _redact_setting_lines(reply)
            if quiet and operation is AdminOperation.CHAT_GET:
                # New chat lines are logged one by one by the Mods tab.
                to_file = False
            elif quiet and operation is AdminOperation.MISSION_LIST:
                to_file = self._wire_mission_list(text)
            else:
                to_file = not quiet or self._wire_changed(operation, text)
            self._log(f"{log_prefix}<< {text}", to_file=to_file)

    def _wire_changed(self, operation, text: str) -> bool:
        """True when a quiet reply differs from the last one written."""
        key = text
        if operation is AdminOperation.PLAYER_LIST:
            # Kills, deaths and ping move every poll; the roster (name,
            # slot, team) is what matters in the log.
            key = "\n".join(
                "\t".join(field.strip() for field in line.split("\t")[:3])
                for line in text.splitlines()
            )
        elif operation is AdminOperation.GET_GAMESETTINGS:
            # "GameTime = 23/30" counts down every minute; only the time
            # limit after the slash is a setting.
            key = "\n".join(
                "GameTime /" + line.partition("/")[2]
                if line.startswith("GameTime ") else line
                for line in text.splitlines()
            )
        with self._lock:
            if self._wire_seen.get(operation) == key:
                return False
            self._wire_seen[operation] = key
            return True

    def _wire_mission_list(self, text: str) -> bool:
        """Write a changed queue in full; a new current map as one line."""
        marker = "<CURRENT MISSION>"
        queue = text.replace(marker, "<>")
        with self._lock:
            last_queue, last_text = self._wire_seen.get(
                AdminOperation.MISSION_LIST, (None, None)
            )
            if text == last_text:
                return False
            self._wire_seen[AdminOperation.MISSION_LIST] = (queue, text)
        if queue != last_queue:
            return True
        current = next(
            (line.split(" - ")[0] for line in text.splitlines() if marker in line),
            "none",
        )
        count = len([line for line in text.splitlines() if line.strip()])
        wire_log(f"Mission queue unchanged ({count} maps), current is now {current}")
        return False

    # How long a sent line waits to come back, and how many are remembered.
    OWN_CHAT_SECONDS = 300.0
    OWN_CHAT_MAX = 256

    def _remember_own_chat(self, chunks: Iterable[str]) -> None:
        """Note lines this WolfRAT is about to send (see _claim_own_chat)."""
        now = _time.monotonic()
        keys = [_own_chat_key(chunk) for chunk in chunks]
        with self._own_chat_lock:
            self._own_chat = [
                (text, expires) for text, expires in self._own_chat
                if expires > now
            ]
            self._own_chat.extend(
                (key, now + self.OWN_CHAT_SECONDS) for key in keys if key
            )
            del self._own_chat[:-self.OWN_CHAT_MAX]

    def _claim_own_chat(self, line: str) -> bool:
        """True when ``line`` is one this WolfRAT sent; uses up that record.

        Exact text only (colour tags and spacing aside): a player's line has
        their name in front, so it can only match a line WolfRAT itself sent
        in the shape "Name: words", and that one must not count as theirs.
        """
        key = _own_chat_key(line)
        if not key:
            return False
        now = _time.monotonic()
        with self._own_chat_lock:
            for index, (text, expires) in enumerate(self._own_chat):
                if expires > now and text == key:
                    del self._own_chat[index]
                    return True
        return False

    # ---- the server's memory (memory_feed.py) --------------------------------

    MEMORY_CHAT_GRACE = 2.0         # seconds the memory chat stays live after a good read
    MEMORY_CHAT_HEARTBEAT = 5.0     # an unchanged chat is still handed on as often as the poll did

    @property
    def memory_chat_live(self) -> bool:
        return _time.monotonic() < self._memory_chat_until

    @property
    def chat_epoch(self) -> int:
        """Read by the memory feed BEFORE it reads the chat, and handed back
        with the lines (``apply_memory_chat(lines, epoch=...)``)."""
        return self._chat_epoch

    def apply_memory_chat(self, lines: tuple[str, ...], epoch: Optional[int] = None) -> bool:
        """Chat read from the server's memory, in the CHAT GET reply's exact
        shape.  Goes through _apply_chat like a CHAT GET reply.  False (and
        nothing done) while not connected, or when ``epoch`` (``chat_epoch``
        when the read began) is from before a switch to another server: those
        lines are the old server's, and as the new server's first window they
        would make its own old commands look new (review-1215 verify N-S1)."""
        lines = tuple(lines)
        with self._lock:
            if self._closed or not self.is_connected:
                self._memory_chat_until = 0.0
                return False
            if epoch is not None and epoch != self._chat_epoch:
                self._memory_chat_until = 0.0
                return False
            now = _time.monotonic()
            self._memory_chat_until = now + self.MEMORY_CHAT_GRACE
            if (lines != self._last_raw_chat_lines
                    or now - self._memory_chat_applied >= self.MEMORY_CHAT_HEARTBEAT):
                self._memory_chat_applied = now
                self._apply_chat(lines)
            return True

    def memory_chat_lost(self) -> None:
        """The memory can't be read any more: CHAT GET is back from the next poll."""
        with self._lock:
            self._memory_chat_until = 0.0

    def memory_refresh_players(self) -> Optional[Future]:
        """A slot filled or emptied in memory: the player list now.  The
        mission list goes first, as in the poll (a map change has to be seen
        before that map's scores: first blood, 2026-11-08)."""
        if not self.is_connected:
            return None
        try:
            self.refresh_missions(quiet=True)
            return self.refresh_players(quiet=True)
        except ConnectionError:
            return None

    def memory_refresh_map(self) -> None:
        """Memory shows another map: the mission list (then state and settings) now."""
        if not self.is_connected:
            return
        try:
            self.refresh_missions(quiet=True)
            self.refresh_game_state(quiet=True)
            self.refresh_settings(quiet=True)
        except ConnectionError:
            pass

    # ---- the one chat reader (review 2026-12-15, patterns 7 and 11) ----------
    #
    # Every chat window (CHAT GET or the server's memory) comes through
    # _apply_chat.  It finds the lines that are new since the last window
    # (the overlap), and hands ONLY those to the listeners, each once, in
    # order, with ids that only go up.  Each message carries:
    #   speaker   - the player on the server who said it (chat_speaker.py), or
    #               None: a console line, WolfRAT's own, a wrapped tail, or a
    #               name nobody on the server has;
    #   said      - the words after the name (with the wrapped tails joined on);
    #   continued - True for the wrapped tail of the line before (never acted on);
    #   own       - True for a line this WolfRAT sent.
    # A line whose name is not on the player list waits for the next player
    # list (a joiner who typed at once), at most CHAT_HOLD_SECONDS; the lines
    # after it wait with it so the order holds.
    # The first window after starting, or after connecting to another server,
    # is old chat: it is kept (the phone shows it) but nobody acts on it.  A
    # reconnect to the same server (every map change) keeps the overlap, so
    # commands typed in the first seconds of the new map are answered - but
    # not after a long outage (CHAT_STALE_SECONDS): what was typed while
    # WolfRAT was away is old then (verify N-S4).

    CHAT_HOLD_SECONDS = 8.0
    RECENT_NAME_SECONDS = 120.0
    # A map change: the admin socket closes, JO freezes 5-15 s while the map
    # loads, WolfRAT logs in again.  Longer than this with no chat window read
    # is an outage.
    CHAT_STALE_SECONDS = 45.0
    CHAT_HISTORY = 200

    def _chat_connected_to(self, host, port) -> None:
        """A new session: forget the chat window if the server changed (and
        refuse memory chat read before now: verify N-S1), or treat the next
        window as old if the last one was read too long ago (N-S4)."""
        server = (str(host).strip().lower(), int(port) if str(port).isdigit() else str(port))
        now = _time.monotonic()
        with self._chat_lock:
            # A map change (a reconnect) may start the server's chat again:
            # a short new window of lines that were said before ('Bob: !1')
            # must not look like an older window (N-S13 check, _apply_chat).
            self._chat_history = []
            if self._chat_server == server:
                if now - self._chat_last_window > self.CHAT_STALE_SECONDS:
                    self._chat_queue = []
                    self._chat_primed = False
                return
            self._chat_server = server
            self._chat_epoch += 1
            self._memory_chat_until = 0.0
            self._last_raw_chat_lines = ()
            self._last_raw_chat_own = ()
            self._chat_queue = []
            self._chat_primed = False
            self._recent_names = {}

    @staticmethod
    def _inside(window: tuple, history: list) -> bool:
        """True when ``window`` is one unbroken run of ``history``."""
        size = len(window)
        if not size or size > len(history):
            return False
        first = window[0]
        for start in range(len(history) - size, -1, -1):
            if history[start] == first and tuple(history[start:start + size]) == window:
                return True
        return False

    def _chat_players_changed(self) -> None:
        """A player list was read: lines waiting for it can be read now."""
        now = _time.monotonic()
        with self._chat_lock:
            self._players_version += 1
            for name in chat_speaker.player_names(self.players):
                self._recent_names[name] = now
            self._recent_names = {
                name: seen for name, seen in self._recent_names.items()
                if now - seen <= self.RECENT_NAME_SECONDS
            }
            fresh = self._drain_chat(now)
            # Handed out under the lock: two threads (memory feed, player
            # list) never swap the order of their batches (verify C8).  The
            # listeners are queued Qt signals in WolfRAT, so this is quick.
            self._hand_out_chat(fresh)

    def _apply_chat(self, lines: tuple[str, ...]) -> None:
        lines = tuple(lines)
        now = _time.monotonic()
        with self._chat_lock:
            self._chat_last_window = now
            overlap = 0
            maximum = min(len(self._last_raw_chat_lines), len(lines))
            for size in range(maximum, 0, -1):
                if self._last_raw_chat_lines[-size:] == lines[:size]:
                    overlap = size
                    break
            if (not overlap and self._last_raw_chat_lines
                    and lines != self._last_raw_chat_lines
                    and self._inside(lines, self._chat_history)):
                # An older window arriving after a newer one (the memory /
                # CHAT GET hand-over): every line in it has been seen.  Taken
                # as new it would replay the whole window (verify N-S13).
                return
            self._chat_history.extend(lines[overlap:])
            del self._chat_history[:-self.CHAT_HISTORY]
            # Which lines are WolfRAT's own.  Lines seen last time keep their
            # mark; each new line may use up one record of what was sent; a
            # wrapped tail belongs to the line before it.
            own_flags = list(self._last_raw_chat_own[-overlap:]) if overlap else []
            if len(own_flags) != overlap:
                own_flags = [False] * overlap
            for line in lines[overlap:]:
                if chat_speaker.is_continuation(line) and own_flags:
                    own_flags.append(own_flags[-1])
                else:
                    own_flags.append(self._claim_own_chat(line))
            new = list(zip(lines[overlap:], own_flags[overlap:]))
            self._last_raw_chat_lines = lines
            self._last_raw_chat_own = tuple(own_flags)
            old_window = not self._chat_primed
            self._chat_primed = True
            if old_window:
                # Chat from before this WolfRAT was watching: shown, never acted on.
                self._chat_queue = []
                previous = None
                for line, own in new:
                    previous = self._chat_message(line, own, previous, old=True)
                fresh = []
            else:
                version = self._players_version
                self._chat_queue.extend(
                    (line, own, version, now) for line, own in new
                )
                fresh = self._drain_chat(now)
            if old_window:
                if self._on_chat:
                    self._on_chat([])
                return
            self._hand_out_chat(fresh, heartbeat=True)      # under the lock: C8

    def _drain_chat(self, now: float) -> list:
        """Turn queued lines into messages, in order, as far as they can be read.

        Called with _chat_lock held.  Returns the new messages."""
        names = chat_speaker.player_names(self.players)
        candidates = list(self._recent_names)
        fresh = []
        previous = self.chat_messages[-1] if self.chat_messages else None
        head = None              # the last line in this batch that is not a wrapped tail
        while self._chat_queue:
            line, own, version, arrived = self._chat_queue[0]
            speaker, said = (None, line)
            if not own and not chat_speaker.is_continuation(line):
                speaker, said = chat_speaker.split_speaker(line, names, candidates)
                # Wait for a player list read after this line when the name is
                # unknown (a joiner who typed at once), or when the words hold
                # another colon: a player who just joined as 'Dale: !kick Ham x'
                # and said hello must not be read as Dale before the list
                # that holds his real name arrives (11-mods 3.3).
                unsure = (
                    (speaker is None and chat_speaker.looks_spoken(line))
                    or (speaker is not None and ":" in said)
                )
                if (
                    unsure
                    and version >= self._players_version
                    and now - arrived < self.CHAT_HOLD_SECONDS
                ):
                    break            # wait for a player list read after this line
            self._chat_queue.pop(0)
            message = self._chat_message(line, own, previous, speaker=speaker, said=said)
            if message.get("continued"):
                if head is not None:
                    # A wrapped tail of a line in this same batch: its words
                    # are the end of that line (a reason, a long message),
                    # every piece of it, the third too (verify N-S6).  A head
                    # handed out earlier is never changed after the fact.
                    head["said"] = f"{head.get('said', '')} {line.strip()}".strip()
            else:
                head = message
            fresh.append(message)
            previous = message
        return fresh

    def _chat_message(self, line, own, previous, *, old=False, speaker=None, said=None) -> dict:
        """One message, added to chat_messages (the last 500)."""
        self._chat_message_id += 1
        message = {
            "id": self._chat_message_id,
            "time": "",
            "text": line,
            "raw": line,
        }
        if own:
            message["own"] = True
        if chat_speaker.is_continuation(line) and previous is not None:
            # The rest of the line before: whose it is, and its words joined on.
            message["continued"] = True
            message["speaker"] = None
            message["said"] = line.strip()
            message["continues"] = previous.get("speaker") or previous.get("continues")
        else:
            if old and not own:
                speaker, said = chat_speaker.split_speaker(
                    line, chat_speaker.player_names(self.players)
                )
            message["speaker"] = None if own else speaker
            message["said"] = line if said is None else said
        if old:
            message["old"] = True
        # A new list, not an in-place trim: the phone's thread reads it.
        self.chat_messages = (self.chat_messages + [message])[-500:]
        return message

    def _hand_out_chat(self, fresh: list, *, heartbeat: bool = False) -> None:
        """Give the new messages to the listeners (each message once).

        ``on_chat`` gets the new messages only (an empty list as the poll's
        heartbeat); the whole recent chat is ``chat_messages``.  The old raw
        callback gets the new non-own lines only, as text."""
        if fresh and self._on_raw_chat:
            raw = "\n".join(m["text"] for m in fresh if not m.get("own"))
            if raw:
                self._on_raw_chat(raw)
        if self._on_chat and (fresh or heartbeat):
            self._on_chat(list(fresh))

    def add_own_line(self, line: str) -> Optional[dict]:
        """A line WolfRAT sent to everyone through the chat helper, added to
        the chat feed as one of WolfRAT's own (Dale, 2026-12-18).

        Helper lines never reach the server's chat log, so CHAT GET and the
        memory feed never read them back: from 2.10.45 (every WolfRAT line
        through the helper when it is loaded) the phone's chat and the Chat
        tab lost WolfRAT's replies ('Map not found', 'Added ... to rotation').
        The words are kept without colour codes ('raw' keeps the line as
        sent).  Marked ``own``: shown, never read as a player's command."""
        raw = str(line or "")
        text = " ".join(chat_markup.visible(raw).split())
        if not text:
            return None
        with self._chat_lock:
            self._chat_message_id += 1
            message = {
                "id": self._chat_message_id,
                "time": "",          # as a line read back from the server
                "text": text,
                "raw": raw,
                "own": True,
                "helper": True,
                "speaker": None,
                "said": text,
            }
            # A new list, not an in-place trim: the phone's thread reads it.
            self.chat_messages = (self.chat_messages + [message])[-500:]
            self._hand_out_chat([message])
        return message

    def _require_session(
        self,
        expected_session: Optional[RetailAdminSession] = None,
    ) -> RetailAdminSession:
        session = self._session
        if session is None:
            raise ConnectionError("not connected to a retail admin session")
        if (
            expected_session is not None
            and session is not expected_session
        ):
            raise ConnectionError(
                "retail admin session changed before workflow completed"
            )
        return session

    def _log(self, message: str, *, to_file: bool = True) -> None:
        if to_file:
            wire_log(message)
        if self._on_log:
            self._on_log(message)


def _settle_future(
    future: Future,
    *,
    result: object = None,
    error: BaseException | None = None,
) -> None:
    """Complete an observer unless cancellation already detached it."""

    if future.done():
        return
    try:
        if error is None:
            future.set_result(result)
        else:
            future.set_exception(error)
    except InvalidStateError:
        pass


def _shuffle_moves(
    team1: list[PlayerEntry], team2: list[PlayerEntry]
) -> tuple[PlayerEntry, ...]:
    """Players to move for a real mix; empty when no other split exists."""

    players = team1 + team2
    if len(players) < 3:
        return ()
    current = {
        frozenset(p.server_id for p in team1),
        frozenset(p.server_id for p in team2),
    }
    for _attempt in range(100):
        order = random.sample(players, len(players))
        size = len(players) // 2
        if len(players) % 2 and random.random() < 0.5:
            size += 1
        group = order[:size]
        if frozenset(p.server_id for p in group) in current:
            continue
        rest = order[size:]
        # The new split is fixed; give each half whichever team means
        # fewer players are killed and moved.
        as_is = [p for p in group if p.team != 1] + [
            p for p in rest if p.team != 2
        ]
        flipped = [p for p in group if p.team != 2] + [
            p for p in rest if p.team != 1
        ]
        return tuple(as_is if len(as_is) <= len(flipped) else flipped)
    return ()


_RAW_LIST_READS = {("MISSION", "LIST"), ("MISSION", "AVAILABLE"), ("PLAYER", "LIST")}


def _setnext_readback_matches(readback, mission) -> bool:
    """True when the read-back marks ``mission``'s row as the next map."""
    rows = getattr(readback, "value", None)
    if not isinstance(rows, (tuple, list)):
        return False
    return any(
        getattr(row, "queue_index", None) == mission.queue_index
        and str(getattr(row, "filename", "")).casefold() == mission.filename.casefold()
        and getattr(row, "is_next", False)
        for row in rows
    )


def _raw_is_read(command: str) -> bool:
    """True for a typed console command that only reads (nothing cleared)."""
    words = str(command or "").upper().split()
    if not words or words[0] == "GET":
        return True
    return len(words) >= 2 and (words[0], words[1]) in (
        ("PLAYER", "LIST"), ("MISSION", "LIST"), ("MISSION", "AVAILABLE"),
        ("WEAPON", "LIST"), ("CHAT", "GET"))


def _raw_may_change_lists(command: str) -> bool:
    """True for a typed console command that can move rows in the player
    list or the map list (any MISSION / PLAYER command but the list reads)."""
    words = str(command or "").upper().split()
    if len(words) < 2 or words[0] not in ("MISSION", "PLAYER"):
        return False
    return (words[0], words[1]) not in _RAW_LIST_READS


def _result_succeeded(result: object) -> bool:
    if isinstance(result, CommandResult):
        return result.accepted and result.verified is True
    return (
        getattr(result, "accepted", True) is not False
        and getattr(result, "verified", None) is not False
    )


def _ack_is(result: CommandResult, expected: str) -> bool:
    return tuple(reply.strip() for reply in result.replies) == (expected,)


def _terminal_ack_is(result: CommandResult, expected: str) -> bool:
    return bool(result.replies) and result.replies[-1].strip() == expected


def _player_by_id(
    players: Iterable[PlayerEntry], server_id: int
) -> PlayerEntry | None:
    return next(
        (player for player in players if player.server_id == server_id),
        None,
    )


def _kill_readback_matches(
    before: PlayerEntry, players: Iterable[PlayerEntry]
) -> bool:
    current = _player_by_id(players, before.server_id)
    if current is None:
        return False
    if before.deaths is None or current.deaths is None:
        # Some retail PLAYER LIST layouts omit counters. In that layout the
        # command-specific KILL acknowledgement is the only direct evidence.
        return True
    return current.deaths > before.deaths


def _zero_readback_matches(
    server_id: int, players: Iterable[PlayerEntry]
) -> bool:
    current = _player_by_id(players, server_id)
    if current is None:
        return False
    if current.kills is None and current.deaths is None:
        return False
    return current.kills in (None, 0) and current.deaths in (None, 0)


def _weapon_by_id(
    weapons: Iterable[WeaponEntry], admdef_id: int
) -> WeaponEntry | None:
    return next(
        (weapon for weapon in weapons if weapon.admdef_id == admdef_id),
        None,
    )


def _mission_add_readback_matches(
    before: tuple[MissionEntry, ...],
    after: Iterable[MissionEntry],
    filename: str,
    *,
    expected_index: int,
    expected_one_shot: bool,
    expected_double_time: bool | None,
) -> bool:
    after = tuple(after)
    filename = filename.casefold()
    if (
        sum(item.filename.casefold() == filename for item in after)
        != sum(item.filename.casefold() == filename for item in before) + 1
    ):
        return False
    added = next(
        (
            item
            for item in after
            if item.queue_index == expected_index
            and item.filename.casefold() == filename
        ),
        None,
    )
    if added is None or added.one_shot is not expected_one_shot:
        return False
    return (
        expected_double_time is None
        or added.double_time is expected_double_time
    )


def _setting_matches(
    key: str, expected: str, settings: object
) -> bool:
    if not isinstance(settings, GameSettings):
        return False
    actual = settings.get(key)
    if actual is None:
        return False
    kind = SETTING_SCHEMA[key]
    if kind == "boolean":
        truthy = {"1", "true", "yes", "on"}
        return (
            str(actual).strip().casefold() in truthy
        ) == (
            str(expected).strip().casefold() in truthy
        )
    if kind == "number":
        try:
            return float(actual) == float(expected)
        except (TypeError, ValueError):
            return False
    if key == "GameTime":
        actual = str(actual).rsplit("/", 1)[-1]
    if kind == "integer":
        try:
            return int(float(actual)) == int(expected)
        except (TypeError, ValueError):
            return False
    return str(actual) == str(expected)


# Colour tags (chat_markup.TAG_RE): a stock server may drop them from a line.
_CHAT_TAG_RE = _re.compile(r"<(?:c[0-9a-fA-F]{6}|co)>", _re.IGNORECASE)
# "Name: !command", with spaces or colour tags between the colon and the "!".
_COLON_COMMAND_RE = _re.compile(
    r":((?:\s|<(?:c[0-9a-fA-F]{6}|co)>)*)!", _re.IGNORECASE
)
# Put in front of a line that would otherwise start like a command.
_CHAT_LEAD = "-"


def _tone_line(text: str, tone) -> str:
    """A WolfRAT line sent from inside the server manager (warnings, Mix):
    in its tone's colour on a long-chat server, the plain words on a stock
    one (chat_out, review 2026-12-15 pattern 3)."""
    return chat_out.for_admin(chat_out.coloured(text, tone), extended_chat())


def _own_chat_key(text: str) -> str:
    """A line as it may come back from the server: tags out, spaces squeezed."""
    return " ".join(_CHAT_TAG_RE.sub("", str(text)).split())


def _defuse_chat(message: str) -> str:
    """No "Name: !command" anywhere in a line WolfRAT sends: "Name - !command".

    Every chat reader takes "Name: words" as Name saying the words: this
    WolfRAT's mods tab, another WolfRAT on the same server, and the vote
    counter, which takes any "...: !3".  WolfRAT's own lines stay out of that.
    """
    return _COLON_COMMAND_RE.sub(lambda match: " -" + match.group(1) + "!", message)


def _starts_like_command(words: list[str], index: int) -> bool:
    """Would a line beginning at ``words[index]`` read as a command?

    "!..." does on a listen server (the host's name goes in front of console
    lines) and older WolfRATs took "[ADMIN] !..." for a phone command.
    Colour tags count as nothing.
    """
    visible = " ".join(
        part for part in (_CHAT_TAG_RE.sub("", word) for word in words[index:index + 4])
        if part
    )
    return visible.startswith("!") or visible.startswith("[ADMIN] !")


def _split_chat_message(message: str) -> tuple[str, ...]:
    """Split chat without crossing retail's byte or dispatcher-token caps.

    No piece may read as a command: "Name: !x" becomes "Name - !x", and a
    piece that would start with "!" or "[ADMIN] !" gets a "-" in front.
    """

    if not isinstance(message, str):
        raise TypeError("chat message must be text")
    if any(character in message for character in "\x00\r\n"):
        raise ValueError("command argument cannot contain NUL or line breaks")
    # Characters the game has no byte for become their plain form (curly
    # quotes, long dashes, typed l-stroke); a name read from the server keeps
    # its exact bytes (wire_text, review 2026-12-15 pattern 10).  Folded
    # BEFORE the length and word checks: "..." grows to three characters.
    message = wire_text.fold(message)
    if not message or not wire_text.words(message):
        raise ValueError("command argument cannot be empty")

    limit = chat_limit()
    all_words = wire_text.words(_defuse_chat(message))
    # A long line cut into pieces keeps its colour: each later piece starts
    # with the colour in force where the last one ended (pattern 3).  Only on
    # a long-chat server; a stock one drops the codes anyway.
    carry_colour = extended_chat()
    if carry_colour and _CHAT_TAG_RE.search(message):
        # A word so long that a carried colour code (9 characters) and the
        # '-' lead could not go in front of it is cut, so every piece starts
        # coloured (review-1215 verify C2: the second piece went out white).
        widest = limit - 9 - len(_CHAT_LEAD) - 1
        cut: list[str] = []
        for word in all_words:
            while len(word) > widest and not _CHAT_TAG_RE.search(word):
                cut.append(word[:widest])
                word = word[widest:]
            cut.append(word)
        all_words = cut
    colour_now: Optional[str] = None
    chunks: list[str] = []
    words: list[str] = []
    length = 0

    def lead_for(index: int) -> list[str]:
        if not _starts_like_command(all_words, index):
            return []
        if len(all_words[index]) + len(_CHAT_LEAD) + 1 > limit:
            raise ValueError(f"chat word cannot exceed {limit - 2} characters here")
        return [_CHAT_LEAD]

    for index, word in enumerate(all_words):
        if len(word) > limit:
            raise ValueError(
                f"chat word cannot exceed {limit} characters"
            )
        if not words:
            words = lead_for(index)
            length = len(" ".join(words))
        added_length = len(word) + (1 if words else 0)
        if (
            words
            and words != [_CHAT_LEAD]
            and (
                len(words) >= MAX_CHAT_TOKENS
                or length + added_length > limit
            )
        ):
            chunks.append(" ".join(words))
            words = lead_for(index)
            length = len(" ".join(words))
            if (carry_colour and colour_now
                    and not _CHAT_TAG_RE.match(word)):
                carried = f"<c{colour_now}>{word}"
                if length + len(carried) + (1 if words else 0) <= limit:
                    word = carried
            added_length = len(word) + (1 if words else 0)
        words.append(word)
        length += added_length
        for tag in _CHAT_TAG_RE.findall(word):
            tag = tag.lower()
            colour_now = None if tag == "<co>" else tag[2:-1]
    if words:
        chunks.append(" ".join(words))
    return tuple(chunks)


def split_chat(message: str) -> tuple[str, ...]:
    """The CHAT SEND lines WolfRAT would send for ``message``."""
    return _split_chat_message(message)


def one_chat_line(line: str, fallback: str) -> str:
    """``line`` when it goes out as one chat line, else ``fallback``.

    For replies that repeat what a player typed ("Map not found: ..."), so
    they stay one line.
    """
    try:
        return line if len(_split_chat_message(line)) == 1 else fallback
    except ValueError:
        return fallback


def completed_future(value) -> Future:
    future: Future = Future()
    future.set_result(value)
    return future


def _redact_raw_command(command: str) -> str:
    parts = command.split(None, 2)
    if (
        len(parts) == 3
        and parts[0].casefold() == "set"
        and parts[1].casefold() in _SECRET_SETTING_NAMES
    ):
        return f"{parts[0]} {parts[1]} <redacted>"
    return command


def _redact_setting_lines(reply: str) -> str:
    redacted: list[str] = []
    for line in reply.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        ending = line[len(content):]
        key, separator, _value = content.partition("=")
        if separator and key.strip().casefold() in _SECRET_SETTING_NAMES:
            redacted.append(f"{key}= <redacted>{ending}")
        else:
            redacted.append(line)
    return "".join(redacted)


def _weapon_mode(value) -> WeaponMode:
    if isinstance(value, WeaponMode):
        return value
    try:
        return WeaponMode[str(value).upper()]
    except KeyError as error:
        raise ValueError("weapon mode must be ALWAYS, NEVER, or ARMORY") from error


def player_entry_from_legacy(
    player: Mapping[str, object],
) -> PlayerEntry:
    """Rebuild the exact immutable identity carried by a displayed row."""

    if not isinstance(player, Mapping):
        raise TypeError("displayed player must be a mapping")
    try:
        server_id = int(player["id"])
        team = int(player["team"])
        revision = int(player["revision"])
    except KeyError as error:
        raise ValueError(
            f"displayed player is missing {error.args[0]!r}"
        ) from error
    except (TypeError, ValueError) as error:
        raise ValueError(
            "displayed player id, team, and revision must be integers"
        ) from error
    name = str(player.get("name", ""))
    if not name:
        raise ValueError("displayed player name cannot be empty")
    if revision <= 0:
        raise ValueError(
            "displayed player has no authoritative snapshot revision"
        )

    def optional_integer(key: str) -> Optional[int]:
        raw = player.get(key)
        if raw in (None, "", "-"):
            return None
        try:
            return int(raw)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"displayed player {key} must be an integer"
            ) from error

    return PlayerEntry(
        server_id=server_id,
        name=name,
        team=team,
        player_class=str(player.get("class", "")),
        kills=optional_integer("kills"),
        deaths=optional_integer("deaths"),
        ping=optional_integer("ping"),
        revision=revision,
    )


def _legacy_player(player: PlayerEntry) -> dict[str, object]:
    team_name = (
        "Joint Ops" if player.team == 1
        else "Rebels" if player.team == 2
        else str(player.team)
    )
    return {
        "id": str(player.server_id),
        "name": player.name,
        "team": str(player.team),
        "team_name": team_name,
        "class": player.player_class,
        "kills": str(player.kills if player.kills is not None else 0),
        "score": str(player.kills if player.kills is not None else 0),
        "deaths": str(player.deaths if player.deaths is not None else "-"),
        "ping": str(player.ping if player.ping is not None else "-"),
        "revision": player.revision,
    }


def _legacy_mission(mission: MissionEntry) -> str:
    flags = (
        "(2x)" if mission.double_time else "()",
        "(IS FLIPPED)" if mission.is_flipped else "()",
        "(ONE_SHOT)" if mission.one_shot else "()",
        "<CURRENT MISSION>" if mission.is_current else "<>",
        "<NEXT MISSION>" if mission.is_next else "<>",
    )
    return (
        f"{mission.queue_index}: {mission.filename} - "
        + " ".join(flags)
    )


__all__ = [
    "CHAT_MAX_LEN",
    "ServerManager",
    "player_entry_from_legacy",
    "wire_log",
]
