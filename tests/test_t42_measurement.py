import unittest

from foundry_rag.load_measurement import p95, summarize


def receipt():
    return {"environment": "local", "commit": "a" * 40, "run": "synthetic-t42",
            "start_ms": 100, "end_ms": 10000, "concurrency": 8,
            "queries": [{"trace_id": format(i + 1, "032x"), "start_ms": 100,
                         "end_ms": 200 + i, "outcome": "ok"} for i in range(8)],
            "ingestions": [{"trace_id": "b" * 32, "version_key": "c" * 64,
                            "start_ms": 200, "end_ms": 800, "modality": "audio", "bytes": 80,
                            "media_ms": 1000, "normal_size_reviewed": True, "outcome": "ready"}],
            "queue_snapshots": [{"at_ms": 200, "depth": 2, "oldest_ms": 50, "dead_letters": 0},
                                {"at_ms": 800, "depth": 0, "oldest_ms": 0, "dead_letters": 0}],
            "cost": {"currency": "INR", "posted_paise": 221309, "unsettled_reserve_paise": 150000,
                     "tax_reserve_paise": 50000, "settled": False}}


class MeasurementTests(unittest.TestCase):
    def test_percentile(self):
        self.assertEqual(p95(range(1, 101)), 95)
        self.assertIsNone(p95([]))

    def test_local_receipt_never_signs_off(self):
        data = summarize(receipt())
        self.assertEqual(data["query"]["peak_concurrency"], 8)
        self.assertEqual(data["query"]["p95_success_ms"], 107)
        self.assertEqual(data["queue"]["observed_drain_ms"], 600)
        self.assertEqual(data["ingestion"]["p95_normal_ready_ms"], 600)
        self.assertEqual(data["cost"]["remaining_cap_paise"], 78691)
        self.assertFalse(data["staging_signoff"])
        self.assertFalse(data["deployment_authorized"])
        self.assertEqual(next(g for g in data["comparison"]["gates"] if g["metric"] == "query_p95_ms_at_8_concurrent")["status"], "requires_staging")

    def test_errors_not_hidden(self):
        row = receipt()
        row["queries"][0]["outcome"] = "timeout"
        row["queue_snapshots"].pop()
        result = summarize(row)
        self.assertEqual(result["query"]["error_rate"], 0.125)
        self.assertIsNone(result["queue"]["observed_drain_ms"])

    def test_duplicate_trace_and_excess_concurrency_rejected(self):
        row = receipt()
        row["ingestions"][0]["trace_id"] = row["queries"][0]["trace_id"]
        with self.assertRaises(ValueError):
            summarize(row)
        row = receipt()
        row["concurrency"] = 7
        with self.assertRaises(ValueError):
            summarize(row)

    def test_cost_reserve_is_fail_closed(self):
        row = receipt()
        row["cost"]["unsettled_reserve_paise"] = 300000
        data = summarize(row)
        self.assertTrue(data["cost"]["cap_exceeded"])
        self.assertEqual(data["cost"]["remaining_cap_paise"], 0)
        self.assertFalse(data["deployment_authorized"])

    def test_scope_and_sample_count(self):
        row = receipt()
        row["environment"] = "staging"
        row["ingestions"][0]["normal_size_reviewed"] = False
        out = summarize(row)
        self.assertIsNone(out["ingestion"]["p95_normal_ready_ms"])
        gate = next(g for g in out["comparison"]["gates"] if g["metric"] == "query_p95_ms_at_8_concurrent")
        self.assertEqual(gate["status"], "insufficient_sample")
        self.assertFalse(out["staging_signoff"])

    def test_brief_peak_does_not_qualify_other_requests(self):
        row = receipt()
        row["queries"].append({"trace_id": "d" * 32, "start_ms": 400, "end_ms": 800, "outcome": "ok"})
        result = summarize(row)
        self.assertEqual(result["query"]["attempted"], 9)
        self.assertEqual(result["query"]["successful_at_8_concurrent"], 8)
        gate = next(g for g in result["comparison"]["gates"] if g["metric"] == "query_p95_ms_at_8_concurrent")
        self.assertEqual(gate["observed"]["count"], 8)

    def test_revised_observation_cap_requires_combined_approval_pin(self):
        row = receipt()
        row["cost"]["project_cap_paise"] = 700000
        with self.assertRaisesRegex(ValueError, "combined-run"):
            summarize(row)
        row["run"] = "c41local1"
        row["cost"]["project_cap_approval_sha256"] = "1" * 64
        result = summarize(row)
        self.assertEqual(result["cost"]["project_cap_paise"], 700000)
        self.assertEqual(result["cost"]["remaining_cap_paise"], 278691)
        self.assertFalse(result["deployment_authorized"])

    def test_five_revised_cap_is_measurement_only_and_preserves_reserves(self):
        row = receipt()
        row.update(run="c41f00001", environment="staging",
                   release_profile="five-modalities-video-parked")
        row["cost"].update(project_cap_paise=750000, posted_paise=311511,
                           project_cap_approval_sha256="1" * 64)
        result = summarize(row)
        self.assertEqual(result["cost"]["remaining_cap_paise"], 238489)
        self.assertFalse(result["deployment_authorized"])
        self.assertFalse(result["staging_signoff"])
        row["cost"]["posted_paise"] = 550001
        self.assertTrue(summarize(row)["cost"]["cap_exceeded"])
        row["cost"]["posted_paise"] = 311511
        for field, bad, restored in (("unsettled_reserve_paise", 149999, 150000),
                                     ("tax_reserve_paise", 49999, 50000)):
            row["cost"][field] = bad
            with self.assertRaisesRegex(ValueError, "reserves"):
                summarize(row)
            row["cost"][field] = restored
        row["cost"]["project_cap_approval_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "combined-run"):
            summarize(row)
        row["cost"]["project_cap_approval_sha256"] = "1" * 64
        row["run"] = "c41local1"
        with self.assertRaisesRegex(ValueError, "five-input"):
            summarize(row)
        row["run"] = "c41f00001"
        row["release_profile"] = "six-modalities"
        with self.assertRaisesRegex(ValueError, "five-input"):
            summarize(row)
        row["release_profile"] = "five-modalities-video-parked"
        row["ingestions"][0]["modality"] = "video"
        with self.assertRaisesRegex(ValueError, "five-input"):
            summarize(row)
