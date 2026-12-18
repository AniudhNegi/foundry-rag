"""Build and scan generated OCI fixtures; optionally emit a private rehearsal record."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from foundry_rag.release_artifacts import (COMPONENTS, LAYOUT, ReleaseRecord, build_fixture, checksum,
                                          rehearsal, scan_fixture)

_SOURCE = ("src/foundry_rag", "infra/compute", "infra/messaging", "infra/search", "infra/telemetry",
           "infra/t22-smoke/Dockerfile", "requirements-browser.txt", "requirements-entra.txt",
           "requirements-ingestion.txt")


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=15).stdout


def inventory(expected=None):
    revision = git("rev-parse", "--verify", "HEAD").decode().strip()
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or (expected is not None and expected != revision):
        raise ValueError("checked-out commit does not equal the required release candidate")
    stable = git("ls-tree", "-rz", revision, "--", *_SOURCE)
    if not 1 <= len(stable) <= 512 * 1024:
        raise ValueError("invalid tracked inventory")
    for row in stable.rstrip(b"\0").split(b"\0"):
        metadata, _, path = row.partition(b"\t")
        if not path or not metadata.startswith((b"100644 blob ", b"100755 blob ")):
            raise ValueError("release inventory includes a link, submodule, or non-file")
    return revision, checksum(stable)


def inspect_infra_delta(base, revision):
    if (not isinstance(base, str) or not re.fullmatch(r"[a-f0-9]{40}", base)
            or not re.fullmatch(r"[a-f0-9]{40}", revision) or base == revision):
        raise ValueError("infrastructure review requires a distinct full commit SHA")
    git("merge-base", "--is-ancestor", base, revision)
    git("diff", "--check", base, revision, "--", "infra", ".github/workflows")
    delta = git("diff", "--no-ext-diff", "--no-textconv", "--binary", base, revision,
                "--", "infra", ".github/workflows")
    if len(delta) > 2 * 1024 * 1024:
        raise ValueError("infrastructure diff needs separate review")
    return {"base": base, "revision": revision, "diff_checksum": checksum(delta),
            "has_changes": bool(delta), "type": "local-source-diff-not-Azure-what-if"}


def check_policy(path):
    plan = json.loads(path.read_text())
    if (plan["enabled"] is not False or plan["branches"] != ["main"]
            or plan["repository"] != "AniudhNegi/foundry-rag"
            or plan["issuer"] != "https://token.actions.githubusercontent.com"
            or plan["audience"] != "api://AzureADTokenExchange"):
        raise ValueError("proposal attempted to enable or widen federation")
    expected = {"artifact-publish": ["Container Registry Repository Writer"], "staging": [], "production": []}
    if (len({entry["identity"] for entry in plan["federation"]}) != 3
            or len(plan["federation"]) != 3
            or {entry["environment"]: entry["roles"] for entry in plan["federation"]} != expected
            or plan["runtime_pull"]["role"] != "Container Registry Repository Reader"):
        raise ValueError("environment roles or identities are not separated")
    protected = plan["production_protection"]
    if (protected.get("prevent_self_review") is not True or protected.get("allow_admin_bypass") is not False
            or protected.get("allow_image_tags") is not False
            or protected.get("allow_rebuild_on_promotion") is not False
            or protected.get("require_verified_staging_receipt") is not True):
        raise ValueError("production approval and immutable promotion guards are required")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-commit", help="Match this exact full SHA to Git HEAD")
    parser.add_argument("--private-record", type=Path)
    parser.add_argument("--review-base", help="Trusted full ancestor SHA for the infra source diff")
    args = parser.parse_args()
    if args.private_record is not None and args.private_record.resolve().is_relative_to(ROOT):
        parser.error("private records must stay outside the checkout")
    check_policy(ROOT / "infra/release/t39-oidc-plan.json")
    revision, tree = inventory(args.expect_commit)
    delta = inspect_infra_delta(args.review_base, revision) if args.review_base is not None else None
    with TemporaryDirectory(prefix="foundry-t39-synthetic-") as tmp:
        root = Path(tmp)
        images = []
        for component in COMPONENTS:
            args_ = {"commit": revision, "source_inventory": tree, "component": component}
            created = build_fixture(root / component, **args_)
            verified = scan_fixture(root / component, **args_)
            duplicate = build_fixture(root / ("second-" + component), **args_)
            if created != verified or created != duplicate:
                raise ValueError("image integrity or deterministic rebuild check failed")
            images.append((component, verified))
        lock = ReleaseRecord(revision, tree, tuple(images))
        staging = {"target": "staging", "mode": LAYOUT, "lock_digest": lock.lock_digest,
                   "images": dict(images), "result": "synthetic_verified"}
        prod = {"target": "production", "mode": LAYOUT, "lock_digest": lock.lock_digest,
                "images": dict(images)}
        comparison = rehearsal(lock, staging, prod)
    record = lock.as_dict() | comparison | {"infrastructure_review": delta}
    if args.private_record is not None:
        fd = os.open(args.private_record, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, indent=2)
    print(json.dumps({"commit": revision, "components": len(images),
                      "reproducible": True, "synthetic_scope_scan": "pass",
                      "same_staging_production_lock": comparison["same_artifacts"],
                      "infrastructure_source_diff_checked": delta is not None,
                      "deployment_authorized": False, "registry_contacted": False}))


if __name__ == "__main__":
    main()
