from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import Unavailable, fingerprint  # noqa: E402
from t40_teardown import StagingRun, reviewed, stage_stack, tick  # noqa: E402


class FakeArm:
    def __init__(self, records):
        self.records = records
        self.deletions = []

    def call(self, verb, item, version, query=None):
        if verb == "DELETE":
            self.deletions.append(item)
            return {}
        return self.records.get(item)


class TestT40Teardown(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 20, 4, tzinfo=timezone.utc)
        self.run = StagingRun.new("test2020", self.start, "a" * 32, self.start + timedelta(hours=2))
        self.group = f"/subscriptions/{self.run.subscription}/resourceGroups/{self.run.resource_group}/providers/"
        p = self.run.stack
        suffixes = {
            "foundation": f"Microsoft.Network/virtualNetworks/{p}",
            "function-storage": "Microsoft.Storage/storageAccounts/fdrt40fntest2020",
            "publisher": f"Microsoft.App/managedEnvironments/{p}",
            "functions": f"Microsoft.Web/sites/{p}-fn",
            "runtime": f"Microsoft.App/containerApps/{p}-api",
            "events": f"Microsoft.EventGrid/systemTopics/{p}-blob/eventSubscriptions/synthetic-inputs-created",
        }
        self.manifest = {"run": asdict(self.run), "stages": {
            k: [{"id": self.group + v, "apiVersion": "2024-03-01"}] for k, v in suffixes.items()
        }}
        self.pin = fingerprint(self.manifest)
        self.now = self.start + timedelta(hours=2, minutes=46)

    def record(self, stage, resources):
        return {"id": stage_stack(self.run, stage),
                "tags": {"purpose": "foundry-rag-synthetic-t40", "smokeRun": self.run.run_id,
                         "expiresUtc": self.run.expires},
                "properties": {"resources": resources, "provisioningState": "Succeeded"}}

    def test_waits_and_tears_down_in_reverse_order(self):
        stages = self.manifest["stages"]
        arm = FakeArm({stage_stack(self.run, s): self.record(s, stages[s]) for s in ("runtime", "events")})
        self.assertEqual(tick(self.manifest, self.pin, arm, self.start), "waiting")
        self.assertEqual(arm.deletions, [])
        self.assertEqual(tick(self.manifest, self.pin, arm, self.now), "deleting-events")
        arm.records.pop(stage_stack(self.run, "events"))
        self.assertEqual(tick(self.manifest, self.pin, arm, self.now), "deleting-runtime")
        arm.records.clear()
        self.assertEqual(tick(self.manifest, self.pin, arm, self.now), "verified-absent")

    def test_provider_utc_spelling_and_in_progress_delete(self):
        stage = "functions"
        scope = stage_stack(self.run, stage)
        record = self.record(stage, self.manifest["stages"][stage])
        record["tags"]["expiresUtc"] = self.run.expires.replace("+00:00", "Z")
        arm = FakeArm({scope: record})
        self.assertEqual(tick(self.manifest, self.pin, arm, self.now), "deleting-functions")
        self.assertEqual(arm.deletions, [scope])
        record["properties"]["provisioningState"] = "DeletingResources"
        self.assertEqual(tick(self.manifest, self.pin, arm, self.now), "deleting-functions")
        self.assertEqual(arm.deletions, [scope])
        record["properties"]["provisioningState"] = "Succeeded"
        for unexpected in (None, self.run.expires.removesuffix("+00:00"),
                           (self.start + timedelta(hours=4, seconds=1)).isoformat()):
            with self.subTest(unexpected=unexpected):
                record["tags"]["expiresUtc"] = unexpected
                with self.assertRaisesRegex(ValueError, "ownership"):
                    tick(self.manifest, self.pin, arm, self.now)
        self.assertEqual(arm.deletions, [scope])

    def test_does_not_delete_unknown_or_untracked_resources(self):
        runtime = stage_stack(self.run, "runtime")
        arm = FakeArm({runtime: self.record("runtime", [{"id": self.group + "Other/resource"}])})
        with self.assertRaisesRegex(ValueError, "unknown resource"):
            tick(self.manifest, self.pin, arm, self.now)
        self.assertEqual(arm.deletions, [])
        asset = self.manifest["stages"]["events"][0]["id"]
        arm = FakeArm({asset: {"id": asset}})
        with self.assertRaisesRegex(Unavailable, "without its reviewed stack"):
            tick(self.manifest, self.pin, arm, self.now)
        self.assertEqual(arm.deletions, [])

    def test_early_abort_removes_only_exact_prepared_identity(self):
        from t40_foundry_access import grants
        runtime = next(grants(self.run))[2]
        version = "2023-01-31"
        self.manifest["stages"]["foundation"].append({"id": runtime, "apiVersion": version})
        pin = fingerprint(self.manifest)
        props = {"principalId": "5b55257f-3868-4b63-a7b0-e395df4dca09"}
        remote = {"id": runtime, "tags": {"purpose": "foundry-rag-synthetic-t40",
                  "smokeRun": self.run.run_id, "expiresUtc": self.run.expires.replace("+00:00", "Z")},
                  "properties": props}
        arm = FakeArm({runtime: remote})
        self.assertEqual(tick(self.manifest, pin, arm, self.now), "removing-prepared-identities")
        self.assertEqual(arm.deletions, [runtime])
        arm.deletions.clear()
        remote["tags"]["expiresUtc"] = "expired and unreviewed"
        with self.assertRaisesRegex(ValueError, "ownership"):
            tick(self.manifest, pin, arm, self.now)
        self.assertEqual(arm.deletions, [])

    def test_wrong_scope_and_role_type_fail_even_with_recomputed_pin(self):
        self.manifest["stages"]["events"][0]["id"] = self.group + "Microsoft.Storage/storageAccounts/other"
        with self.assertRaisesRegex(ValueError, "type not approved"):
            reviewed(self.manifest, fingerprint(self.manifest))
        self.manifest["stages"]["events"][0]["id"] = self.group.replace("-proof", "-wrong") + "Microsoft.EventGrid/x/y"
        with self.assertRaisesRegex(ValueError, "inventory entry"):
            reviewed(self.manifest, fingerprint(self.manifest))


