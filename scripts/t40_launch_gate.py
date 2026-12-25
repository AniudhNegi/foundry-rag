"""Validate T40 first-write prerequisites locally; never submit an Azure deployment."""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re

from t22_deadline import utc
from t40_check_preview import check
from t40_teardown import reviewed
from staging_names import D12_RUN, names_for


OWNER = 69972736
REPOSITORY = 1499772511
BUDGET = Decimal("5000")
TEST_LIMIT = Decimal("1000")
CHECKPOINT_AGE = timedelta(minutes=30)


def money(value):
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        raise ValueError("expected an exact INR amount")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("expected an exact INR amount") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("invalid INR amount")
    return amount


def verify_ci(commit, ci):
    if (not re.fullmatch(r"[a-f0-9]{40}", commit)
            or ci.get("name") != "Foundry CI"
            or ci.get("head_sha") != commit
            or ci.get("head_repository", {}).get("id") != REPOSITORY
            or ci.get("status") != "completed"
            or ci.get("conclusion") != "success"):
        raise ValueError("exact candidate is missing a successful Foundry CI run")


def verify_cost(cost, now):
    if (cost.get("currency") != "INR"
            or not timedelta(0) <= now - utc(cost["observed_at"]) <= CHECKPOINT_AGE):
        raise ValueError("refresh the scoped INR cost check before launch")
    posted, reserve = (money(cost[key]) for key in ("posted", "additional_reserve"))
    estimate, tax = (money(cost[key]) for key in ("estimated_run_total", "prior_tax_reserve"))
    if estimate > TEST_LIMIT:
        raise ValueError("estimated tax-inclusive run exceeds the approved allowance")
    if posted + reserve + tax + TEST_LIMIT > BUDGET:
        raise ValueError("remaining project budget is insufficient")
    return posted


def verify_cleanup(run, pin, commit, workflow, approvals, environment_id, receipt, now, *, workflow_name='T40 protected staging teardown', environment_name='t40-private-teardown'):
    if run.run_id == D12_RUN:
        names = names_for(D12_RUN)
        if (workflow_name != "T41 protected staging teardown" or environment_name != "t41-private-teardown"
                or run.stack != names.prefix or run.resource_group != names.resource_group):
            raise ValueError("D12 requires exact meaningful T41 teardown scope")
    if (type(environment_id) is not int or environment_id <= 0
            or workflow.get("head_sha") != commit
            or workflow.get("head_branch") != "main"
            or workflow.get("head_repository", {}).get("id") != REPOSITORY
            or workflow.get("name") != workflow_name
            or workflow.get("status") != "in_progress"
            or workflow.get("run_attempt") != 1
            or workflow.get("actor", {}).get("login") != "github-actions[bot]"
            or type(workflow.get("id")) is not int or workflow["id"] <= 0):
        raise ValueError("exact independent teardown workflow is not running")
    if len(approvals) != 1:
        raise ValueError("only the exact staging cleanup review is allowed")
    approval = approvals[0]
    envs = approval.get("environments") or []
    if (approval.get("state") != "approved" or approval.get("user", {}).get("id") != OWNER
            or len(envs) != 1 or envs[0].get("id") != environment_id
            or envs[0].get("name") != environment_name):
        raise ValueError("the owner did not approve the bound teardown environment")
    if receipt != {"manifest_sha256": pin, "run_id": run.run_id, "cleanup": run.cleanup,
                   "expires": run.expires, "runner": str(workflow["id"])}:
        raise ValueError("exact manifest arming receipt is missing")
    if not utc(run.started) <= now <= utc(run.started) + timedelta(minutes=10):
        raise ValueError("the reviewed first-write slot is not open")
    return workflow["id"]


def foundation_ready(manifest, pin, commit, evidence, now):
    now = utc(now)
    run, _ = reviewed(manifest, pin)
    if run.run_id == D12_RUN:
        raise ValueError("D12 is not authorized through the historical T40 paid launch gate")
    if utc(run.cleanup) - utc(run.started) > timedelta(hours=2):
        raise ValueError("cleanup must start within the approved two hours")
    verify_ci(commit, evidence["ci"])
    posted = verify_cost(evidence["cost"], now)
    preview = evidence["preview"]
    if (preview.get("commit") != commit or preview.get("manifest_sha256") != pin
            or not timedelta(0) <= now - utc(preview["observed_at"]) <= CHECKPOINT_AGE):
        raise ValueError("foundation preview is stale or belongs to another candidate")
    check(manifest, pin, "foundation", preview["result"])
    workflow_id = verify_cleanup(run, pin, commit, evidence["teardown"], evidence["approvals"],
                                 evidence["environment_id"], evidence["armed"], now)
    return {"run": run.run_id, "commit": commit, "group": run.resource_group,
            "manifest_sha256": pin, "cleanup_run": workflow_id, "posted_inr": str(posted),
            "cleanup_at": run.cleanup, "expires": run.expires}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("fingerprint")
    parser.add_argument("commit")
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    result = foundation_ready(json.loads(args.manifest.read_text()), args.fingerprint, args.commit,
                              json.loads(args.evidence.read_text(), parse_float=Decimal),
                              datetime.now(timezone.utc))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
