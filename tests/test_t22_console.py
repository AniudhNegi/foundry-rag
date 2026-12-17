"""Keep delegated credentials behind readiness and enforce temporary target boundaries."""

import base64
import json
import unittest
from unittest.mock import Mock

from foundry_rag.t22_console import ConsoleConnection, start_shell


class ConsoleTests(unittest.TestCase):
    host = "fdrt22-mock22-api.test.uksouth.azurecontainerapps.io"
    worker = "fdrt22-mock22-worker"

    def test_shell_command_waits_for_connected_event(self):
        connection = Mock()
        events = []
        frames = iter([b"\x01Connecting...", b"\x01Successfully connected to container: worker"])
        def receive():
            events.append("receive")
            return next(frames)
        connection.recv.side_effect = receive
        connection.send.side_effect = lambda _: events.append("send")
        start_shell(connection, "public command\n")
        self.assertEqual(events, ["receive", "receive", "send", "send"])
        self.assertEqual(connection.send.call_args.args[0], b"\x00\x00public command\n")

    def test_connection_failure_sends_no_command(self):
        connection = Mock()
        connection.recv.return_value = b"\x02connection denied"
        with self.assertRaises(OSError):
            start_shell(connection, "public command")
        connection.send.assert_not_called()

    def test_transport_waits_for_ready_and_returns_bounded_response(self):
        socket = Mock()
        response = json.dumps({"status": 200, "body": base64.b64encode(b'{"status":"ready"}').decode()}).encode()
        socket.recv.side_effect = [b"\x01console information", b"\x00\x01startup\n", b"\x00\x01T22READY\n", b"\x00\x01" + response + b"\n"]
        relay = ConsoleConnection(self.host, self.worker, connect=lambda *_: socket)
        relay.request("GET", "/v1/collections/synthetic-t22/sources/source/status",
                      headers={"Authorization": "Bearer synthetic"})
        payload = json.loads(b"".join(call.args[0][2:] for call in socket.send.call_args_list))
        self.assertEqual(payload["headers"]["Authorization"], "Bearer synthetic")
        result = relay.getresponse()
        self.assertEqual((result.status, result.read()), (200, b'{"status":"ready"}'))
        relay.close()
        socket.disconnect.assert_called_once()

    def test_no_token_sent_when_remote_never_ready_or_channel_fails(self):
        for frames in ([b"\x02error"], [b"\x00\x01banner\n"] * 64, [b"\x00\x01" + b"x" * 9000]):
            socket = Mock()
            socket.recv.side_effect = frames
            relay = ConsoleConnection(self.host, self.worker, connect=lambda *_: socket)
            with self.assertRaises(OSError):
                relay.request("GET", "/v1/collections/synthetic-t22/sources/source/status",
                              headers={"Authorization": "Bearer synthetic"})
            socket.send.assert_not_called()

    def test_reject_cross_run_target_and_arbitrary_route(self):
        with self.assertRaises(ValueError):
            ConsoleConnection(self.host, "fdrt22-other22-worker")
        relay = ConsoleConnection(self.host, self.worker, connect=lambda *_: self.fail("unexpected console"))
        with self.assertRaises(ValueError):
            relay.request("POST", "/v1/collections/private/uploads")

    def test_remote_errors_do_not_expose_console_output(self):
        socket = Mock()
        socket.recv.return_value = b"\x02private provider detail"
        relay = ConsoleConnection(self.host, self.worker, connect=lambda *_: socket)
        relay.socket = socket
        with self.assertRaisesRegex(OSError, "^invalid private console response$"):
            relay.getresponse()
