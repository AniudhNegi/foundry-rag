import json
from hashlib import sha256
import subprocess
import sys
from unittest import TestCase

from foundry_rag.cd_promotion import release_lock
from foundry_rag.release_artifacts import _json, checksum
from test_cd_promotion import receipt
import test_t43_dual_package as fixture


class ProtectedPublisherGateTests(TestCase):
    def setUp(self):
        dual = fixture.TestDualFrame()
        dual.setUp()
        self.addCleanup(dual.doCleanups)
        root = dual.d
        (root / "candidate-package-scan.log").write_bytes(b"synthetic Grype output")
        wire = root / "release.oci"
        manifest = fixture.packing(
            dual.run, dual.commit, dual.images, dual.old, dual.new, "c" * 64,
            fixture.digest(root / "candidate-package-scan.log"), wire, root / "dual-package-manifest.json",
        )
        dual.new.rename(root / "released-package.zip")
        scan, _ = receipt("b")
        rollback_scan, _ = receipt("a")
        rollback_scan["source_commit"] = fixture.BASELINE
        def package(role):
            item = manifest[role]
            return {"source_commit": item["commit"], "sha256": item["sha256"], "size": item["bytes"]}
        frozen = root / "t39-frozen"
        frozen.mkdir()
        (frozen / "receipt.json").write_bytes(_json(scan))
        relay = f"sb://fdrt40-{dual.run}-relay.servicebus.windows.net/release"
        cleanup = checksum(b"armed")
        request = {"schema": "foundry-cd-promotion-v1", "action": "promote",
                   "environment": "t40-private-publish", "candidate_digest": release_lock(scan, package("candidate")),
                   "rollback_digest": release_lock(rollback_scan, package("baseline")), "cleanup_digest": cleanup}
        self.wire = wire
        self.output = root / "outputs"
        self.authority = {
            "protected_environment": request["environment"], "approval": checksum(_json(request)),
            "armed_cleanup_digest": cleanup, "source_commit": dual.commit, "relay_address": relay,
            "dual_manifest_sha256": fixture.hash_json(manifest), "wire_sha256": fixture.digest(wire),
        }
        authority_raw = json.dumps(self.authority)
        self.env = dict(PYTHONPATH="src", RUNNER_TEMP=str(root), GITHUB_OUTPUT=str(self.output),
                        GITHUB_SHA=dual.commit, RELAY_ADDRESS=relay, CD_REQUEST=json.dumps(request),
                        CD_AUTHORITY=authority_raw, CD_AUTHORITY_SHA=sha256(authority_raw.encode()).hexdigest(),
                        CD_ROLLBACK_SCAN=json.dumps(rollback_scan),
                        CD_ROLLBACK_PACKAGE=json.dumps(package("baseline")))

    def invoke(self, **changes):
        return subprocess.run([sys.executable, "scripts/cd_private_publish_gate.py"], cwd=fixture.root,
                              env=self.env | changes, capture_output=True, text=True, timeout=10)

    def test_gate_pins_exact_wire_and_precedes_identity(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_text(), f"wire_sha256={fixture.digest(self.wire)}\n")
        workflow = (fixture.root / ".github/workflows/t40-private-publish.yml").read_text()
        self.assertLess(workflow.index("scripts/cd_private_publish_gate.py"), workflow.index("uses: azure/login@"))
        self.assertIn('"$digest" == "$CD_WIRE_SHA"', workflow)

    def test_missing_or_changed_evidence_produces_no_send_pin(self):
        for changes in ({"CD_AUTHORITY": ""},
                        {"CD_AUTHORITY": json.dumps(self.authority | {"relay_address": "other"})},
                        {"CD_ROLLBACK_PACKAGE": "{}"},
                        {"CD_REQUEST": self.env["CD_REQUEST"].replace('"promote"', '"rollback"')}):
            with self.subTest(changes=tuple(changes)):
                self.assertEqual(self.invoke(**changes).returncode, 1)
                self.assertFalse(self.output.exists())
        self.wire.write_bytes(b"changed")
        self.assertEqual(self.invoke().returncode, 1)
        self.assertFalse(self.output.exists())
