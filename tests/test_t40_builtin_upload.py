from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import hashlib
import subprocess
import unittest
from foundry_rag.t22_loopback import app
from foundry_rag.t40_smoke import make_pdf, EXPECTED_TEXT

ID = "12345678-1234-1234-1234-123456789012"
FIXTURE = make_pdf(EXPECTED_TEXT)
UPLOAD = "/v1/collections/synthetic-t22/uploads"

def invoke(serve, path, method="GET", payload=b"", token="Bearer fixture.header.signature"):
    start = Mock()
    body = b"".join(serve({"HTTP_HOST":"localhost:8765", "HTTP_ORIGIN":"http://localhost:8765",
        "PATH_INFO":path, "REQUEST_METHOD":method, "CONTENT_LENGTH":str(len(payload)),
        "CONTENT_TYPE":"application/pdf", "wsgi.input":BytesIO(payload),
        "HTTP_AUTHORIZATION":token}, start))
    return start.call_args.args[0].split()[0], body

class TestBuiltInUpload(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.receipt = self.root / "one-attempt"
        self.conn = Mock()
        self.conn.getresponse.return_value.status = 202
        self.conn.getresponse.return_value.read.return_value = b'{"source":"' + b'a'*64 + b'"}'
        self.connect = Mock(return_value=self.conn)
        self.deadline = datetime.now(timezone.utc) + timedelta(minutes=1)

    def serve(self, deadline=None):
        return app(ID, ID, ID, self.connect, synthetic_fixture=FIXTURE,
                   synthetic_cutoff=deadline or self.deadline, synthetic_receipt=self.receipt)

    def test_browser_asset_and_raw_payload(self):
        serve = self.serve()
        _, html = invoke(serve, "/")
        self.assertIn(b'Upload built-in synthetic PDF', html)
        self.assertNotIn(b'type="file"', html)
        _, js = invoke(serve, "/assets/foundry-flow.js")
        self.assertEqual(invoke(serve, "/synthetic-fixture.pdf"), ("200", FIXTURE))
        self.assertEqual(len(FIXTURE), 887)
        self.assertEqual(hashlib.sha256(FIXTURE).hexdigest(), "c82ea3f2a31cfb29b0b7e944e3ae70d4407bf243ccc1678090ed5913ccabde87")
        path = self.root / "flow.js"
        pdf = self.root / "fixture.pdf"
        path.write_bytes(js)
        pdf.write_bytes(FIXTURE)
        subprocess.run(["node", str(Path(__file__).with_name("t40_builtin_upload_fixture.cjs")), str(path), str(pdf)],
                       check=True, timeout=10)
        self.connect.assert_not_called() # Browser JS fixture has no live connection.

    def test_wrong_pdf_and_unsigned_rejected_before_claim(self):
        serve = self.serve()
        self.assertEqual(invoke(serve, UPLOAD, "POST", b"not the fixture")[0], "403")
        self.assertEqual(invoke(serve, UPLOAD, "POST", FIXTURE, "")[0], "401")
        self.assertFalse(self.receipt.exists())
        self.connect.assert_not_called()

    def test_one_request_across_races_and_restart(self):
        serve = self.serve()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: invoke(serve, UPLOAD, "POST", FIXTURE)[0], range(8)))
        self.assertEqual(results.count("202"), 1)
        self.assertEqual(results.count("409"), 7)
        self.assertEqual(invoke(self.serve(), UPLOAD, "POST", FIXTURE)[0], "409")
        self.connect.assert_called_once()
        self.assertEqual(self.conn.request.call_args.kwargs["body"], FIXTURE)
        self.assertEqual(self.conn.request.call_args.kwargs["headers"]["Content-Type"], "application/pdf")

    def test_expired_no_upstream_request(self):
        serve = self.serve(datetime.now(timezone.utc) - timedelta(seconds=1))
        self.assertEqual(invoke(serve, UPLOAD, "POST", FIXTURE)[0], "409")
        self.connect.assert_not_called()

    def test_cutoff_passes_during_connection_setup(self):
        before = datetime.now(timezone.utc)
        after = before + timedelta(minutes=2)
        serve = self.serve(before + timedelta(minutes=1))
        with patch("foundry_rag.t22_loopback.datetime") as clock:
            clock.now.side_effect = [before, before, after]
            self.assertEqual(invoke(serve, UPLOAD, "POST", FIXTURE)[0], "409")
        self.conn.request.assert_not_called()
        self.conn.close.assert_called_once()

    def test_ambiguous_response_cannot_retry(self):
        serve = self.serve()
        self.conn.request.side_effect = OSError("mock transport interrupted")
        self.assertEqual(invoke(serve, UPLOAD, "POST", FIXTURE)[0], "502")
        self.assertEqual(invoke(self.serve(), UPLOAD, "POST", FIXTURE)[0], "409")
        self.connect.assert_called_once()
