"""Run generated-only T41 local scenarios; never attest live Azure or authorize release."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import unittest

from foundry_rag.operations import observe_with

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
# Each ID identifies an existing test with concrete outcome assertions. The rows
# without linked provider spans remain local-only and demand live trace evidence.
SCENARIOS = {
    "six_modalities": "test_t41_multimodal_flow.T41MultimodalTests.test_six_modalities_publish_answer_preview_and_revoke_with_traces",
    "reindex_during_query": "test_reconciliation.ReconciliationTests.test_t41_reindex_during_generation_cannot_return_stale_citation",
    "permission_revocation": "test_reconciliation.ReconciliationTests.test_revocation_during_query_and_api_no_store_cover_existing_candidate_reuse",
    "worker_interruption": "test_pdf_checkpoints.CheckpointTests.test_process_death_preserves_completed_ranges_and_physical_pages",
    "provider_throttling": "test_durable_pdf_worker.DurableWorkerTests.test_real_provider_error_envelope_honors_wait_without_leaking_body",
    "duplicate_delivery": "test_blob_ingress.BlobIngressTests.test_upload_inventory_and_redelivery",
    "dead_letter_replay": "test_job_failures.FailureTests.test_malformed_pdf_persists_then_corrected_processing_unit_replays_with_same_trace",
    "dead_letter_deduplication": "test_job_failures.FailureTests.test_dead_letter_duplicate_and_quarantine_never_store_event_contents",
}


def run_case(case_id, test_id):
    suite = unittest.defaultTestLoader.loadTestsFromName(test_id)
    if suite.countTestCases() != 1:
        raise RuntimeError(f"scenario must identify a single test: {case_id}")
    test, = suite
    result = unittest.TestResult()
    spans = []
    with observe_with(spans.append):
        suite.run(result)
    status = ("skipped" if result.skipped else "passed" if result.wasSuccessful() and result.testsRun == 1
              else "failed")
    return {"scenario": case_id, "test": test_id, "status": status,
            "asserted_observations": getattr(test, "t41_evidence", []),
            "captured_operations": [{field: row[field] for field in ("trace_id", "stage", "version_key", "outcome")}
                                    for row in spans if row.get("kind") == "span"],
            "live_trace_required": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT):
        parser.error("keep generated rehearsal evidence outside the checkout")
    records = [run_case(case, test) for case, test in SCENARIOS.items()]
    report = {"environment": "local", "provider_transports": "synthetic_or_loopback",
              "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "worktree_modifications_possible": True, "staging_validated": False,
              "deployment_authorized": False, "scenarios": records}
    with output.open("x") as stream:
        json.dump(report, stream, indent=2)
    print(json.dumps({"environment": "local", "scenarios": {row["scenario"]: row["status"] for row in records},
                      "staging_validated": False}))
    return 0 if all(row["status"] == "passed" for row in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
