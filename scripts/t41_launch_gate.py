"""Offline, fail-closed first-write and later-stage gate for one T41 proof."""
from datetime import timedelta
from decimal import Decimal
import re

from t22_deadline import utc
from t40_check_preview import check
from t40_launch_gate import BUDGET, money, verify_ci, verify_cleanup
from t41_inventory import CombinedStagingRun, FiveModalityStagingRun, reviewed
from t43_dual_package import checked_manifest

HEX = re.compile(r"[a-f0-9]{64}")
ACCESS = {
    "temporary_entra_cleanup_armed",
    "synthetic_github_app_cleanup_armed",
    "exact_key_vault_access_cleanup_armed",
    "vault_link_approved",
    "external_vault_connection_cleanup_armed",
    "temporary_github_settings_cleanup_armed",
    "storage_exception_scope_approved",
    "video_storage_exception_scope_approved",
}


def access_for(run):
    if isinstance(run, FiveModalityStagingRun):
        return (ACCESS - {"external_vault_connection_cleanup_armed", "video_storage_exception_scope_approved"}) | {"disposable_vault_scope_approved"}
    if isinstance(run, CombinedStagingRun):
        return (ACCESS - {"external_vault_connection_cleanup_armed"}) | {"disposable_vault_scope_approved"}
    return ACCESS


def verify_cost(cost, approval, now, run, pin, commit):
    """Reserve all outstanding charges and the approved whole-test amount."""
    if cost.get("currency") != "INR" or not timedelta(0) <= now - utc(cost["observed_at"]) <= timedelta(minutes=30):
        raise ValueError("refresh actual INR spend")
    if (approval.get("run") != run.run_id or approval.get("manifest_sha256") != pin
            or approval.get("commit") != commit or approval.get("approved_by") != 69972736
            or approval.get("synthetic_only") is not True or approval.get("single_run") is not True
            or not utc(run.started) - timedelta(hours=2) <= utc(approval["observed_at"]) <= now):
        raise ValueError("missing one-time owner approval for the exact T41 run")
    posted = money(cost["posted"])
    unsettled = money(cost["unsettled_reserve"])
    prior_tax = money(cost["prior_tax_reserve"])
    estimate = money(cost["estimated_total_with_tax"])
    allowance = money(approval["maximum_total_inr"])
    if not Decimal(0) < estimate <= allowance:
        raise ValueError("tax-inclusive estimate exceeds exact approved allowance")
    cap = BUDGET
    if isinstance(run, FiveModalityStagingRun) and approval.get("release_profile") != "five-modalities-video-parked":
        raise ValueError("current release approval must explicitly park video")
    if isinstance(run, CombinedStagingRun):
        # Earlier five-input cap approvals remain supported. The exact
        # revised 9,500 cap is restricted to the reviewed D08 attempt, with
        # a new budget approval and exact launch approval independently pinned.
        # No change to service plan, billing or per-run allowance is implied.
        # Historical six-input proofs stay at 7,000.
        cap = money(approval.get("project_cap_inr"))
        permitted_caps = ({Decimal("7000"), Decimal("7500"), Decimal("9500")}
                          if isinstance(run, FiveModalityStagingRun)
                          else {Decimal("7000")})
        if (approval.get("combined_tasks") != ["T41", "T42", "T43"]
                or cap not in permitted_caps
                or not Decimal(0) < allowance <= Decimal("2000")):
            raise ValueError("exact combined scope and revised owner-approved budget required")
        # The revised cap cannot be used to trade away the recorded reserve.
        if cap == Decimal("7500") and (unsettled < Decimal("1500") or prior_tax < Decimal("500")):
            raise ValueError("revised cap requires full prior unsettled and tax reserves")
        if cap == Decimal("9500"):
            # Approved only for one fresh D08 run. Keep the earlier 1,500
            # unsettled reserve plus the previous run's 2,000 and 500 tax.
            if (not isinstance(run, FiveModalityStagingRun)
                    or run.run_id != "c41f23d08"
                    or allowance != Decimal("2000")
                    or not re.fullmatch(r"Sentinel_[a-f0-9]{32}", str(approval.get("budget_approval_message_id", "")))
                    or not re.fullmatch(r"Sentinel_[a-f0-9]{32}", str(approval.get("message_id", "")))
                    or approval["budget_approval_message_id"] == approval["message_id"]):
                raise ValueError("exact D08 owner budget and launch approvals required")
            if unsettled < Decimal("3500") or prior_tax < Decimal("500"):
                raise ValueError("D08 revised cap requires full prior unsettled and tax reserves")
    if posted + unsettled + prior_tax + allowance > cap:
        raise ValueError("cumulative project budget would be exceeded")
    if cost.get("unposted_usage_accounted_for") is not True:
        raise ValueError("prior unsettled usage must be accounted for")
    return posted


