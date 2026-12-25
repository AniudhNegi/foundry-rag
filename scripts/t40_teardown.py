"""Independently verify and remove only the reviewed disposable T40 stacks."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import time

from t22_deadline import Run, utc
from t22_watchdog import GitHubArm, Unavailable, fingerprint, stack_id, validate, verify_permissions
from t40_foundry_access import assert_absent, grants, remove_owned
from staging_names import D12_RUN, names_for

STACKS = {
    "foundation": {
        "Microsoft.Network/virtualNetworks", "Microsoft.ManagedIdentity/userAssignedIdentities",
        "Microsoft.ContainerRegistry/registries", "Microsoft.Search/searchServices",
        "Microsoft.DocumentDB/databaseAccounts", "Microsoft.DocumentDB/databaseAccounts/sqlDatabases",
        "Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers",
        "Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments",
        "Microsoft.EventGrid/systemTopics", "Microsoft.ServiceBus/namespaces",
        "Microsoft.ServiceBus/namespaces/networkRuleSets", "Microsoft.ServiceBus/namespaces/queues",
    },
    "function-storage": set(),
    "publisher": {"Microsoft.App/managedEnvironments", "Microsoft.App/jobs",
                  "Microsoft.Relay/namespaces", "Microsoft.Relay/namespaces/hybridConnections"},
    "functions": {"Microsoft.Web/serverfarms", "Microsoft.Web/sites",
                  "Microsoft.Web/sites/basicPublishingCredentialsPolicies",
                  "Microsoft.Network/privateEndpoints", "Microsoft.Network/privateEndpoints/privateDnsZoneGroups",
                  "Microsoft.Network/privateDnsZones", "Microsoft.Network/privateDnsZones/virtualNetworkLinks",
                  "Microsoft.Authorization/roleDefinitions", "Microsoft.Authorization/roleAssignments"},
    "runtime": {"Microsoft.App/containerApps", "Microsoft.App/jobs"},
    "events": {"Microsoft.EventGrid/systemTopics/eventSubscriptions"},
}
for stage in ("foundation", "function-storage"):
    STACKS[stage].update({
        "Microsoft.Storage/storageAccounts", "Microsoft.Storage/storageAccounts/blobServices",
        "Microsoft.Storage/storageAccounts/blobServices/containers", "Microsoft.Network/privateEndpoints",
        "Microsoft.Network/privateEndpoints/privateDnsZoneGroups", "Microsoft.Network/privateDnsZones",
        "Microsoft.Network/privateDnsZones/virtualNetworkLinks",
    })
for stage in ("foundation", "function-storage", "publisher"):
    STACKS[stage].add("Microsoft.Authorization/roleAssignments")


def same_expiration(actual, expected):
    """Compare the reviewed instant without treating missing or naive tags as UTC."""
    if not isinstance(actual, str):
        return False
    try:
        return utc(actual) == utc(expected)
    except (ValueError, OverflowError):
        return False


class StagingRun(Run):
    @classmethod
    def new(cls, run_id, started, watch_id, watch_at, **kwargs):
        if run_id == D12_RUN or not re.fullmatch(r"[a-z0-9]{8,12}", run_id):
            raise ValueError("invalid standalone staging run ID (D12 requires the exact five-input profile)")
        base = super().new(run_id, started, watch_id, watch_at, **kwargs)
        names = names_for(run_id)
        return replace(base, stack=names.prefix, resource_group=names.resource_group)

    def verify_stage(self, stack, evidence):
        resource = stack_id(replace(self, stack=stack))
        tags = evidence.get("tags") or {}
        if (evidence.get("id", "").casefold() != resource.casefold()
                or tags.get("purpose") != "foundry-rag-synthetic-t40"
                or tags.get("smokeRun") != self.run_id
                or not same_expiration(tags.get("expiresUtc"), self.expires)):
            raise ValueError("mismatched T40 ownership")


def reviewed(manifest, pin, *, stage_types=STACKS, max_resources=120, run_type=StagingRun):
    if set(manifest) != {"run", "stages"} or fingerprint(manifest) != pin:
        raise ValueError("wrong protected T40 manifest")
    if set(manifest["stages"]) != set(stage_types):
        raise ValueError("wrong T40 stage set")
    stages = {k: manifest["stages"][k] for k in stage_types}
    rows = [entry for stage in stages.values() for entry in stage]
    if len(rows) > max_resources:
        raise ValueError("unexpected T40 resource count")
    run = validate({"run": manifest["run"], "resources": rows},
                   fingerprint({"run": manifest["run"], "resources": rows}), run_type=run_type)
    for stage, entries in stages.items():
        if not entries or (stage == "events" and len(entries) != 1):
            raise ValueError("missing or unexpected stage resources")
        for entry in entries:
            parts = entry["id"].split("/providers/")[-1].split("/")
            kind = "/".join((parts[0], *parts[1::2]))
            if kind not in stage_types[stage]:
                raise ValueError("resource type not approved for this T40 stage")
    return run, stages


def managed_group(run):
    return f"/subscriptions/{run.subscription}/resourceGroups/{names_for(run.run_id).managed_group}"


def stage_stack(run, stage):
    return stack_id(replace(run, stack=names_for(run.run_id).stack(stage)))


def prepared_runtime_ids(run):
    return {row[2].casefold() for row in grants(run)}


def verify_prepared_runtime(run, resource_id, evidence):
    tags = (evidence or {}).get("tags") or {}
    if ((evidence or {}).get("id", "").casefold() != resource_id.casefold()
            or tags.get("purpose") != "foundry-rag-synthetic-t40"
            or tags.get("smokeRun") != run.run_id
            or not same_expiration(tags.get("expiresUtc"), run.expires)
            or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", (evidence.get("properties") or {}).get("principalId", ""))):
        raise ValueError("prepared runtime identity ownership does not match")


def preflight(manifest, pin, azure, now, *, validate_manifest=reviewed, extra_preflight=None):
    run, stages = validate_manifest(manifest, pin)
    if not timedelta(0) < utc(run.started) - utc(now) <= timedelta(minutes=5):
        raise ValueError("arm only within the reviewed preflight window")
    if azure.call("GET", managed_group(run), "2022-09-01") is not None:
        raise ValueError("managed group name already exists")
    for stage, entries in stages.items():
        if azure.call("GET", stage_stack(run, stage), "2024-03-01") is not None:
            raise ValueError("staging stack name already exists")
        for r in entries:
            current = azure.call("GET", r["id"], r["apiVersion"])
            if stage == "foundation" and r["id"].casefold() in prepared_runtime_ids(run):
                verify_prepared_runtime(run, r["id"], current)
            elif current is not None:
                raise ValueError("reviewed T40 resource already exists")
    assert_absent(run, azure)
    if extra_preflight is not None:
        extra_preflight(run, azure)
    verify_permissions(run, [r for entries in stages.values() for r in entries], azure)
    return {"manifest_sha256": pin, "run_id": run.run_id, "cleanup": run.cleanup, "expires": run.expires,
            "runner": os.environ.get("GITHUB_RUN_ID", "offline")}


def tick(manifest, pin, azure, now, *, validate_manifest=reviewed, extra_remove=None, extra_absent=None):
    run, stages = validate_manifest(manifest, pin)
    if utc(now) < utc(run.cleanup):
        return "waiting"
    # The managed identities must still exist while their cross-group grants are verified.
    if remove_owned(run, azure):
        return "removing-foundry-grants"
    if extra_remove is not None and extra_remove(run, azure):
        return "removing-extra-grants"
    for stage, entries in reversed(list(stages.items())):
        scope = stage_stack(run, stage)
        stack = azure.call("GET", scope, "2024-03-01")
        if stack is None:
            prepared = []
            for row in entries:
                current = azure.call("GET", row["id"], row["apiVersion"])
                if current is None:
                    continue
                if stage != "foundation" or row["id"].casefold() not in prepared_runtime_ids(run):
                    raise Unavailable("resource exists without its reviewed stack")
                verify_prepared_runtime(run, row["id"], current)
                prepared.append(row)
            if prepared:
                for row in prepared:
                    azure.call("DELETE", row["id"], row["apiVersion"])
                return "removing-prepared-identities"
            continue
        run.verify_stage(f"{run.stack}-{stage}", stack)
        props = stack.get("properties", {})
        actual = props.get("resources")
        if not isinstance(actual, list) or not {x["id"].casefold() for x in actual} <= {
            x["id"].casefold() for x in entries
        }:
            raise ValueError("unknown resource in the staging stack")
        if str(props.get("provisioningState")).casefold() not in {"deleting", "deletingresources"}:
            azure.call("DELETE", scope, "2024-03-01", {
                "unmanageAction.Resources": "delete", "unmanageAction.ResourceGroups": "detach",
                "unmanageAction.ManagementGroups": "detach",
            })
        return f"deleting-{stage}"
    if azure.call("GET", managed_group(run), "2022-09-01") is not None:
        raise Unavailable("Azure-managed infrastructure group not gone")
    if extra_absent is not None:
        extra_absent(run, azure)
    return "verified-absent"


def main(*, validate_manifest=reviewed, prefix="T40", extra_preflight=None, extra_remove=None, extra_absent=None):
    receipt = Path(prefix.lower() + "-teardown-armed.json")
    manifest = json.loads(os.environ[prefix + "_TEARDOWN_MANIFEST"])
    pin = os.environ[prefix + "_TEARDOWN_PIN"]
    run, _ = validate_manifest(manifest, pin)
    azure = GitHubArm()
    clock = lambda: datetime.now(timezone.utc)
    if sys.argv[1:] == ["arm"]:
        wait = utc(run.started) - clock()
        if not timedelta(0) < wait <= timedelta(minutes=20):
            raise ValueError("invalid arming slot")
        time.sleep(max(0, wait.total_seconds() - 290))
        result = preflight(manifest, pin, azure, clock(), validate_manifest=validate_manifest, extra_preflight=extra_preflight)
        if clock() >= utc(run.started):
            raise ValueError("teardown was not armed before the test start")
        with receipt.open("x") as f:
            json.dump(result, f)
        print(json.dumps(result), flush=True)
        return
    if sys.argv[1:] != ["watch"]:
        raise ValueError("specify arm or watch")
    evidence = json.loads(receipt.read_text())
    if (evidence["manifest_sha256"] != pin or evidence["runner"] != os.environ["GITHUB_RUN_ID"]
            or evidence["run_id"] != run.run_id):
        raise ValueError("wrong arming receipt")
    while clock() < utc(run.cleanup):
        time.sleep(min(60, max(0, (utc(run.cleanup) - clock()).total_seconds())))
    while clock() <= utc(run.expires):
        try:
            result = tick(manifest, pin, azure, clock(), validate_manifest=validate_manifest, extra_remove=extra_remove, extra_absent=extra_absent)
        except Unavailable:
            result = "waiting-for-provider"
        print(json.dumps({"phase": result, "at": clock().isoformat()}), flush=True)
        if result == "verified-absent":
            return
        time.sleep(20)
    raise RuntimeError(prefix + " absence was not verified by the deadline")


if __name__ == "__main__":
    main()
