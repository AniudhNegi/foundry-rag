import unittest

from foundry_rag.demo import run


class OfflineDemoTests(unittest.TestCase):
    def test_end_to_end_fixture_and_preview(self):
        self.assertEqual(run(), {
            "mode": "synthetic", "status": "answered", "quote": "Document D | 1.29",
            "preview_status": "ok", "page": 63,
        })

    def test_abstention_and_revocation(self):
        self.assertEqual(run("Unrelated question")["status"], "insufficient_evidence")
        outcome = run(revoke_preview=True)
        self.assertIsNone(outcome["page"])
        self.assertEqual(outcome["preview_status"], "denied")
