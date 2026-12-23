"""Run T43 local-only rollback/recovery controls. Never deploy or attest staging."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic_ns
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
SCENARIOS = {
    "job_state_snapshot_and_index_rebuild": "test_reconciliation.ReconciliationTests.test_t43_restore_job_state_rebuilds_exact_index_and_preserves_access",
    "partial_repair_worker_failure": "test_reconciliation.ReconciliationTests.test_missing_or_extra_search_rows_rebuild_with_persisted_reset_after_failure",
    "stale_worker_fenced": "test_reconciliation.ReconciliationTests.test_staged_worker_loses_activation_when_newer_observation_wins",
    "checkpoint_reuse_after_process_death": "test_pdf_checkpoints.CheckpointTests.test_process_death_preserves_completed_ranges_and_physical_pages",
    "queue_replay_deduplicated": "test_job_failures.FailureTests.test_concurrent_duplicate_replay_and_start_before_ack_recover_once",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(ROOT):
        parser.error("keep private evidence outside checkout")
    receipts = []
    for scenario, name in SCENARIOS.items():
        suite = unittest.defaultTestLoader.loadTestsFromName(name)
        if suite.countTestCases() != 1:
            raise ValueError("scenario must identify exactly one test")
        test, = suite
        start = monotonic_ns()
        outcome = unittest.TestResult()
        suite.run(outcome)
        passed = outcome.testsRun == 1 and outcome.wasSuccessful() and not outcome.skipped
        receipts.append({"scenario": scenario, "passed": passed,
                         "elapsed_ms": (monotonic_ns() - start) // 1_000_000,
                         "observations": getattr(test, "t43_receipt", {}) if passed else {}})
    report = {"environment": "local-synthetic",
              "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "worktree_modifications_possible": True,
              "staging_validated": False, "deployment_authorized": False, "scenarios": receipts}
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    print(json.dumps(report))
    return 0 if all(r["passed"] for r in receipts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
