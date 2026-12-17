"""Synthetic API integration via the actual loopback server process."""

import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from foundry_rag.demo import QUESTION


class LocalQueryApiTests(TestCase):
    def setUp(self):
        src = Path(__file__).resolve().parents[1] / "src"
        self.process = subprocess.Popen(
            [sys.executable, "-m", "foundry_rag", "api", "--port", "0"],
            env=dict(os.environ, PYTHONPATH=str(src)), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        )
        self.addCleanup(self.process.stdout.close)
        self.addCleanup(self.process.stderr.close)
        self.addCleanup(self.stop_server)
        listening = self.process.stdout.readline()
        self.assertIn("listening on", listening)
        self.base = "http://" + listening.strip().rsplit(" ", 1)[-1]

    def stop_server(self):
        self.process.terminate()
        self.process.wait(timeout=5)

    def query(self, question):
        return self.post(json.dumps({"question": question}).encode())

    def post(self, data, content_type="application/json"):
        return Request(self.base + "/v1/demo/query", data=data,
                       headers={"Content-Type": content_type}, method="POST")

    def test_answer_then_resolve_citation(self):
        with urlopen(self.query(QUESTION), timeout=3) as response:
            result = json.load(response)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual((result["mode"], result["status"]), ("synthetic", "answered"))
        claim, = result["claims"]
        self.assertIn("1.29", claim["quote"])
        with urlopen(self.base + claim["citation"], timeout=3) as response:
            self.assertEqual(json.load(response), {
                "mode": "synthetic", "source": "synthetic-pdf", "page": 63,
            })

    def test_unsupported_question_abstains(self):
        with urlopen(self.query("Unknown question"), timeout=3) as response:
            result = json.load(response)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["claims"], [])

    def test_bad_requests_and_unknown_citations(self):
        for request, status in (
            (self.post(b"malformed"), 400),
            (self.query(""), 400),
            (self.post(b'{"question":"hi","scope":"all"}'), 400),
            (self.post(b"{}", "text/plain"), 415),
            (self.post(b" " * 8193), 413),
            (self.base + "/v1/demo/citations/" + "0" * 64, 404),
        ):
            with self.subTest(status=status), self.assertRaises(HTTPError) as result:
                urlopen(request, timeout=3)
            self.assertEqual(result.exception.code, status)
