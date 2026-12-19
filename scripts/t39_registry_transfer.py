"""T39 bounded OCI handoff and private registry I/O; no provisioning."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from freeze_t39_release import DIGEST, ROLES, inspect_oci, inspect_oci_readback

MAX_ARCHIVES = 512 * 1024 * 1024
BUFFER = 1024 * 1024
RECEIPT_LIMIT = 8192


def release(receipt, expected_hash):
    with receipt.open("rb") as f:
        raw = f.read(RECEIPT_LIMIT + 1)
    if len(raw) > RECEIPT_LIMIT or not DIGEST.fullmatch(expected_hash):
        raise ValueError("invalid trusted receipt pin")
    if "sha256:" + hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ValueError("receipt does not match approved digest")
    obj = json.loads(raw)
    if set(obj) != {"source_commit", "platform", "images"} or (
        obj["platform"] != "linux/amd64"
        or not re.fullmatch(r"[a-f0-9]{40}", obj["source_commit"])
        or set(obj["images"]) != set(ROLES)
    ):
        raise ValueError("invalid release receipt")
    for pin in obj["images"].values():
        if set(pin) != {"size", "archive_digest", "image_digest", "scan_identity"} or (
            type(pin["size"]) is not int or not 0 < pin["size"] <= MAX_ARCHIVES
            or any(not DIGEST.fullmatch(pin[k]) for k in (
                "archive_digest", "image_digest", "scan_identity"))
        ):
            raise ValueError("invalid image pin")
    if sum(p["size"] for p in obj["images"].values()) > MAX_ARCHIVES:
        raise ValueError("release is larger than transport limit")
    return obj


def _verify(path, pin):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != pin["size"]:
        raise ValueError("archive missing, unsafe, or wrong length")
    with path.open("rb") as f:
        digest = "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()
    if digest != pin["archive_digest"] or inspect_oci(path, pin["scan_identity"]) != pin:
        raise ValueError("archive does not match scanned pins")


def _paths(directory):
    return {role: directory / (role + ".tar") for role in ROLES}


def pack(directory, pins, stream):
    paths = _paths(directory)
    for role in ROLES:
        _verify(paths[role], pins[role])
    for role in ROLES:
        pin = pins[role]
        with paths[role].open("rb") as f:
            _copy(f, stream, pin)
            if f.read(1):
                raise ValueError("source archive grew during send")


def _copy(source, sink, pin):
    left = pin["size"]
    h = hashlib.sha256()
    while left:
        chunk = source.read(min(BUFFER, left))
        if not chunk:
            raise ValueError("truncated release stream")
        h.update(chunk)
        sink.write(chunk)
        left -= len(chunk)
    if "sha256:" + h.hexdigest() != pin["archive_digest"]:
        raise ValueError("stream archive digest mismatch")


def receive(stream, directory, pins):
    """Stage only fixed names. Never extract or publish a partial bundle."""
    paths = _paths(directory)
    for role in ROLES:
        pin = pins[role]
        with paths[role].open("xb") as f:
            _copy(stream, f, pin)
        _verify(paths[role], pin)
    if stream.read(1):
        raise ValueError("unexpected trailing release bytes")
    return paths


def _registry(host):
    if not re.fullmatch(r"[a-z0-9]{5,50}\.azurecr\.io", host):
        raise ValueError("expected the reviewed Azure registry hostname")
    return host


def _oras(config, *args):
    deadline = os.environ.get("T39_REGISTRY_DEADLINE")
    timeout = 300 if deadline is None else min(300, int(deadline) - time.time())
    if timeout <= 0:
        raise ValueError("registry proof window expired")
    subprocess.run(
        ["oras", "copy",
         "--to-registry-config" if args[0] == "--from-oci-layout" else "--from-registry-config",
         str(config), *args],
        check=True, timeout=timeout, stdin=subprocess.DEVNULL, stdout=sys.stderr,
    )


def publish(stream, obj, host, config, *, copy=_oras):
    """Use the publisher's registry config. No client input selects a target."""
    host = _registry(host)
    with tempfile.TemporaryDirectory(prefix="t39-receive-") as scratch:
        paths = receive(stream, Path(scratch), obj["images"])
        for role in ROLES:
            digest = obj["images"][role]["image_digest"]
            target = f"{host}/foundry-{role}:t39-{digest.removeprefix('sha256:')}"
            copy(config, "--from-oci-layout", f"{paths[role]}@{digest}", target)


def readback(obj, host, config, *, copy=_oras):
    """Run under the distinct pull-only Azure identity; address by digest."""
    host = _registry(host)
    with tempfile.TemporaryDirectory(prefix="t39-readback-") as scratch:
        for role in ROLES:
            pin = obj["images"][role]
            digest = pin["image_digest"]
            layout = Path(scratch) / role
            copy(config, "--to-oci-layout", f"{host}/foundry-{role}@{digest}",
                 f"{layout}:proof")
            inspect_oci_readback(layout, expected_digest=digest, scanned=pin["scan_identity"])
    return {role: obj["images"][role]["image_digest"] for role in ROLES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--receipt-digest", required=True)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("pack").add_argument("directory", type=Path)
    for name in ("publish", "readback"):
        p = modes.add_parser(name)
        p.add_argument("--registry", required=True)
        p.add_argument("--registry-config", type=Path, required=True)
    args = parser.parse_args()
    obj = release(args.receipt, args.receipt_digest)
    if args.mode == "pack":
        pack(args.directory, obj["images"], sys.stdout.buffer)
    elif args.mode == "publish":
        publish(sys.stdin.buffer, obj, args.registry, args.registry_config)
    else:
        print(json.dumps(readback(obj, args.registry, args.registry_config), sort_keys=True))


if __name__ == "__main__":
    main()
