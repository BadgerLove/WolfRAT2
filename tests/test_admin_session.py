import socket
import struct
import threading
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

from wolfrat.admin_session import (
    BadCredentialError,
    LoginRejectedError,
    RequestNotSentError,
    RequestPriority,
    RetailAdminSession,
    RetailProtocolError,
    SocketTransport,
    StrayReplyError,
)
from wolfrat.admin_commands import AdminCommands, AdminOperation


MAGIC = b"\x00\x00\x0d\x0a"


def server_frame(payload):
    return MAGIC + struct.pack("<I", 8 + len(payload)) + payload


class ScriptedTransport:
    """A byte-level retail server double, controlled entirely by the test."""

    def __init__(self, incoming):
        self._incoming = list(incoming)
        self._condition = threading.Condition()
        self.connected_to = None
        self.sent = []
        self.closed = False

    def connect(self, host, port, timeout):
        self.connected_to = (host, port, timeout)

    def sendall(self, data):
        with self._condition:
            if self.closed:
                raise ConnectionError("transport is closed")
            self.sent.append(data)
            self._condition.notify_all()

    def recv(self, size, timeout):
        deadline = time.monotonic() + timeout
        with self._condition:
            while not self._incoming and not self.closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("scripted receive timed out")
                self._condition.wait(remaining)
            if self.closed:
                return b""
            chunk = self._incoming.pop(0)
            head, tail = chunk[:size], chunk[size:]
            if tail:
                self._incoming.insert(0, tail)
            return head

    def queue(self, *chunks):
        with self._condition:
            self._incoming.extend(chunks)
            self._condition.notify_all()

    def close(self):
        with self._condition:
            self.closed = True
            self._condition.notify_all()

    def wait_for_sends(self, count, timeout=1):
        deadline = time.monotonic() + timeout
        with self._condition:
            while len(self.sent) < count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.fail_wait(count)
                self._condition.wait(remaining)

    def fail_wait(self, count):
        raise AssertionError(
            f"expected {count} sends within timeout, observed {len(self.sent)}"
        )


