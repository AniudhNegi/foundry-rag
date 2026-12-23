from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import fingerprint
from t41_inventory import CombinedStagingRun, inventory
from t43_revision_stage import RevisionStage
from foundry_rag.staging_recovery import AnswerEvidence, RecoveryError


class TestRevisionStage(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        self.run = CombinedStagingRun.new("c41local1", self.start, "a"*32,
                                         self.start + timedelta(hours=2))
        self.manifest = inventory(self.run, "5b55257f-3868-4b63-a7b0-e395df4dca09")
        self.pin = fingerprint(self.manifest)
        self.time = self.start + timedelta(minutes=10)
        self.cleanup = True
        self.maintenance = True
        self.active_jobs = 0
        self.queue_active = 0
        self.stopped = True
        self.external = False
        self.calls = []
        self.old = self.run.stack + "-api--base"
        self.candidate = self.run.stack + "-api--t43-candidate"
        self.old_digest = "sha256:" + "a"*64
        self.candidate_digest = "sha256:" + "b"*64
        self.traffic = self.old
        self.bad_probe = None
        self.recovery_env = None
        self.stage = RevisionStage(self.manifest, self.pin, command=self.cli,
                                   cleanup_verified=lambda run: self.cleanup,
                                   private_observe=self.observe, now=lambda: self.time)

    def observe(self, run):
        return {"run": run.run_id, "fixture_only_read_route": True,
                "producer_writes_blocked": self.maintenance,
                "replay_dispatch_blocked": True, "durable_inflight": self.active_jobs,
                "worker_generation": 2}

    def tags(self):
        return {"smokeRun": self.run.run_id, "purpose": "foundry-rag-synthetic-t40",
                "expiresUtc": self.run.expires}

    def cli(self, args):
        self.calls.append(args)
        self.assertEqual(args[-5:], ["--subscription", self.run.subscription,
                                        "--only-show-errors", "--output", "json"])
        if args[1:3] == ["resource", "show"]:
            resource = args[args.index("--ids")+1]
            if resource == self.stage.function_id:
                return {"id": resource, "tags": self.tags(),
                        "properties": {"state": "Stopped" if self.stopped else "Running"}}
            self.assertEqual(resource, self.stage.queue_id)
            return {"id": resource, "properties": {"countDetails":{
                "activeMessageCount":self.queue_active, "scheduledMessageCount":0,
                "deadLetterMessageCount":1, "transferMessageCount":0,
                "transferDeadLetterMessageCount":0}}}
        self.assertEqual(args[args.index("--name")+1], self.stage.app)
        self.assertEqual(args[args.index("--resource-group")+1], self.run.resource_group)
        if args[1:3] == ["containerapp", "show"]:
            return {"id":self.stage.app_id,"tags":self.tags(),"properties":{
                "configuration":{"ingress":{"external": self.external,
                    "traffic":[{"revisionName":self.traffic, "weight":100}]}}}}
        if args[1:4] == ["containerapp", "revision", "show"]:
            revision = args[args.index("--revision")+1]
            self.assertIn(revision, (self.old, self.candidate))
            digest = self.old_digest if revision == self.old else self.candidate_digest
            image = "fdrt40" + self.run.run_id + ".azurecr.io/foundry-api@" + digest
            env = [{"name": "FOUNDRY_SEARCH_INDEX", "value": "synthetic-t22"}]
            if revision == self.candidate and self.recovery_env:
                env = [{"name":kv.split("=",1)[0], "value":kv.split("=",1)[1]} for kv in self.recovery_env]
            elif revision == self.old:
                values = {
                    "FOUNDRY_BLOB_ENDPOINT":"https://fdrt40c41local1.blob.core.windows.net",
                    "FOUNDRY_COSMOS_ENDPOINT":"https://fdrt40-c41local1.documents.azure.com",
                    "FOUNDRY_SEARCH_ENDPOINT":"https://fdrt40-c41local1.search.windows.net",
                    "FOUNDRY_EMBEDDING_DIMENSIONS":"1536", "AZURE_CLIENT_ID":"id",
                    "ENTRA_TENANT_ID":"tenant", "ENTRA_API_CLIENT_ID":"api",
                    "ENTRA_ALLOWED_CLIENT_IDS":"fixture", "FOUNDRY_OPENAI_ENDPOINT":"https://example.openai.azure.com",
                    "FOUNDRY_EMBEDDING_DEPLOYMENT":"embedding", "FOUNDRY_ANSWER_DEPLOYMENT":"answer",
                    "FOUNDRY_EMBEDDING_VERSION":"embedding-v1", "FOUNDRY_RERANK_ORIGIN":"https://rerank.internal",
                    "FOUNDRY_T24_FAILURES":"1", "FOUNDRY_T27_SNAPSHOTS":"1"}
                env.extend({"name":k,"value":v} for k,v in values.items())
                env.append({"name":"FOUNDRY_RERANK_TOKEN","secretRef":"reranker-token"})
            return {"id":self.stage.app_id + "/revisions/" + revision,
                    "properties":{"template":{"containers":[{"name":"api", "image":image,
                        "env":env}]},
                        "active":True,"healthState":"Healthy","provisioningState":"Provisioned"}}
        if args[1:4] == ["containerapp", "revision", "copy"]:
            self.assertEqual(args[args.index("--from-revision")+1], self.old)
            self.assertEqual(args[args.index("--image")+1].split("@")[1], self.candidate_digest)
            if "--replace-env-vars" in args:
                self.recovery_env=args[args.index("--replace-env-vars")+1:args.index("--name")]
            return {}
        if args[1:5] == ["containerapp", "ingress", "traffic", "set"]:
            self.traffic = args[args.index("--revision-weight")+1].split("=")[0]
            return {}
        if args[1:4] in (["containerapp","revision","set-mode"],
                          ["containerapp","revision","deactivate"]):
            return {}
        self.fail("unexpected command")

    def probe(self, run, revision, index):
        self.assertEqual(run, self.run)
        return AnswerEvidence(index, "1.29", True, self.bad_probe != revision, True, True)

    def execute(self):
        return self.stage.rollback(known_good_revision=self.old,
                                   known_good_digest=self.old_digest,
                                   candidate_digest=self.candidate_digest,
                                   compatibility_verified=True, answer_probe=self.probe)

    def test_rollback_traffic_and_scope_but_not_restore(self):
        result = self.execute()
        self.assertEqual(self.traffic, self.old)
        self.assertTrue(result["traffic_rolled_back"])
        self.assertEqual(result["dead_letter_count"], 1)
        self.assertFalse(result["staging_validated"])
        self.assertFalse(result["logical_restore_proved"])
        self.assertEqual(result["actions"], ("containerapp revision set-mode",
                         "containerapp ingress traffic", "containerapp revision copy",
                         "containerapp ingress traffic", "containerapp ingress traffic",
                         "containerapp revision deactivate"))

    def test_required_cleanup_and_maintenance(self):
        self.cleanup = False
        with self.assertRaisesRegex(RecoveryError, "teardown"):
            self.execute()
        self.assertFalse(self.calls)
        self.cleanup = True
        self.maintenance = False
        with self.assertRaisesRegex(RecoveryError, "maintenance"):
            self.execute()
        self.assertFalse(self.calls)

    def test_queue_drain_and_stopped_worker(self):
        self.queue_active = 1
        with self.assertRaisesRegex(RecoveryError, "queue not drained"):
            self.execute()
        self.assertFalse(self.stage.actions)
        self.queue_active = 0
        self.stopped = False
        with self.assertRaisesRegex(RecoveryError, "worker"):
            self.execute()
        self.assertFalse(self.stage.actions)

    def test_public_app_and_cutoff(self):
        self.external = True
        with self.assertRaisesRegex(RecoveryError, "not private"):
            self.execute()
        self.assertFalse(self.stage.actions)
        self.external = False
        self.time = self.start + timedelta(hours=5)
        with self.assertRaisesRegex(RecoveryError, "test window"):
            self.execute()
        self.assertFalse(self.stage.actions)

    def test_candidate_probe_failure_prevents_attestation(self):
        self.bad_probe = self.candidate
        with self.assertRaisesRegex(RecoveryError, "candidate answer"):
            self.execute()
        self.assertNotIn("containerapp revision deactivate", self.stage.actions)

    def test_candidate_can_route_to_verified_recovery_database_without_write_routes(self):
        result = self.stage.rollback(known_good_revision=self.old,
                                    known_good_digest=self.old_digest,
                                    candidate_digest=self.candidate_digest,
                                    compatibility_verified=True, answer_probe=self.probe,
                                    recovery_target_verified=lambda _: True)
        self.assertTrue(result["recovery_target_routed"])
        self.assertEqual(result["candidate_index"], "synthetic-t43-c41local1")
        self.assertIn("FOUNDRY_COSMOS_DATABASE=foundry-recovery-c41local1", self.recovery_env)
        self.assertIn("FOUNDRY_RERANK_TOKEN=secretref:reranker-token", self.recovery_env)
        self.assertFalse(any(x.startswith("FOUNDRY_T24_FAILURES=") for x in self.recovery_env))
        self.assertFalse(result["worker_upgrade_proved"])
        self.assertFalse(result["logical_restore_proved"])
        self.assertFalse(result["staging_validated"])

    def test_pin_rejects_unreviewed_target(self):
        with self.assertRaises(ValueError):
            RevisionStage(self.manifest, "b"*64, command=self.cli,
                          cleanup_verified=lambda _: True, private_observe=self.observe)
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
