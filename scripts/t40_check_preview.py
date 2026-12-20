"""Reject ARM what-if changes outside the already-reviewed T40 stage."""
import argparse
import json
from pathlib import Path

from t40_teardown import prepared_runtime_ids, reviewed


def check(manifest, pin, stage, preview):
    run, stages = reviewed(manifest, pin)
    if stage not in stages or preview.get("status") != "Succeeded" or preview.get("error") or preview.get("potentialChanges"):
        raise ValueError("stage preview was not conclusively successful")
    expected = {entry["id"].casefold() for entry in stages[stage]}
    prior = {entry["id"].casefold() for name, entries in stages.items() for entry in entries if name != stage}
    root = f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/"
    setup_only = {(root + f"{run.stack}-{kind}-gh").casefold() for kind in ("publish", "teardown")}
    prepared = prepared_runtime_ids(run) if stage == "foundation" else set()
    seen = set()
    for row in preview["changes"]:
        resource = row["resourceId"].casefold()
        kind = row["changeType"]
        if (resource in expected and resource not in seen
                and (kind == "NoChange" if resource in prepared else kind == "Create")):
            seen.add(resource)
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
    args = p.parse_args()
    check(json.loads(args.manifest.read_text()), args.pin, args.stage, json.loads(args.preview.read_text()))
    print(f"Exact approved {args.stage} preview verified.")


if __name__ == "__main__":
    main()
