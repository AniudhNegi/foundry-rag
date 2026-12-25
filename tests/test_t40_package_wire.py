import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from t40_function_package import split, submit_private_push  # noqa: E402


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

    def test_publisher_reuses_foundation_and_scm_push_stays_private(self):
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
        self.assertEqual(nested["variables"]["relayName"], "[if(parameters('stagingSmoke'), variables('names').relay, variables('name'))]")
        # Exact D12 route and legacy formatter remain bound in the compiled map.
        name_map = nested["variables"]["names"]
        self.assertIn("'relay', 'foundry-rag-stg-d12-relay-64010'", name_map)
        self.assertIn("'relay', format('fdrt40-{0}-relay', parameters('runId'))", name_map)
        from foundry_rag.staging_names import names_for
        self.assertEqual(names_for("c41f23d11").relay, "fdrt40-c41f23d11-relay")
        self.assertEqual(names_for("c41f23d12").relay, "foundry-rag-stg-d12-relay-64010")
        for r in nested["resources"]:
            if r["type"] in ("Microsoft.Network/virtualNetworks", "Microsoft.Resources/deployments"):
                self.assertIn("not(parameters('stagingSmoke'))", r["condition"])
        nested_source = json.dumps(nested)
        self.assertIn("submit-private verified-package.zip", nested_source)
        self.assertNotIn("packageUri", nested_source)
        self.assertIn("t40-private-function-package-verified", nested_source)

    def test_private_push_checks_dns_digest_deadline_and_posts_exact_zip_once(self):
        self.unpack()
        address = "10.53.0.84"
        conn = Mock()
        conn.getresponse.return_value.status = 202
        connect = Mock(return_value=conn)
        token = Mock(return_value="synthetic-token")
        dial = Mock()

        def submit(**kwargs):
            options = dict(connect=connect, clock=lambda: 1000, open_socket=dial,
                           resolve=lambda *a, **k: [(None, None, None, None, (address, 443))])
            submit_private_push(self.o2, kwargs.pop("sha", self.hash), "test2020",
                                kwargs.pop("expires", 1600), token, **(options | kwargs))

        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            submit(sha="f" * 64)
        self.assertFalse(token.called)
        address = "8.8.8.8"
        with self.assertRaisesRegex(ValueError, "private endpoint"):
            submit()
        address = "10.53.0.180"
        with self.assertRaisesRegex(ValueError, "private endpoint"):
            submit()
        address = "10.53.0.84"
        with self.assertRaisesRegex(ValueError, "deadline"):
            submit(expires=1090)
        self.assertFalse(token.called)
        self.assertFalse(connect.called)
        submit()
        token.assert_called_once_with()
        host = "fdrt40-test2020-fn.scm.azurewebsites.net"
        connect.assert_called_once_with(host, timeout=75)
        conn._create_connection((host, 443), 75)
        dial.assert_called_once_with((address, 443), 75, None)
        conn.request.assert_called_once_with(
            "POST", "/api/publish?RemoteBuild=false&Deployer=az_cli", body=self.zip_bytes,
            headers={"Authorization": "Bearer synthetic-token", "Content-Type": "application/zip",
                     "Cache-Control": "no-cache"})
        conn.close.assert_called_once_with()
        conn.request.reset_mock()
        conn.getresponse.return_value.status = 307
        with self.assertRaisesRegex(ValueError, "HTTP 307"):
            submit()
        # Do not follow redirects or retry, even within a private network.
        self.assertEqual(conn.request.call_count, 1)
