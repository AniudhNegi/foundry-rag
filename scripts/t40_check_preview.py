"""Reject ARM what-if changes outside the already-reviewed T40 stage."""
import argparse
import json
import re
from pathlib import Path

from t40_teardown import prepared_runtime_ids, reviewed
from staging_names import names_for


def check(manifest, pin, stage, preview, provider_nics=(), *, validate_manifest=reviewed):
    run, stages = validate_manifest(manifest, pin)
    if stage not in stages or preview.get("status") != "Succeeded" or preview.get("error") or preview.get("potentialChanges"):
        raise ValueError("stage preview was not conclusively successful")
    expected = {entry["id"].casefold() for entry in stages[stage]}
    prior = {entry["id"].casefold() for name, entries in stages.items() for entry in entries if name != stage}
    root = f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/"
    setup_only = {(root + names_for(run.run_id).identity(kind + "-gh")).casefold() for kind in ("publish", "teardown")}
    # ARM may list provider-created private-endpoint NICs as ignored on a
    # later stage. Permit only exact IDs cross-checked against a previously
    # reviewed endpoint; never allow the template to create or change a NIC.
    network_scope = (
        f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/Microsoft.Network/"
    ).casefold()
    endpoints = {resource for resource in prior if resource.startswith(network_scope + "privateendpoints/")
                 and "/" not in resource[len(network_scope + "privateendpoints/"):]}
    ignored_nics = set()
    for item in provider_nics:
        endpoint = item["endpoint"].casefold()
        nic = item["id"].casefold()
        prefix = network_scope + "networkinterfaces/" + endpoint.rsplit("/", 1)[-1] + ".nic."
        if (endpoint not in endpoints or not nic.startswith(prefix) or nic in ignored_nics
                or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", nic[len(prefix):])):
            raise ValueError("unverified provider-managed NIC")
        ignored_nics.add(nic)
    prepared = prepared_runtime_ids(run) if stage == "foundation" else set()
    seen = set()
    for row in preview["changes"]:
        resource = row["resourceId"].casefold()
        kind = row["changeType"]
        if (resource in expected and resource not in seen
                and (kind == "NoChange" if resource in prepared else kind == "Create")):
            seen.add(resource)
        elif kind == "Ignore" and resource in ignored_nics:
            continue
        elif kind not in ("Ignore", "NoChange") or resource not in prior | setup_only:
            raise ValueError(f"unreviewed {kind} in T40 {stage}")
    if seen != expected:
        raise ValueError("stage create inventory differs from the protected manifest")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("pin")
    p.add_argument("stage")
    p.add_argument("preview", type=Path)
    p.add_argument("--observed-provider-nics", type=Path)
    args = p.parse_args()
    observed = json.loads(args.observed_provider_nics.read_text()) if args.observed_provider_nics else ()
    check(json.loads(args.manifest.read_text()), args.pin, args.stage, json.loads(args.preview.read_text()), observed)
    print(f"Exact approved {args.stage} preview verified.")


if __name__ == "__main__":
    main()
