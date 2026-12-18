from http.client import HTTPConnection
from http.server import HTTPServer
import json
import threading
import unittest
from unittest.mock import patch

from foundry_rag.release_reranker import MODEL, checked_scores, https_ranker, scorer_handler
from foundry_rag.rerank import RerankUnavailable

TOKEN = "A" * 43
INPUT = {"model": MODEL, "pairs": [["q", "evidence"], ["q", "other"]]}


class ScorerBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.seen = []
        def score(pairs):
            self.seen.extend(pairs)
            return [1.0, -2.0]
        self.server = HTTPServer(("127.0.0.1", 0), scorer_handler(score, TOKEN))
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02})
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)

    def call(self, body=INPUT, credential=TOKEN):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            conn.request("POST", "/v1/score", json.dumps(body),
                         {"Authorization": "Bearer " + credential, "Content-Type": "application/json"})
            res = conn.getresponse()
            return res.status, json.loads(res.read())
        finally:
            conn.close()

    def test_authorized_pairs_preserve_order(self):
        self.assertEqual(self.call(), (200, {"model": MODEL, "scores": [1.0, -2.0]}))
        self.assertEqual(self.seen, [("q", "evidence"), ("q", "other")])

    def test_unauthorized_or_invalid_data_never_reach_model(self):
        for body, credential, status in [
            (INPUT, "B" * 43, 401),
            ({**INPUT, "model": "unknown"}, TOKEN, 400),
            ({**INPUT, "pairs": [["q", "e"]] * 17}, TOKEN, 400),
            ({**INPUT, "pairs": [["x" * 2049, "e"]]}, TOKEN, 400),
            ({**INPUT, "pairs": [["q", ""]]}, TOKEN, 400),
        ]:
            with self.subTest(status=status, body_type=type(body)):
                self.assertEqual(self.call(body, credential)[0], status)
        self.assertEqual(self.seen, [])

    def test_scores_reject_count_mismatch_and_nonfinite(self):
        for output in ([], [True], [float("nan")], [float("inf")], [10**400]):
            with self.assertRaises(ValueError):
                checked_scores(output, 1)


class ScorerClientTests(unittest.TestCase):
    def test_credential_and_operator_https_origin_required(self):
        for origin in ("http://scorer.invalid", "https://u:p@scorer.invalid",
                       "https://scorer.invalid/other", "https://scorer.invalid/?x=1"):
            with self.assertRaises(ValueError):
                https_ranker(origin, TOKEN)
        with self.assertRaises(ValueError):
            https_ranker("https://scorer.invalid", "")

    @patch("foundry_rag.release_reranker.HTTPSConnection")
    def test_model_binding_and_no_redirect(self, connection):
        ranker = https_ranker("https://scorer.internal:443", TOKEN)
        result = connection.return_value.getresponse.return_value
        result.status = 302
        with self.assertRaises(RerankUnavailable):
            ranker.score_pairs((("q", "e"),), model_version=MODEL, timeout_seconds=2)
        connection.assert_called_once_with("scorer.internal", 443, timeout=2)
        connection.return_value.request.assert_called_once()
        result.status = 200
        result.getheader.return_value = "application/json"
        result.read.return_value = json.dumps({"model": "not-the-pinned-model", "scores": [1]}).encode()
        with self.assertRaises(RerankUnavailable):
            ranker.score_pairs((("q", "e"),), model_version=MODEL, timeout_seconds=2)
        result.read.return_value = json.dumps({"model": MODEL, "scores": [1]}).encode()
        self.assertEqual(ranker.score_pairs((("q", "e"),), model_version=MODEL, timeout_seconds=2), [1])
