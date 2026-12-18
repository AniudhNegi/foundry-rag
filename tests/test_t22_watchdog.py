"""Cleanup acceptance uses an in-memory ARM provider and virtual clock; no Azure calls."""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
watchdog = importlib.import_module("t22_watchdog")
sys.path.pop(0)


class Arm:
    def __init__(self, run, rows):
        self.run, self.rows = run, rows
        self.stack = None
        self.present = set()
        self.deletes = []
        self.fail_next = False
        self.permissions = [{"actions": ["*"], "notActions": []}]

    def call(self, method, resource, version, query=None):
        if self.fail_next:
            self.fail_next = False
            raise watchdog.Unavailable("synthetic provider interruption")
        if resource.endswith("/Microsoft.Authorization/permissions"):
            return {"value": self.permissions}
        if method == "DELETE":
            self.deletes.append((resource, query))
            self.stack = None
            self.present.clear()
            return {}
        if resource == watchdog.stack_id(self.run):
            return self.stack
        return {} if resource in self.present else None

    def deploy(self, rows=None):
        self.present = {r["id"] for r in self.rows}
        self.stack = {"id": watchdog.stack_id(self.run),
                      "tags": {"purpose": "foundry-rag-synthetic-t22", "smokeRun": self.run.run_id,
                               "expiresUtc": self.run.expires},
                      "properties": {"resources": rows if rows is not None else self.rows,
                                     "provisioningState": "Succeeded"}}


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.started = datetime(2026, 12, 18, tzinfo=timezone.utc)
        self.run = watchdog.Run.new("mock22", self.started, "a" * 32,
                                    self.started + timedelta(hours=2, minutes=45))
        prefix = f"/subscriptions/{self.run.subscription}/resourceGroups/{self.run.resource_group}/providers"
        self.rows = [{"id": prefix + "/Microsoft.Network/publicIPAddresses/fdrt22-mock22-vpn-ip",
                      "apiVersion": "2024-05-01"}]
        self.manifest = {"run": asdict(self.run), "resources": self.rows}
        self.azure = Arm(self.run, self.rows)

    def arm(self):
        return watchdog.arm(self.manifest, watchdog.fingerprint(self.manifest), self.azure,
                            self.started - timedelta(minutes=1))

    def test_arm_authenticated_empty_inventory_and_pinned_hash(self):
        self.assertEqual(self.arm()["run_id"], self.run.run_id)
        with self.assertRaises(ValueError):
            watchdog.validate(self.manifest, "0" * 64)
        self.azure.present.add(self.rows[0]["id"])
        with self.assertRaises(ValueError):
            self.arm()

    def test_missing_delete_permission_refuses_arming(self):
        self.azure.permissions[0]["notActions"] = ["*/delete"]
        with self.assertRaises(ValueError):
            self.arm()

    def test_parent_delete_covers_child_removed_with_parent(self):
        parent = self.rows[0]
        self.rows.append({"id": parent["id"] + "/fakeChildren/default", "apiVersion": "2024-05-01"})
        self.azure.permissions[0]["notActions"] = ["*/fakeChildren/delete"]
        self.arm()

    def test_short_run_manifest_keeps_its_cleanup_and_expiry(self):
        run = watchdog.Run.new("mock22", self.started, "a" * 32,
                               self.started + timedelta(minutes=45),
                               cleanup_after=timedelta(minutes=45), expire_after=timedelta(minutes=90))
        manifest = {**self.manifest, "run": asdict(run)}
        self.assertEqual(watchdog.validate(manifest, watchdog.fingerprint(manifest)), run)

    def test_existing_stack_cannot_be_adopted(self):
        self.azure.deploy()
        with self.assertRaises(ValueError):
            self.arm()

    def test_no_delete_before_absolute_wake(self):
        self.azure.deploy()
        self.assertEqual(watchdog.tick(self.manifest, self.azure, self.started), "waiting")
        self.assertFalse(self.azure.deletes)

    def test_delete_only_stack_resources_and_verify_each_id_absent(self):
        self.arm()
        self.azure.deploy()
        now = watchdog.utc(self.run.watch_at)
        self.assertEqual(watchdog.tick(self.manifest, self.azure, now), "deleting")
        self.assertEqual(watchdog.tick(self.manifest, self.azure, now), "verified-absent")
        self.assertEqual(self.azure.deletes, [(watchdog.stack_id(self.run), {
            "unmanageAction.Resources": "delete", "unmanageAction.ResourceGroups": "detach",
            "unmanageAction.ManagementGroups": "detach"})])

    def test_wrong_tags_or_extra_managed_resource_stop_deletion(self):
        for mutate in (lambda s: s["tags"].update(smokeRun="other"),
                       lambda s: s["properties"]["resources"].append({"id": "/unknown"})):
            self.azure.deploy(deepcopy(self.rows))
            mutate(self.azure.stack)
            with self.assertRaises(ValueError):
                watchdog.tick(self.manifest, self.azure, watchdog.utc(self.run.watch_at))
        self.assertFalse(self.azure.deletes)

    def test_partial_deployment_and_deleting_state(self):
        self.azure.deploy([])
        self.assertEqual(watchdog.tick(self.manifest, self.azure, watchdog.utc(self.run.watch_at)), "deleting")
        self.azure.deploy()
        for state in ("Deleting", "deleting"):
            self.azure.stack["properties"]["provisioningState"] = state
            watchdog.tick(self.manifest, self.azure, watchdog.utc(self.run.watch_at))
        self.assertEqual(len(self.azure.deletes), 1)

    def test_absent_stack_with_remaining_resources_cannot_report_success(self):
        self.azure.present.add(self.rows[0]["id"])
        with self.assertRaises(watchdog.Unavailable):
            watchdog.tick(self.manifest, self.azure, watchdog.utc(self.run.expires))

    def test_retry_then_recovery_with_virtual_clock(self):
        self.azure.deploy()
        self.azure.fail_next = True
        clock = [watchdog.utc(self.run.watch_at)]
        def pause(seconds):
            clock[0] += timedelta(seconds=seconds)
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            watchdog.watch(self.manifest, self.azure, clock=lambda: clock[0], pause=pause)
        phases = [json.loads(line)["phase"] for line in output.getvalue().splitlines()]
        self.assertEqual(phases, ["retry", "deleting", "verified-absent"])

    def test_no_verified_cleanup_by_deadline_fails(self):
        self.azure.present.add(self.rows[0]["id"])
        with patch("sys.stdout", new_callable=io.StringIO):
            with self.assertRaises(RuntimeError):
                watchdog.watch(self.manifest, self.azure, clock=lambda: watchdog.utc(self.run.expires))

    def test_reject_unknown_scope_duplicate_ids_and_far_future_start(self):
        for field, value in (("id", "/subscriptions/other/providers/x/y"),
                             ("id", self.rows[0]["id"] + "/../shared"),
                             ("apiVersion", "bad")):
            manifest = deepcopy(self.manifest)
            manifest["resources"][0][field] = value
            with self.assertRaises(ValueError):
                watchdog.validate(manifest, watchdog.fingerprint(manifest))
        with self.assertRaises(ValueError):
            watchdog.arm(self.manifest, watchdog.fingerprint(self.manifest), self.azure,
                         self.started - timedelta(hours=1))

    def test_each_arm_call_exchanges_new_oidc_token_without_local_cli(self):
        settings = {"T22_TEARDOWN_TENANT_ID": "1" * 36, "T22_TEARDOWN_CLIENT_ID": "2" * 36,
                    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://github.example/token?run=1",
                    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "runner-fixture"}
        replies = [{"value": "oidc"}, {"access_token": "arm"}, None] * 2
        with patch.dict(os.environ, settings), patch.object(watchdog, "_json", side_effect=replies) as request:
            azure = watchdog.GitHubArm()
            for _ in range(2):
                self.assertIsNone(azure.call("GET", self.rows[0]["id"], self.rows[0]["apiVersion"]))
            self.assertEqual(request.call_count, 6)
            self.assertIn("audience=api%3A%2F%2FAzureADTokenExchange", request.call_args_list[0].args[0].full_url)


if __name__ == "__main__":
    unittest.main()
