from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from unittest import TestCase

from foundry_rag.operations import TokenRates, metric, observe_with, operation, usage
from foundry_rag.ops_dashboard import AlertGate, AlertPolicy, dashboard, health_snapshot

ROOT = Path(__file__).resolve().parents[2]


def module(path):
    spec = spec_from_file_location(path.stem, path)
    item = module_from_spec(spec)
    spec.loader.exec_module(item)
    return item


class OperationsTests(TestCase):
    def test_failed_job_and_slow_query_have_redacted_linked_traces_and_alerts(self):
        result = module(ROOT / "scripts/t37_local_probe.py").probe()
        snapshot = result["snapshot"]
        job = result["legacy"][0]["trace_id"]
        self.assertEqual(snapshot["retries"], 1)
        attempts = snapshot["traces"][job]
        self.assertIn(("retry", "throttled"), [(s["outcome"], s.get("reason_code")) for s in attempts])
        failed = next(s for s in attempts if s.get("reason_code") == "invalid_document")
        child = next(s for s in attempts if s["stage"] == "extract")
        self.assertEqual(child["parent_span_id"], failed["span_id"])
        self.assertEqual(child["attempt"], 1)
        slow = next(events for events in snapshot["traces"].values() if any(e["stage"] == "query" for e in events))
        parent = next(e for e in slow if e["stage"] == "query")
        retrieve = next(e for e in slow if e["stage"] == "retrieve")
        self.assertEqual((parent["duration_ms"], retrieve["duration_ms"]), (2600, 2400))
        self.assertEqual(retrieve["parent_span_id"], parent["span_id"])
        self.assertNotIn("extract", snapshot["query_p95_ms_by_stage"])
        self.assertEqual(snapshot["query_p95_ms_by_stage"]["embed"], 100)
        self.assertEqual(snapshot["queue"], {"queue_depth": 3, "oldest_queued_ms": 90000, "dead_letters": 1})
        self.assertEqual(snapshot["freshness_ms"], 140000)
        self.assertEqual(snapshot["tokens"], {"input": 100, "output": 20})
        self.assertEqual(snapshot["estimated_cost_microunits"], 260)
        self.assertEqual(snapshot["quality_trend"][0]["citation_passes"], 17)
        self.assertEqual(result["delivered"], ["oldest_queued", "dead_letter_backlog", "query_latency"])
        serialized = json.dumps(result["events"])
        self.assertNotIn("Unlogged", serialized)
        self.assertNotIn("Sample safe evidence", serialized)
        self.assertNotIn("synthetic invalid pdf", serialized)

    def test_alert_retry_recovery_and_missing_sample_are_distinct(self):
        gate = AlertGate(AlertPolicy(query_p95_ms=80))
        hot = {"queue": None, "p95_ms_by_stage": {"query": 90}}
        self.assertEqual(gate.check(hot, lambda _: False), ())
        self.assertEqual(gate.check(hot, lambda _: True), ("query_latency",))
        self.assertEqual(gate.check({"queue": None, "p95_ms_by_stage": {}}, lambda _: True), ())
        self.assertEqual(gate.check(hot, lambda _: True), ())
        gate.check({"queue": None, "p95_ms_by_stage": {"query": 30}}, lambda _: True)
        self.assertEqual(gate.check(hot, lambda _: True), ("query_latency",))

    def test_bad_metrics_are_rejected_and_sink_failure_does_not_retry(self):
        rows = []
        with observe_with(rows.append):
            with self.assertRaises(ValueError):
                metric("usage", input_tokens=50, output_tokens=30, secret="not approved")
            with self.assertRaises(ValueError):
                health_snapshot(oldest_enqueued_epoch_ms=None, now_epoch_ms=1, queue_depth=3, dead_letters=0)
            usage({"usage": {"prompt_tokens": "fake", "completion_tokens": 1}})
            usage({"usage": {"prompt_tokens": 5}}, None)
            usage({"usage": {"prompt_tokens": 10**8, "completion_tokens": 10**8}}, TokenRates(10**10, 10**10))
        self.assertEqual(dashboard(rows)["estimated_cost_microunits"], None)
        self.assertEqual(dashboard(rows)["tokens"]["input"], 10**8 + 5)
        with observe_with(lambda _: (_ for _ in ()).throw(OSError("synthetic sink failure"))):
            with operation("query"):
                finished = True
        self.assertTrue(finished)

    def test_workbook_definition_renders_all_expected_panels_without_live_settings(self):
        spec = json.loads((ROOT / "infra/telemetry/t37-panels.json").read_text())
        rendered = module(ROOT / "scripts/t37_render_workbook.py").workbook(spec)
        self.assertEqual(rendered["version"], "Notebook/1.0")
        self.assertEqual({item["name"] for item in rendered["items"]},
                         {"queue", "retry", "freshness", "query", "usage", "quality", "trace"})
        self.assertTrue(all("AppTraces |" in item["content"]["query"] for item in rendered["items"]))
        self.assertNotIn("/subscriptions/", json.dumps(rendered))
