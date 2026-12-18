import importlib
import io
from pathlib import Path
import sys
import tempfile
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock

from foundry_rag.t22_loopback import PrivateConnection, app


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
deadline = importlib.import_module("t22_deadline")
sys.path.pop(0)

TENANT = "00000000-0000-0000-0000-000000000001"
CLIENT = "00000000-0000-0000-0000-000000000002"
API = "00000000-0000-0000-0000-000000000003"
SOURCE = "/v1/collections/synthetic-t22/sources/" + "a" * 64
TEST_ENV = {"HTTP_HOST": "localhost:8765", "REQUEST_METHOD": "GET",
            "HTTP_AUTHORIZATION": "Bearer test.test.test"}


class LoopbackTests(unittest.TestCase):
    def test_real_signin_page_never_asks_to_paste_tokens(self):
        response = Mock()
        page = b"".join(app(TENANT, CLIENT, API)(
            {**TEST_ENV, "PATH_INFO": "/auth/callback", "HTTP_SEC_FETCH_SITE": "cross-site"}, response))
        root = app(TENANT, CLIENT, API)(
            {**TEST_ENV, "PATH_INFO": "/", "HTTP_SEC_FETCH_SITE": "cross-site"}, response)
        self.assertEqual(root, [page])
        self.assertIn(b"Sign in to Entra", page)
        self.assertNotIn(b'input type="password"', page)
        self.assertIn(b"/assets/t22-signin.js", page)
        self.assertNotIn(b"Bearer ", page)
        self.assertIn(b"Sign-in check only.", page)
        self.assertIn(b'id="upload" disabled', page)
        self.assertIn(b'id="check" disabled', page)
        self.assertIn("https://login.microsoftonline.com", dict(response.call_args.args[1])["Content-Security-Policy"])

    def test_relay_forwards_bearer_only_to_an_allowed_synthetic_path(self):
        conn, response = Mock(), Mock()
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.return_value = b'{"status":"ready"}'
        server = app(TENANT, CLIENT, API, connect=lambda: conn)
        page = b"".join(server({**TEST_ENV, "PATH_INFO": "/"}, response))
        self.assertNotIn(b'id="upload" disabled', page)
        self.assertNotIn(b"Sign-in check only.", page)
        self.assertEqual(server({**TEST_ENV, "PATH_INFO": SOURCE + "/status"}, response),
                         [b'{"status":"ready"}'])
        conn.request.assert_called_once_with("GET", SOURCE + "/status", body=None,
                                             headers={"Authorization": "Bearer test.test.test"})
        conn.close.assert_called_once()

    def test_block_wrong_host_origin_collection_query_and_missing_token(self):
        connect, response = Mock(), Mock()
        server = app(TENANT, CLIENT, API, connect=connect)
        for extra, expected in [
            ({"HTTP_HOST": "untrusted.example"}, "403"),
            ({"HTTP_ORIGIN": "https://untrusted.example"}, "403"),
            ({"HTTP_SEC_FETCH_SITE": "cross-site"}, "403"),
            ({"PATH_INFO": SOURCE.replace("synthetic-t22", "other") + "/status"}, "404"),
            ({"QUERY_STRING": "forward=https://untrusted.example"}, "404"),
            ({"HTTP_AUTHORIZATION": ""}, "401"),
        ]:
            server({**TEST_ENV, "PATH_INFO": SOURCE + "/status", **extra}, response)
            self.assertTrue(response.call_args.args[0].startswith(expected))
        connect.assert_not_called()

    def test_connection_startup_failure_is_redacted_and_returns_one_response(self):
        response = Mock()
        server = app(TENANT, CLIENT, API, connect=Mock(side_effect=OSError("private provider details")))
        body = server({**TEST_ENV, "PATH_INFO": SOURCE + "/status"}, response)
        self.assertEqual(body, [b'{"error":"private API unavailable"}'])
        response.assert_called_once()
        self.assertEqual(response.call_args.args[0], "502 Bad Gateway")

    def test_close_failure_preserves_success_and_redacted_request_failure(self):
        for request_error in (None, OSError("private provider details")):
            with self.subTest(request_error=type(request_error).__name__):
                conn, response = Mock(), Mock()
                conn.request.side_effect = request_error
                conn.getresponse.return_value.status = 200
                conn.getresponse.return_value.read.return_value = b'{"status":"ready"}'
                conn.close.side_effect = RuntimeError("private close details")
                server = app(TENANT, CLIENT, API, connect=lambda: conn)
                body = server({**TEST_ENV, "PATH_INFO": SOURCE + "/status"}, response)
                response.assert_called_once()
                self.assertEqual(response.call_args.args[0], "502 Bad Gateway" if request_error else "200 OK")
                self.assertEqual(body, [b'{"error":"private API unavailable"}' if request_error
                                        else b'{"status":"ready"}'])
                conn.close.assert_called_once()

    def test_relay_requires_private_vnet_ip_and_exact_azure_hostname(self):
        host = "fdrt22-mock22-api.test.uksouth.azurecontainerapps.io"
        PrivateConnection(host, "10.53.0.12").close()
        with self.assertRaises(ValueError):
            PrivateConnection(host, "203.0.113.2")
        with self.assertRaises(ValueError):
            PrivateConnection("untrusted.example", "10.53.0.12")

    def test_incomplete_upload_never_reaches_network(self):
        conn, response = Mock(), Mock()
        server = app(TENANT, CLIENT, API, connect=conn)
        server({**TEST_ENV, "PATH_INFO": "/v1/collections/synthetic-t22/uploads",
                "REQUEST_METHOD": "POST", "CONTENT_LENGTH": "9", "CONTENT_TYPE": "application/pdf",
                "wsgi.input": io.BytesIO(b"short")}, response)
        self.assertTrue(response.call_args.args[0].startswith("400"))
        conn.assert_not_called()


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 17, 20, tzinfo=timezone.utc)
        self.run = deadline.Run.new("mock22", self.start, "a" * 32, self.start + timedelta(hours=2))

    def test_absolute_boundaries_and_clock_rollback(self):
        self.assertEqual(self.run.phase(self.start - timedelta(seconds=1)), "cleanup-clock-rollback")
        self.assertEqual(self.run.phase(self.start + timedelta(hours=2, minutes=44)), "test")
        self.assertEqual(self.run.phase(self.start + deadline.CLEANUP_AFTER), "cleanup")
        self.assertEqual(self.run.phase(self.start + deadline.EXPIRE_AFTER), "overdue-cleanup")

    def test_reject_missing_or_late_wake_and_record_cannot_overwrite(self):
        for watch, at in [("", self.start + timedelta(minutes=10)),
                          ("a" * 32, self.start + timedelta(hours=3))]:
            with self.assertRaises(ValueError):
                deadline.Run.new("mock22", self.start, watch, at)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "run.json"
            self.run.write_once(target)
            self.assertEqual(deadline.Run.read(target), self.run)
            with self.assertRaises(FileExistsError):
                self.run.write_once(target)

    def test_shorter_windows_round_trip_without_extending_the_maximum(self):
        run = deadline.Run.new("mock22", self.start, "a" * 32, self.start + timedelta(minutes=45),
                               cleanup_after=timedelta(minutes=45), expire_after=timedelta(minutes=90))
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "run.json"
            run.write_once(target)
            self.assertEqual(deadline.Run.read(target), run)
        self.assertEqual(run.phase(self.start + timedelta(minutes=90)), "overdue-cleanup")

    def test_reject_extended_or_inverted_windows(self):
        for cleanup, expires in ((timedelta(minutes=45), timedelta(hours=5)),
                                 (timedelta(hours=3), timedelta(hours=4)),
                                 (timedelta(minutes=90), timedelta(minutes=45))):
            with self.assertRaises(ValueError):
                deadline.Run.new("mock22", self.start, "a" * 32, self.start + timedelta(minutes=10),
                                 cleanup_after=cleanup, expire_after=expires)

    def test_cleanup_fails_on_ownership_or_inventory_mismatch(self):
        r = self.run
        path = f"/subscriptions/{r.subscription}/resourceGroups/{r.resource_group}"
        resource = path + "/providers/Microsoft.App/containerApps/fdrt22-mock22-api"
        stack = {
            "id": path + "/providers/Microsoft.Resources/deploymentStacks/" + r.stack,
            "tags": {"smokeRun": r.run_id, "purpose": "foundry-rag-synthetic-t22", "expiresUtc": r.expires},
            "properties": {"resources": [{"id": resource}]},
        }
        with self.assertRaises(ValueError):
            r.cleanup_command(stack, [resource], self.start)
        when = self.start + deadline.CLEANUP_AFTER
        with self.assertRaises(ValueError):
            r.cleanup_command({**stack, "tags": {}}, [resource], when)
        with self.assertRaises(ValueError):
            r.cleanup_command(stack, [resource + "-other"], when)
        command = r.cleanup_command(stack, [resource], when)
        self.assertIn("deleteResources", command)
        self.assertNotIn("--no-wait", command)


class NetworkContractTests(unittest.TestCase):
    def test_enabled_deny_namespace_has_an_explicit_selected_network(self):
        import json
        import shutil
        import subprocess
        binary = shutil.which("bicep") or str(Path.home() / ".azure/bin/bicep")
        if not Path(binary).is_file():
            self.skipTest("offline Bicep compiler unavailable")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "compiled.json"
            root = Path(__file__).resolve().parents[1]
            subprocess.run([binary, "build", str(root / "infra/t22-smoke/main.bicep"),
                            "--outfile", str(output)], check=True, capture_output=True)
            template = json.loads(output.read_text())
        def resources(node):
            for resource in node.get("resources", []):
                yield resource
                yield from resources(resource.get("properties", {}).get("template", {}))
        all_resources = list(resources(template))
        rules, = [r["properties"] for r in all_resources if r["type"] == "Microsoft.ServiceBus/namespaces/networkRuleSets"]
        if rules["publicNetworkAccess"] == "Enabled" and rules["defaultAction"] == "Deny":
            self.assertTrue(rules["ipRules"] or rules["virtualNetworkRules"],
                            "Service Bus rejects empty selected-network rules")