def verify_stage(manifest, pin, commit, stage, evidence, now):
    now = utc(now)
    run, _ = reviewed(manifest, pin)
    verify_ci(commit, evidence["ci"])
    posted = verify_cost(evidence["cost"], evidence["approval"], now, run, pin, commit)
    if isinstance(run, FiveModalityStagingRun):
        # The first Azure write must wait until both exact worker packages
        # have been built, scanned and separately pinned by the owner.
        approval=evidence["approval"]
        dual=evidence.get("dual_package_manifest")
        dual_pin=approval.get("dual_package_manifest_sha256")
        if not isinstance(dual,dict) or not isinstance(dual_pin,str):
            raise ValueError("five-profile exact two-worker release approval required")
        old,new=checked_manifest(dual,dual_pin,run.run_id,commit)
        if (approval.get("baseline_worker_commit")!=old["commit"]
                or approval.get("baseline_worker_sha256")!=old["sha256"]
                or approval.get("candidate_worker_sha256")!=new["sha256"]):
            raise ValueError("five-profile exact two-worker package pins not approved")
        window=evidence.get("dual_sender_window")
        if (not isinstance(window,dict) or window.get("run")!=run.run_id
                or window.get("manifest_sha256")!=pin or window.get("commit")!=commit
                or window.get("dual_manifest_sha256")!=dual_pin
                or window.get("started_epoch")!=int(utc(run.started).timestamp())
                or window.get("cleanup_epoch")!=int(utc(run.cleanup).timestamp())
                or window.get("hard_expiry_epoch")!=int(utc(run.expires).timestamp())
                or any(type(window.get(k)) is not int for k in ("sender_observed_epoch","send_epoch","receiver_cutoff_epoch"))
                or not window["sender_observed_epoch"] < window["send_epoch"] <= window["sender_observed_epoch"]+5400
                or not window["started_epoch"]<=window["send_epoch"]
                or not window["send_epoch"]+900<=window["receiver_cutoff_epoch"]<=window["cleanup_epoch"]
                or window["receiver_cutoff_epoch"]>window["sender_observed_epoch"]+7200
                or stage=="foundation" and now.timestamp()>=window["send_epoch"]):
            raise ValueError("five-profile sender window differs from protected resource deadlines")
    if not utc(run.started) <= now < utc(run.cleanup) - timedelta(minutes=15):
        raise ValueError("insufficient staging time")
    if stage == "foundation" and now > utc(run.started) + timedelta(minutes=10):
        raise ValueError("first-write slot expired")
    cleanup = evidence["teardown"]
    # The protected job and arming receipt must match exactly; its original
    # first-write slot is checked separately from the current later stage.
    verify_cleanup(run, pin, commit, cleanup, evidence["approvals"], evidence["environment_id"],
                   evidence["armed"], utc(run.started), workflow_name="T41 protected staging teardown",
                   environment_name="t41-private-teardown")
    records = evidence["access"]
    if set(records) != access_for(run):
        raise ValueError("missing independently scoped temporary access and exception approvals")
    for name, row in records.items():
        if (row.get("run") != run.run_id or row.get("commit") != commit or row.get("manifest_sha256") != pin
                or row.get("passed") is not True or not HEX.fullmatch(row.get("receipt_sha256", ""))
                or not utc(run.started) - timedelta(minutes=30) <= utc(row["observed_at"]) <= now):
            raise ValueError("scope not confirmed: " + name)
    preview = evidence["preview"]
    if (preview.get("manifest_sha256") != pin or preview.get("commit") != commit
            or preview.get("stage") != stage
            or not timedelta(0) <= now - utc(preview["observed_at"]) <= timedelta(minutes=15)):
        raise ValueError("stale or mismatched exact what-if")
    check(manifest, pin, stage, preview["result"], preview.get("provider_nics", ()), validate_manifest=reviewed)
    return {"stage": stage, "run": run.run_id, "commit": commit, "posted_inr": str(posted),
            "manifest_sha256": pin, "cleanup_at": run.cleanup}


if __name__ == "__main__":
    from argparse import ArgumentParser
    from datetime import datetime, timezone
    from pathlib import Path
    import json

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("manifest_pin")
    parser.add_argument("commit")
    parser.add_argument("stage")
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify_stage(json.loads(args.manifest.read_text()), args.manifest_pin,
                                  args.commit, args.stage, json.loads(args.evidence.read_text(), parse_float=Decimal),
                                  datetime.now(timezone.utc))))
