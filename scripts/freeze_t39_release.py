"""Freeze verified release images on a runner; no network or upload."""

from contextlib import contextmanager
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


def _check_root(root, scanned, open_blob):
    configs = set()
    visited = {}

    def visit(descriptor):
        digest, size, media = (descriptor[key] for key in ("digest", "size", "mediaType"))
        if not DIGEST.fullmatch(digest) or type(size) is not int or size <= 0:
            raise ValueError("invalid OCI descriptor")
        if digest in visited:
            if visited[digest] != (size, media):
                raise ValueError("conflicting OCI descriptor")
            return
        visited[digest] = (size, media)
        if len(visited) > 128:
            raise ValueError("unexpectedly large descriptor graph")
        with open_blob(digest, size) as f:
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
            if config["size"] > 1024 * 1024:
                raise ValueError("OCI image config too large")
            with open_blob(config["digest"], config["size"]) as cfg:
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


def inspect_oci(archive, scanned):
    with tarfile.open(archive, "r") as saved:
        names = saved.getnames()
        if len(names) != len(set(names)):
            raise ValueError("duplicate archive entries")
        top = saved.getmember("index.json")
        if not top.isreg() or top.size > 1024 * 1024:
            raise ValueError("invalid OCI archive index")
        index = json.load(saved.extractfile(top))
        root, = index["manifests"]

        @contextmanager
        def open_blob(digest, size):
            member = saved.getmember("blobs/" + digest.replace(":", "/"))
            if not member.isreg() or member.size != size:
                raise ValueError("OCI descriptor size mismatch")
            with saved.extractfile(member) as f:
                yield f

        _check_root(root, scanned, open_blob)
    with archive.open("rb") as f:
        return {
            "archive_digest": "sha256:" + hashlib.file_digest(f, "sha256").hexdigest(),
            "image_digest": root["digest"],
            "scan_identity": scanned,
            "size": archive.stat().st_size,
        }


def inspect_oci_readback(layout, *, expected_digest, scanned, tag="proof"):
    """Verify a freshly pulled ORAS layout using the independent release pins."""
    if not DIGEST.fullmatch(expected_digest):
        raise ValueError("invalid release pin")
    blobs = layout / "blobs"
    store = blobs / "sha256"
    top = layout / "index.json"
    if any(p.is_symlink() for p in (layout, blobs, store, top)):
        raise ValueError("symbolic link in OCI readback")
    if not top.is_file() or top.stat().st_size > 1024 * 1024:
        raise ValueError("invalid OCI readback index")
    with top.open("rb") as f:
        index = json.load(f)
    chosen = [d for d in index["manifests"]
              if d.get("annotations", {}).get("org.opencontainers.image.ref.name") == tag]
    if len(chosen) != 1 or chosen[0]["digest"] != expected_digest:
        raise ValueError("readback root does not match the release pin")

    @contextmanager
    def open_blob(digest, size):
        candidate = store / digest.removeprefix("sha256:")
        if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size != size:
            raise ValueError("OCI readback descriptor size mismatch or unsafe file")
        with candidate.open("rb") as f:
            yield f

    _check_root(chosen[0], scanned, open_blob)
    return expected_digest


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
