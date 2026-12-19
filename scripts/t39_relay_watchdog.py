"""Guard a two-hour synthetic Relay stack with the prior independent watchdog."""

import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from time import sleep
import re

from t22_deadline import Run as BaseRun, utc
from t22_watchdog import GitHubArm, arm, fingerprint, tick, validate


class Run(BaseRun):
    @classmethod
    def new(cls, run_id, started, watch_id, watch_at, *,
            cleanup_after=timedelta(minutes=75), expire_after=timedelta(hours=2)):
        if expire_after > timedelta(hours=2) or cleanup_after > timedelta(minutes=75):
            raise ValueError("over the approved Relay window")
        base = super().new(run_id, started, watch_id, watch_at,
                           cleanup_after=cleanup_after, expire_after=expire_after)
        name = "fdrt39r-" + run_id
        return replace(base, stack=name, resource_group=name + "-proof")

    def verify_stack(self, stack):
        prefix = f"/subscriptions/{self.subscription}/resourceGroups/{self.resource_group}"
        expected = prefix + "/providers/Microsoft.Resources/deploymentStacks/" + self.stack
        tags = stack.get("tags") or {}
        if (stack.get("id", "").casefold() != expected.casefold()
                or tags.get("smokeRun") != self.run_id
                or tags.get("purpose") != "foundry-rag-t39-relay-proof"
                or tags.get("expiresUtc") != self.expires):
            raise ValueError("wrong Relay run stack")


def check_inventory(manifest, expected_hash):
    run = validate(manifest, expected_hash, run_type=Run)
    name = run.stack
    prefix = f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/"
    fixed = {
        "Microsoft.Relay/namespaces/" + name: "2024-01-01",
        "Microsoft.Relay/namespaces/" + name + "/hybridConnections/synthetic": "2024-01-01",
        "Microsoft.ManagedIdentity/userAssignedIdentities/" + name + "-listen": "2023-01-31",
        "Microsoft.Network/virtualNetworks/" + name: "2024-05-01",
        "Microsoft.App/managedEnvironments/" + name: "2025-01-01",
        "Microsoft.App/jobs/" + name: "2024-03-01",
    }
    expected = {(prefix + k).casefold(): v for k, v in fixed.items()}
    role_prefix = (prefix + "Microsoft.Relay/namespaces/" + name +
                   "/hybridConnections/synthetic/providers/Microsoft.Authorization/roleAssignments/").casefold()
    role_rows = []
    checked = {}
    for row in manifest["resources"]:
        rid = row["id"].casefold()
        if rid.startswith(role_prefix):
            suffix = rid.removeprefix(role_prefix)
            if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", suffix):
                raise ValueError("wrong scoped Relay role ID")
            if row["apiVersion"] != "2022-04-01":
                raise ValueError("wrong scoped Relay role API")
            role_rows.append(suffix)
        else:
            checked[rid] = row["apiVersion"]
    if checked != expected or len(role_rows) != 2:
        raise ValueError("expected only reviewed Relay proof resources")
    return run


class Arm(GitHubArm):
    def __init__(self):
        self.tenant = os.environ["T39_RELAY_TEARDOWN_TENANT_ID"]
        self.client = os.environ["T39_RELAY_TEARDOWN_CLIENT_ID"]
        if any(not re.fullmatch(r"[a-f0-9-]{36}", value) for value in (self.tenant, self.client)):
            raise ValueError("invalid scoped cleanup identity")


def managed_group_id(run):
    return f"/subscriptions/{run.subscription}/resourceGroups/{run.stack}-infra"


def clock():
    return datetime.now(timezone.utc)


def run_watchdog(inventory=check_inventory, run_type=Run, preflight=timedelta(minutes=2)):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("arm", "watch"))
    args = parser.parse_args()
    manifest = json.loads(os.environ["T39_RELAY_MANIFEST"])
    expected = os.environ["T39_RELAY_MANIFEST_SHA256"]
    run = inventory(manifest, expected)
    azure = Arm()
    evidence_path = Path("relay-teardown-armed.json")
    if args.action == "arm":
        start = utc(run.started)
        remaining = start - clock()
        if not timedelta(0) < remaining <= timedelta(minutes=15):
            raise ValueError("Relay review missed the permitted preflight window")
        while clock() < start - preflight + timedelta(seconds=5):
            sleep(5)
        if azure.call("GET", managed_group_id(run), "2022-09-01") is not None:
            raise ValueError("managed infrastructure name already in use")
        result = arm(manifest, expected, azure, clock(), run_type=run_type, preflight=preflight)
        if clock() >= start:
            raise ValueError("Relay arming missed the start; do not provision")
        evidence_path.write_text(json.dumps(result) + "\n")
        print(json.dumps(result), flush=True)
        return

    from t22_watchdog import Unavailable
    result = json.loads(evidence_path.read_text())
    if result["manifest_sha256"] != fingerprint(manifest) or result["runner"] != os.environ["GITHUB_RUN_ID"]:
        raise ValueError("wrong arming evidence")
    while True:
        now = clock()
        try:
            state = tick(manifest, azure, now, run_type=run_type)
            if state == "verified-absent":
                if azure.call("GET", managed_group_id(run), "2022-09-01") is None:
                    print(json.dumps({"phase": "verified-absent", "at": now.isoformat()}), flush=True)
                    return
                state = "managed-infrastructure-still-present"
            print(json.dumps({"phase": state, "at": now.isoformat()}), flush=True)
        except Unavailable:
            print(json.dumps({"phase": "verification-retry"}), flush=True)
        if clock() >= utc(run.expires):
            raise RuntimeError("two-hour deadline reached without verified absence")
        sleep(20)


if __name__ == "__main__":
    if os.environ.get("T39_RELAY_ARM_ENABLED") != "reviewed-synthetic-only":
        raise ValueError("Relay teardown is disabled")
    run_watchdog()
