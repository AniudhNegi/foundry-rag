"""Offline compilation and review of the disabled T41 staging additions."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest


class TestT41StageAccess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bicep = shutil.which("bicep") or str(Path.home() / ".azure/bin/bicep")
        if not Path(bicep).is_file():
            raise unittest.SkipTest("standalone Bicep is not installed")
        directory = Path(__file__).resolve().parents[1] / "infra/t41-staging"
        cls.access, cls.events = [
            json.loads(subprocess.check_output([bicep, "build", str(directory / name), "--stdout"]))
            for name in ("access.bicep", "activate-events.bicep")
        ]

    def test_access_requires_explicit_independent_gates(self):
        for name in ("deployApproved", "recoveryApproved", "githubApproved",
                     "deadLetterNetworkVerified", "githubAccessVerified", "privateImagesVerified"):
            self.assertFalse(self.access["parameters"][name]["defaultValue"])
        for name in ("recovery", "github"):
            self.assertIn("deployApproved", self.access["variables"][name])
        for resource in self.access["resources"]:
            self.assertIn("condition", resource)
            self.assertNotEqual(resource["type"], "Microsoft.Storage/storageAccounts")
        endpoint = next(r for r in self.access["resources"] if r["type"] == "Microsoft.Network/privateEndpoints")
        connection, = endpoint["properties"]["privateLinkServiceConnections"]
        self.assertEqual(connection["properties"]["groupIds"], ["queue"])
        self.assertIn("private-services", endpoint["properties"]["subnet"]["id"])
        job = next(r for r in self.access["resources"] if r["type"] == "Microsoft.App/jobs")
        self.assertEqual(job["properties"]["configuration"]["triggerType"], "Manual")
        self.assertEqual(job["properties"]["configuration"]["replicaRetryLimit"], 0)
        self.assertNotIn("ingress", job["properties"]["configuration"])
        self.assertIn("workerDigest", job["properties"]["template"]["containers"][0]["image"])

    def test_dead_letter_delivery_is_separately_guarded(self):
        for name in ("deployApproved", "soleConsumerVerified", "recoveryVerified"):
            self.assertFalse(self.events["parameters"][name]["defaultValue"])
        subscription, = self.events["resources"]
        for name in ("deployApproved", "soleConsumerVerified", "recoveryVerified"):
            self.assertIn(name, subscription["condition"])
        props = subscription["properties"]
        self.assertTrue(props["filter"]["subjectBeginsWith"].endswith("/inputs/blobs/synthetic-t22/"))
        dest = props["deadLetterWithResourceIdentity"]
        self.assertEqual(dest["identity"]["type"], "SystemAssigned")
        self.assertEqual(dest["deadLetterDestination"]["endpointType"], "StorageBlob")
        self.assertEqual(dest["deadLetterDestination"]["properties"]["blobContainerName"], "eventgrid-failed")
