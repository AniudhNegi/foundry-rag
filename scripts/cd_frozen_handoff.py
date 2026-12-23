"""Review a frozen CD frame without transferring or rebuilding it."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from zipfile import BadZipFile

from cd_private_publish_gate import _digest, _environment_receipt, gate
from foundry_rag.cd_dry_run import _read_receipt
from foundry_rag.cd_promotion import release_lock
from foundry_rag.release_artifacts import _commit, _json, checksum
from t43_dual_package import hash_json

_REPO = "repos/AniudhNegi/foundry-rag"
_OWNER = 69972736
_ENVIRONMENT = "t40-private-publish"


def reviewed(get, *, source, sender, record, environment_id):
    title = f"CD wire {sender} {record}"
    listing = get(f"{_REPO}/actions/workflows/cd-wire-review.yml/runs"
                  f"?event=workflow_dispatch&branch=main&head_sha={source}&per_page=100")
    matches = [item for item in listing["workflow_runs"] if item.get("display_title") == title]
    if not matches:
        return False
    if len(matches) != 1:
        raise ValueError("ambiguous frozen payload review")
    run = matches[0]
    if (run["head_sha"] != source or run["head_branch"] != "main"
            or run["event"] != "workflow_dispatch" or run["run_attempt"] != 1
            or run["actor"]["login"] != "github-actions[bot]" or type(run["id"]) is not int
            or run["id"] <= 0 or run["id"] == sender):
        raise ValueError("wrong frozen payload reviewer or source")
    if run["status"] != "completed":
        return False
    if run["conclusion"] != "success":
        raise ValueError("frozen payload review did not succeed")
    approvals = get(f"{_REPO}/actions/runs/{run['id']}/approvals")
    if len(approvals) != 1:
        raise ValueError("expected one protected owner approval")
    approval = approvals[0]
    if (approval["state"] != "approved" or approval["user"]["id"] != _OWNER
            or len(approval["environments"]) != 1
            or approval["environments"][0]["id"] != environment_id
            or approval["environments"][0]["name"] != _ENVIRONMENT):
        raise ValueError("frozen payload review lacked protected owner approval")
    return True


def handoff(env, get, *, now=time.time, wait=time.sleep):
    root = Path(env["RUNNER_TEMP"])
    source = env["GITHUB_SHA"]
    sender = int(env["GITHUB_RUN_ID"])
    environment_id = int(env["APPROVAL_ENVIRONMENT_ID"])
    cutoff = int(env["SEND_EPOCH"]) - 60
    if not _commit(source) or min(sender, environment_id) <= 0 or now() >= cutoff:
        raise ValueError("invalid or expired frozen payload review scope")
    preset = _environment_receipt(env, "CD_AUTHORITY")
    if (set(preset) != {"protected_environment", "armed_cleanup_digest", "source_commit", "relay_address"}
            or preset["source_commit"] != source or preset["relay_address"] != env["RELAY_ADDRESS"]
            or sha256(env["CD_AUTHORITY"].encode()).hexdigest() != env["CD_AUTHORITY_SHA"]):
        raise ValueError("protected setup differs from the dispatch pin")
    seen = set()
    scan = _read_receipt(root / "t39-frozen/receipt.json", seen)
    dual = _read_receipt(root / "dual-package-manifest.json", seen)
    zip_pin = dual["candidate"]
    request = {"schema": "foundry-cd-promotion-v1", "action": "promote",
               "environment": _ENVIRONMENT, "cleanup_digest": preset["armed_cleanup_digest"],
               "candidate_digest": release_lock(scan, {"source_commit": zip_pin["commit"],
                                                        "sha256": zip_pin["sha256"], "size": zip_pin["bytes"]}),
               "rollback_digest": release_lock(_environment_receipt(env, "CD_ROLLBACK_SCAN"),
                                               _environment_receipt(env, "CD_ROLLBACK_PACKAGE"))}
    authority = preset | {"approval": checksum(_json(request)), "dual_manifest_sha256": hash_json(dual),
                          "wire_sha256": _digest(root / "release.oci")}
    # Validate locally before soliciting any review. Approval is enforced by
    # the independent GitHub read below before any send pin may be emitted.
    bound = env | {"CD_REQUEST": _json(request).decode(), "CD_AUTHORITY": _json(authority).decode()}
    bound["CD_AUTHORITY_SHA"] = sha256(bound["CD_AUTHORITY"].encode()).hexdigest()
    wire = gate(bound)
    record = {"sender_run": sender, "source_commit": source, "request": request, "authority": authority}
    digest = sha256(_json(record)).hexdigest()
    print(_json({"review_sha256": digest, "sender_run": sender, "source_commit": source,
                 "request": request, "dual_manifest_sha256": authority["dual_manifest_sha256"],
                 "wire_sha256": wire}).decode(), flush=True)
    while now() < cutoff:
        if reviewed(get, source=source, sender=sender, record=digest, environment_id=environment_id):
            if now() < cutoff and _digest(root / "release.oci") == wire:
                return wire
            raise ValueError("review arrived late or frozen wire changed")
        wait(min(15, max(0, cutoff - now())))
    raise ValueError("frozen payload review expired")


def main():
    def get(endpoint):
        result = subprocess.run(["gh", "api", endpoint], check=True, capture_output=True, timeout=20)
        return json.loads(result.stdout)

    try:
        pin = handoff(dict(os.environ), get)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            stream.write(f"wire_sha256={pin}\n")
    except (KeyError, TypeError, OSError, ValueError, RecursionError, SyntaxError, BadZipFile,
            subprocess.SubprocessError):
        print("Protected frozen CD handoff rejected the review or release.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
