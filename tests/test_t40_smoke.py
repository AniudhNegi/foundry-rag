from datetime import datetime, timedelta, timezone
from io import BytesIO
import unittest
from unittest.mock import Mock

from foundry_rag.t22_loopback import app
from foundry_rag.t40_smoke import EXPECTED_TEXT, SUBSCRIPTION, StagingConsole, check_target, make_pdf


class TestT40Smoke(unittest.TestCase):
    run_id = "synthetic40"
    group = "fdrt40-synthetic40-proof"
    name = "fdrt40-synthetic40-api"
    host = name + ".internal.test.uksouth.azurecontainerapps.io"

    def row(self):
        root = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{self.group}/providers/Microsoft.App"
        return {
            "id": f"{root}/containerApps/{self.name}",
            "location": "UK South",
            "properties": {
                "environmentId": f"{root}/managedEnvironments/fdrt40-{self.run_id}",
                "configuration": {"ingress": {"external": False, "allowInsecure": False, "fqdn": self.host}},
            },
            "tags": {"purpose": "foundry-rag-synthetic-t40", "smokeRun": self.run_id,
                     "expiresUtc": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()},
        }

    def test_console_scope_does_not_allow_other_groups_or_public_hosts(self):
        open_console = Mock()
        relay = StagingConsole(self.run_id, self.host, connect=open_console)
        relay.connect(self.host, self.name)
        actual = open_console.call_args
        self.assertEqual(actual.kwargs["group"], self.group)
        self.assertEqual(actual.kwargs["python_executable"], "python3")
        actual.kwargs["check_app"](self.row())
        for host in (self.host.replace(".internal.", "."), self.host.replace(self.run_id, "different40"),
                     self.host.replace(".io", ".io.invalid")):
            with self.assertRaises(ValueError):
                StagingConsole(self.run_id, host)
        row = self.row()
        row["properties"]["configuration"]["ingress"]["external"] = True
        with self.assertRaises(ValueError):
            check_target(row, group=self.group, name=self.name, host=self.host, run=self.run_id)

    def test_generated_pdf_is_the_only_upload_forwarded(self):
        fixture = make_pdf(EXPECTED_TEXT)
        id_string = "12345678-1234-1234-1234-123456789012"
        connection = Mock()
        connection.getresponse.return_value.status = 202
        connection.getresponse.return_value.read.return_value = b'{"status":"pending"}'
        connect = Mock(return_value=connection)
        serve = app(id_string, id_string, id_string, connect, synthetic_fixture=fixture)

        def invoke(path, method, data=b""):
            env = {"HTTP_HOST": "localhost:8765", "HTTP_ORIGIN": "http://localhost:8765",
                   "PATH_INFO": path, "REQUEST_METHOD": method, "CONTENT_LENGTH": str(len(data)),
                   "CONTENT_TYPE": "application/pdf", "wsgi.input": BytesIO(data),
                   "HTTP_AUTHORIZATION": "Bearer fixture.header.signature"}
            start = Mock()
            result = b"".join(serve(env, start))
            return start.call_args.args[0].split()[0], result

        self.assertEqual(invoke("/synthetic-fixture.pdf", "GET"), ("200", fixture))
        upload = "/v1/collections/synthetic-t22/uploads"
        self.assertEqual(invoke(upload, "POST", make_pdf("User data is not accepted."))[0], "403")
        connect.assert_not_called()
        self.assertEqual(invoke(upload, "POST", fixture)[0], "202")
        self.assertEqual(connection.request.call_args.kwargs["body"], fixture)
