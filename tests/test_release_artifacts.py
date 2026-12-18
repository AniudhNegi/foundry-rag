from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from foundry_rag.release_artifacts import (COMPONENTS, LAYOUT, ReleaseRecord, build_fixture, checksum,
                                          rehearsal, scan_fixture)

ROOT = Path(__file__).resolve().parents[1]
REV = "1" * 40
TREE = "sha256:" + "2" * 64


class OfflineRelease(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.api = self.root / "api"
        self.params = {"commit": REV, "source_inventory": TREE, "component": "api"}

    def test_fixture_is_reproducible_content_scoped_and_source_bound(self):
        built = build_fixture(self.api, **self.params)
        self.assertEqual(built, build_fixture(self.root / "api2", **self.params))
        self.assertEqual(built, scan_fixture(self.api, **self.params))
        wrong = dict(self.params, commit="2" * 40)
        with self.assertRaises(ValueError):
            scan_fixture(self.api, **wrong)
        (self.api / "private.pdf").write_text("unapproved input")
        with self.assertRaisesRegex(ValueError, "unexpected root"):
            scan_fixture(self.api, **self.params)

    def test_digest_scan_detects_tamper_and_foreign_blob(self):
        expected = build_fixture(self.api, **self.params)
        manifest = self.api / "blobs/sha256" / expected[7:]
        data = manifest.read_bytes()
        manifest.write_bytes(data + b" ")
        with self.assertRaisesRegex(ValueError, "did not match image bytes"):
            scan_fixture(self.api, **self.params)
        manifest.write_bytes(data)
        (manifest.parent / ("0" * 64)).write_bytes(b"unrelated")
        with self.assertRaisesRegex(ValueError, "unreferenced"):
            scan_fixture(self.api, **self.params)

    def test_content_scan_refuses_symlink_and_rewritten_descriptor(self):
        build_fixture(self.api, **self.params)
        root = self.api / "index.json"
        index = json.loads(root.read_text())
        index["manifests"][0]["digest"] = "candidate:latest"
        root.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "tag"):
            scan_fixture(self.api, **self.params)
        outside = self.root / "outside-index"
        outside.write_bytes(root.read_bytes())
        root.unlink()
        root.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "regular"):
            scan_fixture(self.api, **self.params)

    def test_mock_staging_and_production_use_same_lock_no_authority(self):
        images = tuple((name, checksum(name.encode())) for name in COMPONENTS)
        record = ReleaseRecord(REV, TREE, images)
        original = {"mode": LAYOUT, "lock_digest": record.lock_digest, "images": dict(images)}
        staged = original | {"target": "staging", "result": "synthetic_verified"}
        proposed = original | {"target": "production"}
        self.assertTrue(rehearsal(record, staged, proposed)["same_artifacts"])
        self.assertFalse(rehearsal(record, staged, proposed)["deployment_authorized"])
        replaced = deepcopy(proposed)
        replaced["images"]["api"] = "sha256:" + "a" * 64
        with self.assertRaises(ValueError):
            rehearsal(record, staged, replaced)
        with self.assertRaises(ValueError):
            rehearsal(record, staged | {"lock_digest": "sha256:" + "b" * 64}, proposed)
        with self.assertRaises(ValueError):
            ReleaseRecord(REV, TREE, (("api", "candidate:latest"), *images[1:]))

    def test_future_oidc_is_disabled_and_owner_protection_cannot_be_removed(self):
        file = ROOT / "scripts/t39_local_artifacts.py"
        spec = spec_from_file_location("t39_local_artifacts", file)
        item = module_from_spec(spec)
        spec.loader.exec_module(item)
        plan = ROOT / "infra/release/t39-oidc-plan.json"
        item.check_policy(plan)
        changed = json.loads(plan.read_text())
        changed["production_protection"]["allow_admin_bypass"] = True
        local = self.root / "plan.json"
        local.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):
            item.check_policy(local)
        with self.assertRaises(ValueError):
            item.inventory("1" * 40)
        workflow = (ROOT / ".github/workflows/t39-offline-release.yml").read_text()
        self.assertIn("default: false", workflow)
        self.assertIn("contents: read", workflow)
        self.assertNotIn("id-token:", workflow)
        self.assertNotIn("docker push", workflow)
        self.assertNotIn("azure/login", workflow)
        with self.assertRaises(ValueError):
            item.inspect_infra_delta("HEAD", REV)
