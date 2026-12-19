"""Freeze verified release images on a runner; no network or upload."""

import hashlib
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROLES = ("api", "worker", "reranker")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
INDEX = "application/vnd.oci.image.index.v1+json"


def inspect_oci(archive, scanned):
    configs = set()
    visited = set()
    with tarfile.open(archive, "r:") as saved:
        names = saved.getnames()
        if len(names) != len(set(names)):
            raise ValueError("duplicate archive entries")
        top = saved.getmember("index.json")
        if not top.isreg() or top.size > 1024 * 1024:
            raise ValueError("invalid OCI archive index")
        index = json.load(saved.extractfile(top))
        root, = index["manifests"]

        def visit(descriptor):
            digest = descriptor["digest"]
            size = descriptor["size"]
            media = descriptor["mediaType"]
            if not DIGEST.fullmatch(digest) or type(size) is not int or size <= 0:
                raise ValueError("invalid OCI descriptor")
            member = saved.getmember("blobs/" + digest.replace(":", "/"))
            if not member.isreg() or member.size != size:
                raise ValueError("OCI descriptor size mismatch")
            if digest in visited:
                return
            visited.add(digest)
            if len(visited) > 128:
                raise ValueError("unexpectedly large descriptor graph")
            with saved.extractfile(member) as f:
                if "sha256:" + hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    raise ValueError("OCI descriptor digest mismatch")
                if media not in (MANIFEST, INDEX):
                    return
                if size > 1024 * 1024:
                    raise ValueError("OCI manifest too large")
                f.seek(0)
                obj = json.load(f)
                if media == INDEX:
                    for child in obj["manifests"]:
                        visit(child)
                else:
                    config = obj["config"]
                    visit(config)
                    with saved.extractfile("blobs/" + config["digest"].replace(":", "/")) as cfg:
                        details = json.load(cfg)
                    if (details.get("os"), details.get("architecture")) == ("linux", "amd64"):
                        configs.add(config["digest"])
                    for layer in obj["layers"]:
                        visit(layer)

        if root["mediaType"] not in (MANIFEST, INDEX):
            raise ValueError("wrong OCI root type")
        visit(root)
        if len(configs) != 1 or scanned not in configs | {root["digest"]}:
            raise ValueError("OCI image does not match the scanned linux/amd64 identity")
    with archive.open("rb") as f:
        return {
            "archive_digest": "sha256:" + hashlib.file_digest(f, "sha256").hexdigest(),
            "image_digest": root["digest"],
            "scan_identity": scanned,
            "size": archive.stat().st_size,
        }


def read_scanned(log):
    found = {}
    for line in log.splitlines():
        match = re.match(r"^(api|worker|reranker) (sha256:[0-9a-f]{64}) ", line)
        if match:
            role, digest = match.groups()
            if role in found:
                raise ValueError("duplicate scan record")
            found[role] = digest
    if set(found) != set(ROLES):
        raise ValueError("missing scanned image identities")
    return found


def main(out, scan_log, commit):
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("expected a full source commit")
    scanned = read_scanned(scan_log.read_text(encoding="utf-8"))
    out.mkdir(mode=0o700, exist_ok=False)
    images = {}

    def image_id(tag):
        return subprocess.check_output(
            ["docker", "image", "inspect", tag, "--format", "{{.Id}}"], text=True
        ).strip()

    for role in ROLES:
        tag = "foundry-t39:" + role
        if image_id(tag) != scanned[role]:
            raise ValueError("local image changed after scan")
        path = out / (role + ".tar")
        subprocess.run(["docker", "image", "save", "--output", str(path), tag], check=True)
        images[role] = inspect_oci(path, scanned[role])
        if image_id(tag) != scanned[role]:
            raise ValueError("local image changed during export")

    receipt = {"source_commit": commit, "platform": "linux/amd64", "images": images}
    (out / "receipt.json").write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
    print("Verified three scanned image archives on this runner. Nothing was uploaded.")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: freeze_t39_release.py directory scan.log source_commit")
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