class TestT40Inventory(unittest.TestCase):
    def test_exact_staging_inventory_and_preview(self):
        from t40_check_preview import check
        from t40_inventory import inventory

        start = datetime(2026, 12, 20, 4, tzinfo=timezone.utc)
        run = StagingRun.new("test2020", start, "a" * 32, start + timedelta(hours=2))
        manifest = inventory(run, "5b55257f-3868-4b63-a7b0-e395df4dca09")
        pin = fingerprint(manifest)
        stages = manifest["stages"]
        found = [entry["id"] for entry in stages["foundation"]]
        self.assertTrue(any(resource.endswith("/Microsoft.ServiceBus/namespaces/fdrt40-test2020") for resource in found))
        self.assertTrue(any(x["id"].endswith("/namespaces/fdrt40-test2020-relay") for x in stages["publisher"]))
        self.assertEqual(len(stages["events"]), 1)
        from t40_teardown import prepared_runtime_ids
        prepared = prepared_runtime_ids(run)
        foundation_preview = {"status": "Succeeded", "changes": [
            {"resourceId": res, "changeType": "NoChange" if res.casefold() in prepared else "Create"}
            for res in found
        ]}
        check(manifest, pin, "foundation", foundation_preview)
        identity_row = next(x for x in foundation_preview["changes"] if x["changeType"] == "NoChange")
        identity_row["changeType"] = "Modify"
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            check(manifest, pin, "foundation", foundation_preview)

        preview = {"status": "Succeeded", "changes": [
            {"resourceId": e["id"], "changeType": "Create"} for e in stages["publisher"]
        ]}
        check(manifest, pin, "publisher", preview)
        endpoint = next(res for res in found if res.endswith("/privateEndpoints/fdrt40-test2020-search"))
        nic = endpoint.replace("/privateEndpoints/", "/networkInterfaces/") + ".nic.28c35fea-2099-4cf5-8ad9-473547bc9423"
        ignored = {"changeType": "Ignore", "resourceId": nic}
        observed = [{"id": nic, "endpoint": endpoint}]
        preview["changes"].append(ignored)
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            check(manifest, pin, "publisher", preview)
        check(manifest, pin, "publisher", preview, observed)
        with self.assertRaisesRegex(ValueError, "unverified"):
            check(manifest, pin, "publisher", preview, [{"id": nic, "endpoint": endpoint + "-unknown"}])
        ignored["changeType"] = "Modify"
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            check(manifest, pin, "publisher", preview, observed)
        preview["changes"].pop()
        preview["changes"][0]["changeType"] = "Modify"
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            check(manifest, pin, "publisher", preview)


class TestT40FoundryGrants(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 12, 20, 4, tzinfo=timezone.utc)
        self.run = StagingRun.new("test2020", start, "a" * 32, start + timedelta(hours=2))

    def test_only_exact_runtime_principals_can_be_revoked(self):
        from t40_foundry_access import grants, remove_owned

        expected = list(grants(self.run))
        self.assertEqual(len(expected), 2)
        foundry, role, identity, assignment = expected[0]
        principal = "84bfbead-e151-42ef-ad16-7151606690e4"
        arm = FakeArm({
            identity: {"id": identity, "tags": {"smokeRun": self.run.run_id,
                                                  "purpose": "foundry-rag-synthetic-t40"},
                       "properties": {"principalId": principal}},
            assignment: {"id": assignment, "properties": {
                "scope": foundry, "roleDefinitionId": role, "principalId": principal,
                "principalType": "ServicePrincipal",
            }},
        })
        self.assertTrue(remove_owned(self.run, arm))
        self.assertEqual(arm.deletions, [assignment])
        arm.deletions.clear()
        arm.records[assignment]["properties"]["principalType"] = "Group"
        with self.assertRaisesRegex(ValueError, "unexpected Foundry grant"):
            remove_owned(self.run, arm)
        self.assertEqual(arm.deletions, [])

    def test_arm_refuses_read_only_foundry_cleanup_grant(self):
        from t40_foundry_access import assert_absent, grants

        scope, _, _, _ = next(grants(self.run))
        r = {"actions": ["Microsoft.Authorization/roleAssignments/read"], "notActions": []}
        arm = FakeArm({scope + "/providers/Microsoft.Authorization/permissions": {"value": [r]}})
        with self.assertRaisesRegex(ValueError, "separately authorized"):
            assert_absent(self.run, arm)
        self.assertEqual(arm.deletions, [])
