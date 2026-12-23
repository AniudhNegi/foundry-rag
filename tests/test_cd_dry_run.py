import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from foundry_rag.cd_promotion import release_lock
from foundry_rag.release_artifacts import _json, checksum
from test_cd_promotion import receipt

ROOT = Path(__file__).resolve().parents[1]


class DryRunTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        scan, package = receipt("a")
        rollback_scan, rollback_package = receipt("b")
        cleanup = checksum(b"armed cleanup")
        self.request = {"schema": "foundry-cd-promotion-v1", "action": "promote",
                        "environment": "protected-pilot", "candidate_digest": release_lock(scan, package),
                        "rollback_digest": release_lock(rollback_scan, rollback_package), "cleanup_digest": cleanup}
        self.authority = {"protected_environment": "protected-pilot",
                          "approval": checksum(_json(self.request)), "armed_cleanup_digest": cleanup}
        self.data = dict(request=self.request, authority=self.authority, scan=scan, package=package,
                         rollback_scan=rollback_scan, rollback_package=rollback_package)
        self.paths = {name: self.root / f"{name}.json" for name in self.data}
        for name, value in self.data.items():
            self.paths[name].write_bytes(_json(value))

    def invoke(self, **overrides):
        args = [sys.executable, "-m", "foundry_rag.cd_dry_run"]
        for name, path in (self.paths | overrides).items():
            args.extend(("--" + name.replace("_", "-"), str(path)))
        return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=10)

    def test_command_reports_pins_without_deploy_authority(self):
        for action, key in (("promote", "candidate_digest"), ("rollback", "rollback_digest")):
            with self.subTest(action=action):
                request = self.request | {"action": action}
                self.paths["request"].write_bytes(_json(request))
                self.paths["authority"].write_bytes(_json(self.authority | {"approval": checksum(_json(request))}))
                result = self.invoke()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {
                    "mode": "dry_run", "action": action, "selected_digest": request[key],
                    "deployment_authorized": False,
                })

    def test_rejects_unapproved_action_and_bad_receipt_files(self):
        self.paths["request"].write_bytes(_json(self.request | {"action": "rollback"}))
        self.assertEqual(self.invoke().returncode, 1)
        self.paths["request"].write_bytes(_json(self.request))
        alias = self.root / "alias.json"
        alias.hardlink_to(self.paths["request"])
        for substitute in (alias, self.root / "absent"):
            result = self.invoke(authority=substitute)
            self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.paths["authority"].write_bytes(b'{"approval":1,"approval":2}')
        self.assertIn("rejected", self.invoke().stderr)
