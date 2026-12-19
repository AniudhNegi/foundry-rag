import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

spec = importlib.util.spec_from_file_location(
    "freeze_t39_release", Path(__file__).resolve().parents[1] / "scripts/freeze_t39_release.py"
)
freeze = importlib.util.module_from_spec(spec)
spec.loader.exec_module(freeze)


class HostedBundleTests(unittest.TestCase):
    def test_complete_distinct_scans_required(self):
        log = "\n".join(f"{role} sha256:{i * 64} {{}}" for role, i in zip(freeze.ROLES, "123"))
        self.assertEqual(set(freeze.read_scanned(log)), set(freeze.ROLES))
        for bad in ("", log.splitlines()[0], log + "\n" + log.splitlines()[0]):
            with self.assertRaises(ValueError):
                freeze.read_scanned(bad)

    def fixture(self, path, bad_layer=False):
        entries = {}

        def add(value, media):
            raw = json.dumps(value).encode()
            digest = "sha256:" + hashlib.sha256(raw).hexdigest()
            entries["blobs/" + digest.replace(":", "/")] = raw
            return {"digest": digest, "size": len(raw), "mediaType": media}

        config = add({"os": "linux", "architecture": "amd64"}, "config")
        layer = add("test payload", "layer")
        root = add({"config": config, "layers": [layer]}, freeze.MANIFEST)
        entries["index.json"] = json.dumps({"manifests": [root]}).encode()
        if bad_layer:
            entries["blobs/" + layer["digest"].replace(":", "/")] = b"x" * layer["size"]
        with tarfile.open(path, "w") as out:
            for name, raw in entries.items():
                info = tarfile.TarInfo(name)
                info.size = len(raw)
                out.addfile(info, io.BytesIO(raw))
        return root["digest"], config["digest"]

    def test_binds_root_or_linux_config_to_scan(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "image.tar"
            root, config = self.fixture(path)
            for scanned in (root, config):
                self.assertEqual(freeze.inspect_oci(path, scanned)["image_digest"], root)
            with self.assertRaisesRegex(ValueError, "scanned"):
                freeze.inspect_oci(path, "sha256:" + "0" * 64)

    def test_rejects_same_length_altered_layer(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "image.tar"
            root, _ = self.fixture(path, bad_layer=True)
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                freeze.inspect_oci(path, root)
