import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import test_freeze_t39_release as fixture_module

spec = importlib.util.spec_from_file_location(
    "t39_registry_transfer", Path(__file__).resolve().parents[1] / "scripts/t39_registry_transfer.py"
)
transfer = importlib.util.module_from_spec(spec)
with patch.dict("sys.modules", {"freeze_t39_release": fixture_module.freeze}):
    spec.loader.exec_module(transfer)


class RegistryHandoffTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)
        self.obj = {"source_commit": "a" * 40, "platform": "linux/amd64", "images": {}}
        for role in transfer.ROLES:
            archive = self.path / (role + ".tar")
            sha, _ = fixture_module.HostedBundleTests().fixture(archive)
            self.obj["images"][role] = transfer.inspect_oci(archive, sha)

    def packed(self):
        s = io.BytesIO()
        transfer.pack(self.path, self.obj["images"], s)
        return s.getvalue()

    def test_requires_approved_receipt_and_bounded_bundle(self):
        receipt = self.path / "receipt.json"
        raw = json.dumps(self.obj).encode()
        receipt.write_bytes(raw)
        sha = "sha256:" + hashlib.sha256(raw).hexdigest()
        self.assertEqual(transfer.release(receipt, sha), self.obj)
        with self.assertRaisesRegex(ValueError, "approved digest"):
            transfer.release(receipt, "sha256:" + "0" * 64)
        with patch.object(transfer, "MAX_ARCHIVES", len(self.packed()) - 1):
            with self.assertRaisesRegex(ValueError, "transport limit"):
                transfer.release(receipt, sha)

    def test_no_registry_copy_before_entire_bundle_verified(self):
        raw = self.packed()
        for bad in (raw[:-1], raw + b"x", raw[:-1] + bytes([raw[-1] ^ 1])):
            copy = Mock()
            with self.assertRaises(ValueError):
                transfer.publish(io.BytesIO(bad), self.obj, "reviewed.azurecr.io", "writer", copy=copy)
            copy.assert_not_called()

    def test_reads_staged_archives_and_limits_targets_to_three_pinned_repos(self):
        destinations = []

        def copy(config, mode, source, destination):
            path, digest = source.split("@")
            role = Path(path).stem
            pin = self.obj["images"][role]
            self.assertEqual(transfer.inspect_oci(Path(path), pin["scan_identity"]), pin)
            self.assertEqual((config, mode, digest), ("writer", "--from-oci-layout", pin["image_digest"]))
            self.assertEqual(destination, "reviewed.azurecr.io/foundry-" + role
                             + ":t39-" + digest.removeprefix("sha256:"))
            destinations.append(destination)

        transfer.publish(io.BytesIO(self.packed()), self.obj, "reviewed.azurecr.io", "writer", copy=copy)
        self.assertEqual(len(set(destinations)), 3)

    def test_readback_uses_only_digest_refs_and_its_own_config(self):
        copy = Mock()
        with patch.object(transfer, "inspect_oci_readback", side_effect=ValueError("wrong blob")):
            with self.assertRaisesRegex(ValueError, "wrong blob"):
                transfer.readback(self.obj, "reviewed.azurecr.io", "reader", copy=copy)
        cfg, mode, ref, layout = copy.call_args.args
        self.assertEqual((cfg, mode), ("reader", "--to-oci-layout"))
        self.assertEqual(ref, "reviewed.azurecr.io/foundry-api@" + self.obj["images"]["api"]["image_digest"])
        self.assertTrue(layout.endswith(":proof"))

    def test_oras_uses_correct_side_registry_config(self):
        with patch.object(transfer.subprocess, "run") as run:
            transfer._oras("writer.json", "--from-oci-layout", "from", "to")
            self.assertIn("--to-registry-config", run.call_args.args[0])
            transfer._oras("reader.json", "--to-oci-layout", "from", "to")
            self.assertIn("--from-registry-config", run.call_args.args[0])

    def test_registry_deadline_prevents_copy(self):
        with patch.dict("os.environ", {"T39_REGISTRY_DEADLINE": "100"}):
            with patch.object(transfer.time, "time", return_value=100):
                with patch.object(transfer.subprocess, "run") as run:
                    with self.assertRaisesRegex(ValueError, "expired"):
                        transfer._oras("writer.json", "--from-oci-layout", "from", "to")
                    run.assert_not_called()

    def test_job_rejects_unapproved_scope_and_receipt_before_azure_login(self):
        raw = json.dumps(self.obj).encode()
        receipt = self.path / "receipt.json"
        receipt.write_bytes(raw)
        pin = "sha256:" + hashlib.sha256(raw).hexdigest()
        az = self.path / "az"
        calls = self.path / "azure-called"
        az.write_text("#!/bin/sh\ntouch " + str(calls) + "\nexit 98\n")
        az.chmod(0o755)
        script = Path(__file__).resolve().parents[1] / "scripts/t39_registry_job.sh"
        args = ["bash", str(script), "readback", "0" * 8 + "-0000-0000-0000-" + "0" * 12,
                "fdrt39p12345678", str(int(time.time()) + 60), str(receipt), pin]
        env = dict(os.environ, PATH=str(self.path) + ":" + os.environ["PATH"])
        for approval, index, value in (
            ("no", None, None), ("yes", 4, "otherregistry"), ("yes", 5, "1000000000"),
            ("yes", 7, "sha256:" + "1" * 64),
        ):
            cmd = args.copy()
            if index is not None:
                cmd[index] = value
            result = subprocess.run(cmd, capture_output=True, env=dict(env, T39_PRIVATE_REGISTRY_APPROVED=approval))
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(calls.exists())
