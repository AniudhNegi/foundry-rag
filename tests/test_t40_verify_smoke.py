import hashlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from foundry_rag.t40_smoke import EXPECTED_TEXT, make_pdf  # noqa: E402
from t40_verify_smoke import verify  # noqa: E402


class TestT40OperationalSmoke(unittest.TestCase):
    def setUp(self):
        self.run, self.pin = "localt40", "e" * 64
        source, evidence, version = "a" * 64, "b" * 64, "2026-12-20T02:48:11.4386572Z"
        uri = f"/v1/collections/synthetic-t22/sources/{source}/citations/{evidence}"
        self.record = {
            "run": self.run, "manifest_sha256": self.pin,
            "uploaded_pdf_sha256": hashlib.sha256(make_pdf(EXPECTED_TEXT)).hexdigest(),
            "upload_http": 201, "status_http": 200, "status": "ready", "source_id": source,
            "source_version": version, "unauthenticated_backend_http": 401, "answer_http": 200,
            "answer": {"abstained": False, "claims": [{
                "quote": EXPECTED_TEXT, "locator": {"page": 2}, "version": version, "citation_url": uri,
            }]},
            "citation_path": uri, "citation_http": 200,
            "citation": {"locator": {"page": 2}, "version": version, "text": EXPECTED_TEXT},
            "query_trace_id": "c" * 32, "successful_query_stages": ["query", "generate", "rerank", "retrieve"],
        }

    def test_exact_fixture_and_version_and_trace(self):
        self.assertEqual(verify(self.record, self.run, self.pin)["citation_page"], 2)

    def test_abstention_cross_version_and_missing_rerank_fail(self):
        self.record["answer"]["abstained"] = True
        with self.assertRaisesRegex(ValueError, "missing authorized answer"):
            verify(self.record, self.run, self.pin)
        self.record["answer"]["abstained"] = False
        correct = self.record["citation"]["version"]
        self.record["citation"]["version"] = "different"
        with self.assertRaisesRegex(ValueError, "page-2 preview"):
            verify(self.record, self.run, self.pin)
        self.record["citation"]["version"] = correct
        self.record["successful_query_stages"].remove("rerank")
        with self.assertRaisesRegex(ValueError, "lacks a required"):
            verify(self.record, self.run, self.pin)
