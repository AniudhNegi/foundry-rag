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

    def test_oras_readback_checks_tagged_root_and_all_blobs(self):
        with TemporaryDirectory() as d:
            dest = Path(d)
            root, _ = self.fixture(dest / "release.tar")
            layout = dest / "pulled"
            layout.mkdir()
            with tarfile.open(dest / "release.tar") as fixture:
                for entry in fixture.getmembers():
                    content = layout / entry.name
                    content.parent.mkdir(parents=True, exist_ok=True)
                    content.write_bytes(fixture.extractfile(entry).read())
            index_path = layout / "index.json"
            index = json.loads(index_path.read_text())
            chosen, = index["manifests"]
            index["manifests"] = [dict(chosen), dict(chosen, annotations={
                "org.opencontainers.image.ref.name": "proof",
            })]
            index_path.write_text(json.dumps(index))
            self.assertEqual(freeze.inspect_oci_readback(
                layout, expected_digest=root, scanned=root), root)
            with self.assertRaisesRegex(ValueError, "release pin"):
                freeze.inspect_oci_readback(layout, expected_digest="sha256:" + "0" * 64, scanned=root)
            index["manifests"].append(index["manifests"][-1])
            index_path.write_text(json.dumps(index))
            with self.assertRaisesRegex(ValueError, "release pin"):
                freeze.inspect_oci_readback(layout, expected_digest=root, scanned=root)
            index["manifests"].pop()
            index_path.write_text(json.dumps(index))
            blob_dir = layout / "blobs" / "sha256"
            descriptor, = json.loads((blob_dir / root.split(":")[1]).read_bytes())["layers"]
            layer = blob_dir / descriptor["digest"].split(":")[1]
            layer.write_bytes(b"x" * descriptor["size"])
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                freeze.inspect_oci_readback(layout, expected_digest=root, scanned=root)
            layer.unlink()
            layer.symlink_to(dest / "release.tar")
            with self.assertRaisesRegex(ValueError, "unsafe file"):
                freeze.inspect_oci_readback(layout, expected_digest=root, scanned=root)