class RetailAdminSessionTests(unittest.TestCase):
    def test_socket_transport_close_interrupts_connect_in_progress(self):
        class BlockingSocket:
            def __init__(self):
                self.entered = threading.Event()
                self.released = threading.Event()
                self.closed = False

            def setsockopt(self, *_args):
                pass

            def settimeout(self, _timeout):
                pass

            def connect(self, _address):
                self.entered.set()
                self.released.wait(timeout=2)
                raise ConnectionAbortedError("socket closed")

            def close(self):
                self.closed = True
                self.released.set()

        sock = BlockingSocket()
        transport = SocketTransport()
        errors = []

        def connect():
            try:
                transport.connect("127.0.0.1", 4000, 0.1)
            except BaseException as error:
                errors.append(error)

        worker = threading.Thread(target=connect)
        with patch("wolfrat.admin_session.socket.socket", return_value=sock):
            worker.start()
            self.assertTrue(sock.entered.wait(timeout=1))
            try:
                transport.close()
                worker.join(timeout=0.5)

                self.assertTrue(sock.closed)
                self.assertFalse(worker.is_alive())
                self.assertIsInstance(errors[0], ConnectionAbortedError)
            finally:
                sock.close()
                worker.join(timeout=1)

    def test_close_interrupts_and_joins_authentication_in_progress(self):
        class BlockingConnectTransport:
            def __init__(self):
                self.entered = threading.Event()
                self.released = threading.Event()
                self.closed = False

            def connect(self, _host, _port, _timeout):
                self.entered.set()
                self.released.wait(timeout=2)
                raise ConnectionError("transport closed")

            def sendall(self, _data):
                raise AssertionError("authentication never reached send")

            def recv(self, _size, _timeout):
                raise AssertionError("authentication never reached receive")

            def close(self):
                self.closed = True
                self.released.set()

        transport = BlockingConnectTransport()
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.1,
        )
        future = session.execute_raw("GET GAMESTATE")
        self.assertTrue(transport.entered.wait(timeout=1))

        try:
            session.close()

            self.assertTrue(transport.closed)
            self.assertTrue(future.done())
            self.assertIsNotNone(session._worker)
            self.assertFalse(session._worker.is_alive())
        finally:
            transport.close()

    def test_socket_transport_uses_abortive_close_for_retail_disconnect(self):
        class RecordingSocket:
            def __init__(self):
                self.options = []
                self.shutdowns = []
                self.closed = False

            def setsockopt(self, *args):
                self.options.append(args)

            def settimeout(self, _timeout):
                pass

            def connect(self, _address):
                pass

            def shutdown(self, how):
                self.shutdowns.append(how)

            def close(self):
                self.closed = True

        sock = RecordingSocket()
        transport = SocketTransport()
        with patch("wolfrat.admin_session.socket.socket", return_value=sock):
            transport.connect("127.0.0.1", 4000, 0.25)
        transport.close()

        linger = [
            value
            for level, option, value in sock.options
            if level == socket.SOL_SOCKET and option == socket.SO_LINGER
        ]
        self.assertEqual(linger, [struct.pack("hh", 1, 0)])
        self.assertEqual(sock.shutdowns, [])
        self.assertTrue(sock.closed)

    def test_credentials_must_fit_the_retail_auth_fields(self):
        for username, password in (
            ("x" * 33, "secret"),
            ("admin", "x" * 33),
            ("admi\u00f1", "secret"),
        ):
            with self.subTest(username=username, password=password):
                with self.assertRaises(ValueError):
                    RetailAdminSession(
                        "127.0.0.1", username=username, password=password
                    )

    def test_raw_command_authenticates_and_returns_the_retail_reply(self):
        challenge = server_frame(b"A" * 32 + b"\x00")
        logged_in = server_frame(b"User logged in\x00")
        reply = server_frame(b"OK GAMESTATE\x00")
        # TCP is a byte stream: all three retail frames may arrive in one recv.
        transport = ScriptedTransport([challenge + logged_in + reply])
        session = RetailAdminSession(
            "127.0.0.1",
            4000,
            "badger",
            "aaaaaa",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)

        result = session.execute_raw("GET GAMESTATE").result(timeout=1)

        expected_auth_payload = bytes.fromhex(
            "0a8026fc02389e34faf0166cf2a88ea4ea6006dce2187e14"
            "dad0f6ad33e9cfe52b40e6bcc2f85ef4bab0d62cb2684e64"
            "aa20c69ca2d83ed49a90b67ef7af92a5ec"
        )
        self.assertEqual(("OK GAMESTATE",), result.replies)
        self.assertTrue(result.accepted)
        self.assertEqual(("127.0.0.1", 4000, 0.25), transport.connected_to)
        self.assertEqual(
            [
                MAGIC + b"\x49\x00\x00\x00" + expected_auth_payload,
                b"\x00\x00\x0d\x0a\x16\x00\x00\x00GET GAMESTATE\x00",
            ],
            transport.sent,
        )

    def test_typed_cmd_acceptance_requires_its_exact_catalog_ack(self):
        transport = ScriptedTransport(
            [
                server_frame(b"T" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"OK\x00"),
                server_frame(b"OK - Command executed.\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)

        wrong_ack = session.execute(
            AdminCommands.tod("1730")
        ).result(timeout=1)
        exact_ack = session.execute(
            AdminCommands.tod_rate(5)
        ).result(timeout=1)

        self.assertEqual(("OK",), wrong_ack.replies)
        self.assertFalse(wrong_ack.accepted)
        self.assertIsNone(wrong_ack.verified)
        self.assertEqual(
            ("OK - Command executed.",),
            exact_ack.replies,
        )
        self.assertTrue(exact_ack.accepted)
        self.assertIsNone(exact_ack.verified)

    def test_second_command_is_not_sent_until_the_first_reply_is_complete(self):
        transport = ScriptedTransport(
            [
                server_frame(b"B" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.5,
        )
        self.addCleanup(session.close)

        first = session.execute_raw("GET GAMESTATE")
        second = session.execute_raw("PLAYER LIST")
        transport.wait_for_sends(2)

        self.assertEqual(2, len(transport.sent), "second command bypassed first reply")
        transport.queue(server_frame(b"GAME\x00"))
        transport.wait_for_sends(3)
        transport.queue(server_frame(b"1\tHost\x00"))

        self.assertEqual(("GAME",), first.result(timeout=1).replies)
        self.assertEqual(("1\tHost",), second.result(timeout=1).replies)

    def test_raw_multireply_policy_keeps_following_command_serialized(self):
        transport = ScriptedTransport(
            [
                server_frame(b"C" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"ERROR In Game\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.5,
        )
        self.addCleanup(session.close)

        goto = session.execute_raw("SET Unknown value")
        following = session.execute_raw("GET GAMESTATE")
        transport.wait_for_sends(2)
        time.sleep(0.01)

        self.assertEqual(2, len(transport.sent), "SET's second reply was ignored")
        transport.queue(server_frame(b"OK\x00"))
        transport.wait_for_sends(3)
        transport.queue(server_frame(b"GAME\x00"))

        self.assertEqual(("ERROR In Game", "OK"), goto.result(timeout=1).replies)
        self.assertFalse(goto.result().accepted)
        self.assertEqual(("GAME",), following.result(timeout=1).replies)

    def test_fragmented_frames_deliver_a_valid_empty_reply_to_subscribers(self):
        challenge = server_frame(b"D" * 32 + b"\x00")
        login = server_frame(b"User logged in\x00")
        empty_reply = server_frame(b"\x00")
        transport = ScriptedTransport(
            [
                challenge[:3],
                challenge[3:9],
                challenge[9:],
                login[:1],
                login[1:],
                empty_reply[:7],
                empty_reply[7:8],
                empty_reply[8:],
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)
        observed = []
        subscription = session.subscribe(observed.append)
        self.addCleanup(subscription.unsubscribe)

        result = session.execute_raw("CHAT GET").result(timeout=1)

        self.assertEqual(("",), result.replies)
        self.assertEqual([result], observed)
        self.assertTrue(session.connected)

    def test_reply_timeout_closes_generation_and_fails_queued_work(self):
        transport = ScriptedTransport(
            [
                server_frame(b"E" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.03,
        )
        self.addCleanup(session.close)

        first = session.execute_raw("GET GAMESTATE")
        queued = session.execute_raw("PLAYER LIST")

        with self.assertRaises(TimeoutError):
            first.result(timeout=1)
        # The queued one never reached the server: its own error, so the
        # caller knows it is safe to send again (review 2026-12-15, core 20).
        with self.assertRaises(RequestNotSentError) as caught:
            queued.result(timeout=1)
        self.assertIn("not sent", str(caught.exception))
        self.assertTrue(transport.closed)
        self.assertFalse(session.connected)
        self.assertEqual(2, len(transport.sent))

    def test_new_work_uses_a_new_generation_after_timeout(self):
        timed_out = ScriptedTransport(
            [
                server_frame(b"F" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
            ]
        )
        replacement = ScriptedTransport(
            [
                server_frame(b"G" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"GAME\x00"),
            ]
        )
        transports = iter((timed_out, replacement))
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: next(transports),
            timeout=0.03,
        )
        self.addCleanup(session.close)

        with self.assertRaises(TimeoutError):
            session.execute_raw("GET GAMESTATE").result(timeout=1)
        result = session.execute_raw("GET GAMESTATE").result(timeout=1)

        self.assertEqual(("GAME",), result.replies)
        self.assertTrue(timed_out.closed)
        self.assertFalse(replacement.closed)
        self.assertTrue(session.connected)

    def test_typed_query_parses_result_and_updates_owned_snapshot(self):
        transport = ScriptedTransport(
            [
                server_frame(b"H" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"Current State = GAME\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)

        result = session.execute(AdminCommands.game_state()).result(timeout=1)

        self.assertEqual(AdminOperation.GET_GAMESTATE, result.operation)
        self.assertEqual("GAME", result.value)
        self.assertTrue(result.accepted)
        self.assertEqual("GAME", session.snapshot.game_state)
        self.assertEqual(1, session.snapshot.revision)

    def test_retail_error_is_a_result_and_does_not_poison_the_session(self):
        transport = ScriptedTransport(
            [
                server_frame(b"I" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"ERROR unavailable\x00"),
                server_frame(b"Current State = GAME\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)

        rejected = session.execute(AdminCommands.game_settings())
        following = session.execute(AdminCommands.game_state())

        rejected_result = rejected.result(timeout=1)
        self.assertFalse(rejected_result.accepted)
        self.assertIsNone(rejected_result.value)
        self.assertEqual("GAME", following.result(timeout=1).value)
        self.assertTrue(session.connected)

    def test_parse_error_fails_only_that_request_and_keeps_the_connection(self):
        # 2.10.1: before this, a reply the parser could not read closed the
        # transport and failed every queued poll, so one odd map title made
        # WolfRAT reconnect every 3 s (TK - Hilltop 2024, 2026-10-19).
        transport = ScriptedTransport(
            [
                server_frame(b"J" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"Current State = GAME\x00"),
                server_frame(b"Current State = MENUS\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)

        with patch.object(
            type(AdminCommands.game_state()),
            "parse",
            side_effect=[ValueError("odd row"), "MENUS"],
        ):
            unreadable = session.execute(AdminCommands.game_state())
            following = session.execute(AdminCommands.game_state())
            with self.assertRaises(ValueError) as caught:
                unreadable.result(timeout=1)
            self.assertIn("connection kept", str(caught.exception))
            self.assertEqual("MENUS", following.result(timeout=1).value)
        self.assertTrue(session.connected)
        self.assertFalse(transport.closed)

    # Pattern 8 (review 2026-12-15): the session's revision check was switched
    # off on purpose in v2.5.0 (c8e8a6a): the revision is one counter for the
    # whole session, so every 5 s poll made every held row "stale".  The
    # identity rules now live in ServerManager (protocol.py): a player by id +
    # name, a queue row by index + file.  These three tests used to expect the
    # old check; they now pin what the session does today, and the rules
    # themselves are tested in test_server_manager.py and below.

    def test_session_sends_a_player_held_from_an_older_list(self):
        """A newer PLAYER LIST with the same id + name does not make a held
        player unusable: that false 'stale identity' is what broke every
        command in 2.5.0."""
        transport = ScriptedTransport(
            [
                server_frame(b"J" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"Alice\t7\t1\x00"),
                server_frame(b"Alice\t7\t2\x00"),
                server_frame(b"OK - Player Killed.\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)

        session.execute(AdminCommands.players()).result(timeout=1)
        held_alice = session.snapshot.players[0]
        session.execute(AdminCommands.players()).result(timeout=1)
        self.assertEqual(
            (held_alice.server_id, held_alice.name),
            (session.snapshot.players[0].server_id, session.snapshot.players[0].name),
        )

        accepted = session.execute(AdminCommands.kill(held_alice)).result(timeout=1)
        self.assertTrue(accepted.accepted)
        self.assertEqual(4, len(transport.sent))

    def test_manager_refuses_a_held_player_whose_slot_now_has_another_name(self):
        """Today's player rule: id + name.  Checked before any bytes go out."""
        from tests.test_server_manager import FakeSession
        from wolfrat.admin_commands import PlayerEntry
        from wolfrat.protocol import ServerManager

        sessions = []

        def factory(*args, **kwargs):
            sessions.append(FakeSession(*args, **kwargs))
            return sessions[-1]

        manager = ServerManager(session_factory=factory, verification_attempts=1,
                                verification_delay=0)
        self.addCleanup(manager.disconnect)
        self.assertTrue(manager.connect("127.0.0.1", 4000, "admin", "pw")[0])
        manager.stop_polling()
        session = sessions[-1]
        held = manager.player_entries[1]                 # Alice, id 12
        session.snapshot = replace(
            session.snapshot,
            players=(session.snapshot.players[0], PlayerEntry(12, "Bob", 2)),
        )
        session.specs.clear()

        with self.assertRaisesRegex(ValueError, "Alice.*Bob"):
            manager.kill_player(held)
        self.assertEqual([], session.specs)

    def test_manager_refuses_a_queue_row_whose_file_changed(self):
        """Today's map rule: queue index + file name."""
        from tests.test_server_manager import FakeSession
        from wolfrat.admin_commands import MissionEntry
        from wolfrat.protocol import ServerManager

        sessions = []

        def factory(*args, **kwargs):
            sessions.append(FakeSession(*args, **kwargs))
            return sessions[-1]

        manager = ServerManager(session_factory=factory, verification_attempts=1,
                                verification_delay=0)
        self.addCleanup(manager.disconnect)
        self.assertTrue(manager.connect("127.0.0.1", 4000, "admin", "pw")[0])
        manager.stop_polling()
        session = sessions[-1]
        held = manager.mission_entries[0]                # 4: CP08.BMS
        session.snapshot = replace(session.snapshot,
                                   missions=(MissionEntry(4, "AS-OTHER.BMS"),))
        session.specs.clear()

        with self.assertRaisesRegex(ValueError, "CP08.BMS.*AS-OTHER.BMS"):
            manager.remove_mission(held)
        self.assertEqual([], session.specs)

    def test_raw_read_does_not_invalidate_authoritative_identities(self):
        transport = ScriptedTransport(
            [
                server_frame(b"S" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"Alice\t7\t1\x00"),
                server_frame(b"Current State = GAME\x00"),
                server_frame(b"OK - Player Killed.\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)

        session.execute(AdminCommands.players()).result(timeout=1)
        alice = session.snapshot.players[0]
        session.execute_raw("GET GAMESTATE").result(timeout=1)
        result = session.execute(AdminCommands.kill(alice)).result(timeout=1)

        self.assertTrue(result.accepted)
        self.assertEqual(4, len(transport.sent))

    def test_non_nul_retail_reply_fails_closed(self):
        transport = ScriptedTransport(
            [
                server_frame(b"L" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"not terminated"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.25,
        )
        self.addCleanup(session.close)

        with self.assertRaises(RetailProtocolError):
            session.execute_raw("GET GAMESTATE").result(timeout=1)
        self.assertTrue(transport.closed)
        self.assertFalse(session.connected)

    def test_cancelling_a_submitted_future_does_not_poison_the_session(self):
        transport = ScriptedTransport(
            [
                server_frame(b"M" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.5,
        )
        self.addCleanup(session.close)

        cancelled = session.execute_raw("GET GAMESTATE")
        following = session.execute_raw("PLAYER LIST")
        transport.wait_for_sends(2)
        self.assertTrue(cancelled.cancel())

        transport.queue(server_frame(b"GAME\x00"))
        transport.wait_for_sends(3)
        transport.queue(server_frame(b"Alice\t7\t1\x00"))

        self.assertTrue(cancelled.cancelled())
        self.assertEqual(("Alice\t7\t1",), following.result(timeout=1).replies)
        self.assertTrue(session.connected)

    def test_cancelling_queued_work_prevents_its_command_from_being_sent(self):
        transport = ScriptedTransport(
            [
                server_frame(b"N" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.5,
        )
        self.addCleanup(session.close)

        blocker = session.execute_raw("GET GAMESTATE")
        transport.wait_for_sends(2)
        cancelled = session.execute_raw("PLAYER KILL 12")
        self.assertTrue(cancelled.cancel())
        following = session.execute_raw("CHAT GET")

        transport.queue(server_frame(b"GAME\x00"))
        transport.wait_for_sends(3)
        transport.queue(server_frame(b"\x00"))

        self.assertEqual(("GAME",), blocker.result(timeout=1).replies)
        self.assertTrue(cancelled.cancelled())
        self.assertEqual(("",), following.result(timeout=1).replies)
        commands = [
            packet[8:-1].decode("ascii")
            for packet in transport.sent[1:]
        ]
        self.assertEqual(["GET GAMESTATE", "CHAT GET"], commands)

    def test_interactive_work_overtakes_queued_background_reads(self):
        transport = ScriptedTransport(
            [
                server_frame(b"O" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.5,
        )
        self.addCleanup(session.close)

        blocker = session.execute_raw("GET GAMESTATE")
        transport.wait_for_sends(2)
        background = session.execute(
            AdminCommands.players(),
            priority=RequestPriority.BACKGROUND,
            coalesce_key=AdminOperation.PLAYER_LIST,
        )
        interactive = session.execute(AdminCommands.weapons())

        transport.queue(server_frame(b"GAME\x00"))
        transport.wait_for_sends(3)
        self.assertEqual(
            "WEAPON LIST",
            transport.sent[2][8:-1].decode("ascii"),
        )
        transport.queue(server_frame(b"  3.  ALWAYS\tWPN_colt45\x00"))
        transport.wait_for_sends(4)
        transport.queue(server_frame(b"NAME\t #\tTEAM\x00"))

        blocker.result(timeout=1)
        self.assertEqual(3, interactive.result(timeout=1).value[0].admdef_id)
        self.assertEqual((), background.result(timeout=1).value)

    def test_duplicate_background_reads_are_coalesced(self):
        transport = ScriptedTransport(
            [
                server_frame(b"P" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.5,
        )
        self.addCleanup(session.close)

        blocker = session.execute_raw("GET GAMESTATE")
        transport.wait_for_sends(2)
        first = session.execute(
            AdminCommands.players(),
            priority=RequestPriority.BACKGROUND,
            coalesce_key=AdminOperation.PLAYER_LIST,
        )
        duplicate = session.execute(
            AdminCommands.players(),
            priority=RequestPriority.BACKGROUND,
            coalesce_key=AdminOperation.PLAYER_LIST,
        )

        transport.queue(server_frame(b"GAME\x00"))
        transport.wait_for_sends(3)
        transport.queue(server_frame(b"NAME\t #\tTEAM\x00"))

        blocker.result(timeout=1)
        self.assertEqual((), first.result(timeout=1).value)
        self.assertEqual((), duplicate.result(timeout=1).value)
        commands = [
            packet[8:-1].decode("ascii")
            for packet in transport.sent[1:]
        ]
        self.assertEqual(["GET GAMESTATE", "PLAYER LIST"], commands)

    def test_completion_callback_can_queue_a_fresh_coalesced_read(self):
        transport = ScriptedTransport(
            [
                server_frame(b"Q" * 32 + b"\x00"),
                server_frame(b"User logged in\x00"),
                server_frame(b"NAME\t #\tTEAM\x00"),
            ]
        )
        session = RetailAdminSession(
            "127.0.0.1",
            username="admin",
            password="secret",
            transport_factory=lambda: transport,
            timeout=0.5,
        )
        self.addCleanup(session.close)
        followups = []

        first = session.execute(
            AdminCommands.players(),
            priority=RequestPriority.BACKGROUND,
            coalesce_key=AdminOperation.PLAYER_LIST,
        )
        first.add_done_callback(
            lambda _done: followups.append(
                session.execute(
                    AdminCommands.players(),
                    priority=RequestPriority.BACKGROUND,
                    coalesce_key=AdminOperation.PLAYER_LIST,
                )
            )
        )
        transport.wait_for_sends(3)
        transport.queue(server_frame(b"NAME\t #\tTEAM\x00"))

        self.assertEqual((), first.result(timeout=1).value)
        self.assertEqual((), followups[0].result(timeout=1).value)
        commands = [
            packet[8:-1].decode("ascii")
            for packet in transport.sent[1:]
        ]
        self.assertEqual(["PLAYER LIST", "PLAYER LIST"], commands)


class LinkFixesTests(unittest.TestCase):
    """Review 2026-12-15 (core-link): the admin link's own faults."""

    @staticmethod
    def _session(transport, **kwargs):
        kwargs.setdefault("timeout", 0.25)
        return RetailAdminSession("127.0.0.1", username="admin", password="secret",
                                  transport_factory=lambda: transport, **kwargs)

    def test_one_deadline_for_a_whole_answer(self):
        """A byte every 0.1 s (each read well inside its own 0.25 s) used to
        be waited out however long it took (core fault 21)."""
        # Deterministic (tabs-server, 2026-12-16): the session runs on a fake
        # clock and each reply byte is there at once but costs 0.125 s of it
        # (exact in binary, so the count below cannot drift by one).
        # The old version trickled real bytes from a thread with sleep(0.1):
        # in the last 0.1 s before the deadline the session reads with
        # wait = time left, so whether that read timed out in the fake
        # transport ('scripted receive timed out') or the next loop saw the
        # deadline ('answer took over') was down to thread timing (failed
        # 3 of 6 runs on dfefb4a).
        reply = server_frame(b"GAME\x00")
        now = [1000.0]

        class Trickle(ScriptedTransport):
            def sendall(self, data):
                super().sendall(data)
                if len(self.sent) == 2:          # login, then the command
                    self.queue(*(bytes([byte]) for byte in reply))

            def recv(self, size, timeout):
                chunk = super().recv(size, timeout)
                if len(self.sent) >= 2:          # a reply byte: 0.125 s each
                    self.reads.append(timeout)
                    now[0] += 0.125
                return chunk

        transport = Trickle([server_frame(b"D" * 32 + b"\x00"),
                             server_frame(b"User logged in\x00")])
        transport.reads = []
        session = self._session(transport, answer_deadline=0.5, clock=lambda: now[0])
        self.addCleanup(session.close)

        with self.assertRaises(TimeoutError) as caught:
            session.execute_raw("GET GAMESTATE").result(timeout=5)
        self.assertIn("answer took over", str(caught.exception))
        # Every read was well inside its own 0.25 s, yet the answer stopped
        # at the 0.5 s deadline: four bytes of the frame, not all of it.
        self.assertTrue(all(wait > 0 for wait in transport.reads))
        self.assertEqual(4, len(transport.reads))
        self.assertLess(len(transport.reads), len(reply))

    def test_an_answer_nobody_asked_for_drops_the_link_before_sending(self):
        """One extra answer would hand every later answer to the wrong
        caller for good; the command is not sent and says so."""
        transport = ScriptedTransport([server_frame(b"S" * 32 + b"\x00"),
                                       server_frame(b"User logged in\x00"),
                                       server_frame(b"GAME\x00")])
        waiting = [False]
        transport.pending_bytes = lambda: waiting[0]
        session = self._session(transport)
        self.addCleanup(session.close)
        self.assertEqual("GAME", session.execute_raw("GET GAMESTATE").result(timeout=1).replies[0])

        waiting[0] = True                       # a stray frame is sitting there
        with self.assertRaises(StrayReplyError) as caught:
            session.execute_raw("PLAYER LIST").result(timeout=1)
        self.assertIsInstance(caught.exception, RequestNotSentError)
        self.assertEqual(2, len(transport.sent))  # auth + GET GAMESTATE only
        self.assertTrue(transport.closed)

    def test_socket_transport_sees_waiting_bytes(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        transport = SocketTransport()
        self.addCleanup(transport.close)
        transport.connect("127.0.0.1", server.getsockname()[1], 2)
        peer, _ = server.accept()
        self.addCleanup(peer.close)
        self.assertFalse(transport.pending_bytes())
        peer.sendall(b"x")
        deadline = time.monotonic() + 2
        while not transport.pending_bytes() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(transport.pending_bytes())
        self.assertEqual(b"x", transport.recv(1, 1))  # a peek, not a read

    def test_a_login_with_no_answer_is_not_called_a_wrong_password(self):
        """JO CLOSES the connection on a bad login (live exe 0x406FCC); a
        login with no answer at all is a busy server (2.10.45 called it a
        wrong password)."""
        transport = ScriptedTransport([server_frame(b"W" * 32 + b"\x00")])
        session = self._session(transport, timeout=0.05)
        self.addCleanup(session.close)
        with self.assertRaises(TimeoutError) as caught:
            session.execute_raw("GET GAMESTATE").result(timeout=2)
        self.assertNotIsInstance(caught.exception, LoginRejectedError)

    def test_a_login_the_server_closes_on_is_a_wrong_password(self):
        class ClosesAfterLogin(ScriptedTransport):
            def recv(self, size, timeout):
                if not self._incoming:
                    return b""               # the server closed the socket
                return super().recv(size, timeout)

        transport = ClosesAfterLogin([server_frame(b"W" * 32 + b"\x00")])
        session = self._session(transport, timeout=0.5)
        self.addCleanup(session.close)
        with self.assertRaises(LoginRejectedError) as caught:
            session.execute_raw("GET GAMESTATE").result(timeout=2)
        self.assertIn("user name / password", str(caught.exception))

    def test_a_password_the_game_cannot_take_is_refused_at_once(self):
        for password in ("pässword", "x" * 33, "x" * 32):
            with self.assertRaises(BadCredentialError):
                RetailAdminSession("127.0.0.1", username="admin", password=password)
            with self.assertRaises(ValueError):           # still a ValueError for old callers
                RetailAdminSession("127.0.0.1", username="admin", password=password)

    def test_a_managed_session_does_not_log_in_again_by_itself(self):
        """After a drop, a chat line or a poll used to log in again behind the
        Server tab's back (Server 17); the tab's reconnect now does it."""
        first = ScriptedTransport([server_frame(b"A" * 32 + b"\x00"),
                                   server_frame(b"User logged in\x00"),
                                   server_frame(b"GAME\x00")])
        spare = ScriptedTransport([server_frame(b"B" * 32 + b"\x00"),
                                   server_frame(b"User logged in\x00"),
                                   server_frame(b"GAME\x00")])
        transports = iter((first, spare))
        session = RetailAdminSession("127.0.0.1", username="admin", password="secret",
                                     transport_factory=lambda: next(transports), timeout=0.05)
        self.addCleanup(session.close)
        session.execute_raw("GET GAMESTATE").result(timeout=1)
        session.stay_down_after_drop()
        with self.assertRaises(TimeoutError):          # the drop
            session.execute_raw("PLAYER LIST").result(timeout=2)
        self.assertFalse(session.connected)
        with self.assertRaises(RequestNotSentError):
            session.execute_raw("CHAT SEND hi").result(timeout=1)
        self.assertEqual([], spare.sent)               # no second login
        self.assertFalse(session.connected)


if __name__ == "__main__":
    unittest.main()
