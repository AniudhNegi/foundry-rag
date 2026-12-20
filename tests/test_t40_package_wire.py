import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from t40_function_package import split  # noqa: E402


class TestT40PackageWire(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.commit = "b" * 40
        package = self.root / "original.zip"
        with zipfile.ZipFile(package, "w") as z:
            z.writestr("FOUNDRY_SOURCE_COMMIT", self.commit + "\n")
            z.writestr("function_app.py", "# synthetic test\n")
        self.images = b"synthetic image stream"
        self.zip_bytes = package.read_bytes()
        self.frame = self.root / "frame"
        self.frame.write_bytes(self.images + self.zip_bytes)
        self.o1, self.o2 = self.root / "images", self.root / "released-package.zip"
        self.hash = hashlib.sha256(self.zip_bytes).hexdigest()

    def unpack(self, commit=None):
        split(self.frame, self.o1, self.o2, len(self.zip_bytes),
              self.hash, len(self.images), commit or self.commit)

    def test_exact_split_and_no_overwrite(self):
        self.unpack()
        self.assertEqual(self.o1.read_bytes(), self.images)
        self.assertEqual(self.o2.read_bytes(), self.zip_bytes)
        with self.assertRaises(FileExistsError):
            self.unpack()

    def test_truncated_trailing_mutated_and_wrong_commit_fail(self):
        for bad in (self.images + self.zip_bytes[:-1], self.images + self.zip_bytes + b"x",
                    self.images + bytes([ord("x")]) + self.zip_bytes[1:]):
            with self.subTest(length=len(bad)):
                self.frame.write_bytes(bad)
                with self.assertRaises(ValueError):
                    self.unpack()
                self.assertFalse(self.o1.exists() or self.o2.exists())
        self.frame.write_bytes(self.images + self.zip_bytes)
        with self.assertRaises(ValueError):
            self.unpack("c" * 40)
        self.assertFalse(self.o1.exists() or self.o2.exists())

    def test_publisher_reuses_foundation_and_onedeploy_stays_private(self):
        import json

        bicep = shutil.which("bicep") or str(Path.home() / ".azure/bin/bicep")
        if not Path(bicep).is_file():
            self.skipTest("standalone Bicep is not installed")
        def compiled(stage):
            return json.loads(subprocess.check_output([
                bicep, "build", str(ROOT / f"infra/t40-staging/{stage}.bicep"), "--stdout",
            ]))
        t = compiled("publisher")
        self.assertFalse(t["parameters"]["deployApproved"]["defaultValue"])
        module, = t["resources"]
        self.assertIs(module["properties"]["parameters"]["stagingSmoke"]["value"], True)
        nested = module["properties"]["template"]
        self.assertIn("-relay", nested["variables"]["relayName"])
        for r in nested["resources"]:
            if r["type"] in ("Microsoft.Network/virtualNetworks", "Microsoft.Resources/deployments"):
                self.assertIn("not(parameters('stagingSmoke'))", r["condition"])
        t = compiled("deploy-function-package")
        self.assertFalse(t["parameters"]["deployApproved"]["defaultValue"])
        self.assertFalse(t["parameters"]["privatePackageVerified"]["defaultValue"])
        ext, = t["resources"]
        self.assertTrue(ext["name"].endswith("'onedeploy')]"))
        self.assertFalse(ext["properties"]["remoteBuild"])
        self.assertIn("function-incoming/released-package.zip", ext["properties"]["packageUri"])
        self.assertNotIn("sig=", ext["properties"]["packageUri"])
