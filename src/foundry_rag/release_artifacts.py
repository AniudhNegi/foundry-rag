"""Deterministic OCI *fixtures* and fail-closed digest promotion rehearsal."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import tarfile

COMPONENTS = ("api", "worker", "reranker")
SCHEMA = "foundry-release-record-v1"
LAYOUT = "oci-synthetic-only"
_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
_CONFIG = "application/vnd.oci.image.config.v1+json"
_LAYER = "application/vnd.oci.image.layer.v1.tar"
_INDEX = "application/vnd.oci.image.index.v1+json"
_SHA = re.compile(r"sha256:[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")


def checksum(value):
    return "sha256:" + sha256(value).hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _digest(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _commit(value):
    return isinstance(value, str) and _COMMIT.fullmatch(value) is not None


def _ids(commit, tree, component):
    if not _commit(commit) or not _digest(tree) or component not in COMPONENTS:
        raise ValueError("expected exact commit, source inventory and component")
    return {"commit": commit, "source_inventory": tree, "component": component, "mode": LAYOUT}


def _descriptor(kind, data):
    return {"mediaType": kind, "digest": checksum(data), "size": len(data)}


def _layer(marker):
    target = BytesIO()
    with tarfile.open(fileobj=target, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        file = tarfile.TarInfo("release-fixture.json")
        file.size = len(marker)
        file.mode = 0o444
        file.mtime = 0
        tar.addfile(file, BytesIO(marker))
    return target.getvalue()


def _config(ids, raw_layer):
    return _json({
        "architecture": "amd64", "os": "linux",
        "config": {"User": "10001:10001", "Labels": {
            "org.opencontainers.image.revision": ids["commit"],
            "org.foundry.fixture.component": ids["component"],
            "org.foundry.fixture.synthetic": "true",
        }},
        "rootfs": {"type": "layers", "diff_ids": [checksum(raw_layer)]},
        "history": [{"created_by": "foundry synthetic release validation"}],
    })


def build_fixture(directory, *, commit, source_inventory, component):
    """Create a non-runnable OCI layout containing one generated metadata file."""
    ids = _ids(commit, source_inventory, component)
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=False)
    storage = directory / "blobs" / "sha256"
    storage.mkdir(parents=True, mode=0o700)
    blob = _layer(_json(ids))
    config = _config(ids, blob)
    manifest = _json({"schemaVersion": 2, "mediaType": _MANIFEST,
                      "config": _descriptor(_CONFIG, config), "layers": [_descriptor(_LAYER, blob)]})
    for data in (blob, config, manifest):
        (storage / checksum(data)[7:]).write_bytes(data)
    (directory / "oci-layout").write_bytes(_json({"imageLayoutVersion": "1.0.0"}))
    (directory / "index.json").write_bytes(_json({
        "schemaVersion": 2, "mediaType": _INDEX,
        "manifests": [_descriptor(_MANIFEST, manifest) | {"platform": {"architecture": "amd64", "os": "linux"}}],
    }))
    return checksum(manifest)


def _read(root, name, limit):
    path = root / name
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("layout file must be regular and inside its root")
    with path.open("rb") as content:
        raw = content.read(limit + 1)
    if not 1 <= len(raw) <= limit:
        raise ValueError("layout file is outside its size bound")
    return raw


def _blob(root, desc, kind):
    limit = 32768
    if (not isinstance(desc, dict) or desc.get("mediaType") != kind or not _digest(desc.get("digest"))
            or type(desc.get("size")) is not int or not 1 <= desc["size"] <= limit):
        raise ValueError("unsupported OCI descriptor, tag, or size")
    data = _read(root, "blobs/sha256/" + desc["digest"][7:], limit)
    if len(data) != desc["size"] or checksum(data) != desc["digest"]:
        raise ValueError("OCI descriptor did not match image bytes")
    return data


def scan_fixture(directory, *, commit, source_inventory, component):
    """Verify the complete fixture: no unrelated files, raw inputs, links, or layers."""
    ids = _ids(commit, source_inventory, component)
    root = Path(directory).resolve(strict=True)
    if set(p.name for p in root.iterdir()) != {"oci-layout", "index.json", "blobs"}:
        raise ValueError("unexpected root file in generated artifact")
    if _read(root, "oci-layout", 100) != _json({"imageLayoutVersion": "1.0.0"}):
        raise ValueError("unsupported OCI layout")
    index = json.loads(_read(root, "index.json", 4096))
    if (not isinstance(index, dict) or index.keys() != {"schemaVersion", "mediaType", "manifests"}
            or index["schemaVersion"] != 2 or index["mediaType"] != _INDEX
            or not isinstance(index["manifests"], list) or len(index["manifests"]) != 1):
        raise ValueError("review requires exactly one OCI fixture manifest")
    desc, = index["manifests"]
    manifest_raw = _blob(root, desc, _MANIFEST)
    if desc != (_descriptor(_MANIFEST, manifest_raw) | {"platform": {"architecture": "amd64", "os": "linux"}}):
        raise ValueError("unexpected image platform or annotations")
    manifest = json.loads(manifest_raw)
    if (not isinstance(manifest, dict) or manifest.keys() != {"schemaVersion", "mediaType", "config", "layers"}
            or manifest["schemaVersion"] != 2 or manifest["mediaType"] != _MANIFEST
            or not isinstance(manifest["layers"], list) or len(manifest["layers"]) != 1):
        raise ValueError("unexpected image manifest")
    layer = _blob(root, manifest["layers"][0], _LAYER)
    config = _blob(root, manifest["config"], _CONFIG)
    if manifest_raw != _json({"schemaVersion": 2, "mediaType": _MANIFEST,
                              "config": _descriptor(_CONFIG, config), "layers": [_descriptor(_LAYER, layer)]}):
        raise ValueError("unexpected remote URLs or metadata in descriptors")
    if layer != _layer(_json(ids)) or config != _config(ids, layer):
        raise ValueError("fixture scope, source revision, or non-root policy scan failed")
    for tree in (root / "blobs", root / "blobs" / "sha256"):
        if tree.resolve(strict=True) != tree or not tree.is_dir():
            raise ValueError("nested blob store must be an ordinary directory")
    if (set(p.name for p in (root / "blobs").iterdir()) != {"sha256"}
            or set(p.name for p in (root / "blobs" / "sha256").iterdir()) !=
            {checksum(data)[7:] for data in (manifest_raw, config, layer)}):
        raise ValueError("unreferenced OCI content is not allowed")
    return checksum(manifest_raw)


@dataclass(frozen=True)
class ReleaseRecord:
    commit: str
    source_inventory: str
    images: tuple[tuple[str, str], ...]

    def __post_init__(self):
        if (not _commit(self.commit) or not _digest(self.source_inventory) or not isinstance(self.images, tuple)
                or len(self.images) != len(COMPONENTS)
                or any(not isinstance(item, tuple) or len(item) != 2 or not _digest(item[1])
                       for item in self.images)
                or tuple(i[0] for i in self.images) != COMPONENTS
                or len({i[1] for i in self.images}) != len(COMPONENTS)):
            raise ValueError("release record requires a complete canonical digest map")

    def as_dict(self):
        return {"schema": SCHEMA, "mode": LAYOUT, "commit": self.commit,
                "source_inventory": self.source_inventory, "image_manifest_digests": dict(self.images),
                "authorization": "not_granted"}

    @property
    def lock_digest(self):
        return checksum(_json(self.as_dict()))


def rehearsal(record, staged, production):
    """The mock receipt and proposed production image map must use the same lock."""
    if not isinstance(record, ReleaseRecord):
        raise ValueError("expected a canonical release record")
    expected = {"target": "staging", "mode": LAYOUT, "lock_digest": record.lock_digest,
                "images": dict(record.images), "result": "synthetic_verified"}
    if staged != expected or production != {"target": "production", "mode": LAYOUT,
                                             "lock_digest": record.lock_digest, "images": dict(record.images)}:
        raise ValueError("promotion changed the commit-linked staging lock or image digests")
    return {"staging_lock": record.lock_digest, "production_lock": record.lock_digest,
            "same_artifacts": True, "deployment_authorized": False}
