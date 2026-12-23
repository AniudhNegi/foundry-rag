import json
import unittest

from foundry_rag.staging_job_restore import JobPin, restore_job
from foundry_rag.staging_recovery import RecoveryError, Scope


class JobRestoreTests(unittest.TestCase):
    def setUp(self):
        self.scope = Scope.synthetic("c41local1")
        self.pin = JobPin("12345678-1234-1234-1234-123456789012", "synthetic-t22/synthetic.pdf",
                          "2026-12-23T00:00:00Z", "blob-etag", "synthetic-t41-media-v1", 3)
        source, self.partition, key = self.pin.identity(self.scope)
        self.original = {"id":key,"sourceKey":self.partition,"tenant":self.pin.tenant,
                         "collection":"synthetic-t22","source":source,"policy":"synthetic-t22",
                         "account":"fdrt40c41local1","container":"inputs","name":self.pin.name,
                         "version":self.pin.version,"etag":self.pin.etag,"pipeline":self.pin.pipeline,
                         "reconcile_epoch":3,"ttl":-1,"status":"ready","_etag":"cosmos-etag"}
        self.destination = None
        self.grant = True
        self.gate = True
        self.acl = "a"*64
        self.calls = []

    def request(self, method, url, headers, data):
        self.calls.append((method,url))
        self.assertTrue(url.startswith("https://fdrt40-c41local1.documents.azure.com/dbs/"))
        self.assertEqual(json.loads(headers["x-ms-documentdb-partitionkey"]), [self.partition])
        if method == "POST":
            self.assertIn("/dbs/foundry-recovery-c41local1/colls/jobs/docs", url)
            self.assertEqual(headers["If-None-Match"], "*")
            self.assertEqual(headers["x-ms-documentdb-is-upsert"], "false")
            self.destination = json.loads(data)
            return 201, self.destination
        self.assertEqual(method, "GET")
        self.assertEqual(headers["x-ms-consistency-level"], "Strong")
        if "/dbs/foundry-operations/" in url:
            return 200, self.original
        return (404, {}) if self.destination is None else (200, self.destination)

    def execute(self):
        return restore_job(self.scope,self.pin,expected_group=self.scope.resource_group,
                           get_token=lambda:"fake-token",request=self.request,
                           write_gate=lambda _:self.gate,
                           target_grant_verified=lambda *_:self.grant,
                           current_acl_hash=lambda:self.acl)

    def test_exact_isolated_copy_not_runtime_or_pitr_claim(self):
        result=self.execute()
        self.assertTrue(result["logical_copy_exact"])
        self.assertFalse(result["pitr_proved"])
        self.assertFalse(result["recovered_runtime_proved"])
        self.assertEqual(result["jobs_restored"],1)
        self.assertNotIn("_etag",self.destination)

    def test_exact_ready_current_reconciliation_reason_is_preserved(self):
        from hashlib import sha256
        self.original["reconciliation_reason"] = "current"
        result = self.execute()
        expected = {k:v for k,v in self.original.items() if k != "_etag"}
        self.assertEqual(self.destination, expected)
        self.assertEqual(result["job_manifest_hash"], sha256(json.dumps(
            expected, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest())

    def test_unknown_or_mismatched_reconciliation_reason_is_rejected_before_write(self):
        for status, reason in (("ready", "arbitrary"), ("ready", "superseded"),
                               ("ready", None), ("queued", "current"),
                               ("failed", "current"), ("failed", "source_unavailable")):
            with self.subTest(status=status, reason=reason):
                self.original.update(status=status, reconciliation_reason=reason)
                with self.assertRaisesRegex(RecoveryError, "unreviewed job reconciliation state"):
                    self.execute()
        self.assertIsNone(self.destination)
        self.assertNotIn("POST", [m for m,_ in self.calls])

    def test_existing_target_never_overwrites(self):
        self.destination={"unrelated":"row"}
        with self.assertRaisesRegex(RecoveryError,"already exists"):
            self.execute()
        self.assertNotIn("POST",[m for m,_ in self.calls])

    def test_bad_original_scope_or_unknown_data(self):
        self.original["policy"]="outside"
        with self.assertRaises(RecoveryError):
            self.execute()
        self.original["policy"]="synthetic-t22"
        self.original["unexpected"]="not approved"
        with self.assertRaises(RecoveryError):
            self.execute()
        self.assertNotIn("POST",[m for m,_ in self.calls])

    def test_grant_and_gate(self):
        self.grant=False
        with self.assertRaises(RecoveryError):
            self.execute()
        self.assertEqual(self.calls,[])
        self.grant=True
        self.gate=False
        with self.assertRaises(RecoveryError):
            self.execute()
        self.assertNotIn("POST",[m for m,_ in self.calls])


if __name__=="__main__":
    unittest.main()
