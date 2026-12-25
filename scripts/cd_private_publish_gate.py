"""Adapt protected publisher receipts to the side-effect-free CD validator."""

from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from foundry_rag.cd_dry_run import _MAX_RECEIPT, _object, _read_receipt, main as dry_run
from t43_dual_package import checked_manifest, inspected_package
from foundry_rag.staging_names import names_for


def _environment_receipt(env, name):
    raw = env[name].encode("utf-8")
    if not 1 <= len(raw) <= _MAX_RECEIPT:
        raise ValueError("protected receipt exceeds its size bound")
    result = json.loads(raw, object_pairs_hook=_object)
    if not isinstance(result, dict):
        raise ValueError("expected a protected receipt object")
    return result


def _digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def protected_run(relay):
    d12_route = "sb://" + names_for("c41f23d12").relay + ".servicebus.windows.net/release"
    if relay == d12_route:
        run = "c41f23d12"
    else:
        route = re.fullmatch(r"sb://fdrt40-(c41f[a-z0-9]{4,8})-relay\.servicebus\.windows\.net/release", relay)
        if route is None or route[1] == "c41f23d12":
            raise ValueError("CD requires the protected five-modality staging route")
        run = route[1]
    if relay != "sb://" + names_for(run).relay + ".servicebus.windows.net/release":
        raise ValueError("CD Relay does not match exact staging profile")
    return run


def gate(env):
    root = Path(env["RUNNER_TEMP"])
    source = env["GITHUB_SHA"]
    relay = env["RELAY_ADDRESS"]
    run = protected_run(relay)
    request = _environment_receipt(env, "CD_REQUEST")
    authority = _environment_receipt(env, "CD_AUTHORITY")
    if sha256(env["CD_AUTHORITY"].encode("utf-8")).hexdigest() != env["CD_AUTHORITY_SHA"]:
        raise ValueError("protected authority differs from the dispatch pin")
    if (request.get("action") != "promote"
            or authority.pop("source_commit", None) != source
            or authority.pop("relay_address", None) != relay
            or authority.get("protected_environment") != "t40-private-publish"):
        raise ValueError("CD promotion must target this protected source and Relay")

    manifest = _read_receipt(root / "dual-package-manifest.json", set())
    baseline, candidate = checked_manifest(manifest, authority.pop("dual_manifest_sha256", None), run, source)
    package = inspected_package(root / "released-package.zip", source,
                                _digest(root / "candidate-package-scan.log"))
    rollback_package = _environment_receipt(env, "CD_ROLLBACK_PACKAGE")
    if (package != candidate or rollback_package != {
            "source_commit": baseline["commit"], "sha256": baseline["sha256"], "size": baseline["bytes"],
    }):
        raise ValueError("protected CD packages differ from the reviewed dual frame")
    # The preceding fail-on-high build step produced the local scan receipt
    # and packed these exact bytes on the same runner.
    wire_sha = _digest(root / "release.oci")
    if wire_sha != authority.pop("wire_sha256", None):
        raise ValueError("Relay bytes differ from the protected receipt")
    with TemporaryDirectory(prefix="foundry-cd-gate-", dir=root) as folder:
        inputs = {
            "request": request,
            "authority": authority,
            "package": {"source_commit": source, "sha256": package["sha256"], "size": package["bytes"]},
            "rollback-scan": _environment_receipt(env, "CD_ROLLBACK_SCAN"),
            "rollback-package": rollback_package,
        }
        args = ["--scan", str(root / "t39-frozen/receipt.json")]
        for name, value in inputs.items():
            path = Path(folder) / (name + ".json")
            path.write_text(json.dumps(value), encoding="utf-8")
            args.extend(("--" + name, str(path)))
        if dry_run(args) != 0:
            raise ValueError("protected CD receipts do not match")
    return wire_sha


def main():
    try:
        wire_sha = gate(os.environ)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"wire_sha256={wire_sha}\n")
    except (KeyError, OSError, ValueError, RecursionError, SyntaxError, BadZipFile):
        print("Protected CD publisher rejected the release.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
