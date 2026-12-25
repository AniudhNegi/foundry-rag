from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from datetime import datetime, timedelta, timezone

from foundry_rag.t41_private_batch import execute, load_plan, validate_plan


class Response:
    def __init__(self, status, body=b"{}", headers=()):
        self.status, self.body, self.headers = status, body, headers
    def read(self, _limit):
        return self.body
    def getheaders(self):
        return self.headers


class Connections:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []
    def __call__(self, host, **kwargs):
        owner = self
        class Connection:
            def request(self, method, path, body=None, headers=None):
                owner.calls.append((host, method, path, body, dict(headers)))
            def getresponse(self):
                return owner.responses.pop(0)
            def close(self):
                pass
        return Connection()


def plan(checks):
    run = "c41f23d11"
    host = f"fdrt40-{run}-api.internal.synthetic.uksouth.azurecontainerapps.io"
    expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    return {"run": run, "host": host, "commit": "a" * 40, "cutoff_ms": 2000,
            "target": {"id": "/subscriptions/9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9/resourceGroups/fdrt40-c41f23d11-proof/providers/Microsoft.App/containerApps/fdrt40-c41f23d11-api",
                       "name": f"fdrt40-{run}-api", "resourceGroup": f"fdrt40-{run}-proof",
                       "location": "UK South",
                       "properties": {"environmentId": "/subscriptions/9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9/resourceGroups/fdrt40-c41f23d11-proof/providers/Microsoft.App/managedEnvironments/fdrt40-c41f23d11",
                                      "configuration": {"ingress": {"fqdn": host, "external": False,
                                                                       "allowInsecure": False}}},
                       "tags": {"smokeRun": run, "purpose": "foundry-rag-synthetic-t40",
                                "expiresUtc": expires}},
            "checks": checks}


class T41PrivateBatchTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.root.chmod(0o700)
        self.source, self.citation, self.job = "a" * 64, "b" * 64, "c" * 64

    def denied(self, name="outside-answer"):
        return {"id": name, "operation": "answer", "source": self.source, "acl": "outside",
                "expected_status": 404, "trace": "absent"}

    def test_exact_denied_answer_and_preview_share_one_in_memory_token(self):
        rows = [self.denied(), {"id": "revoked-preview", "operation": "preview",
                "source": self.source, "citation": self.citation, "acl": "revoked",
                "expected_status": 404, "trace": "absent"}]
        transport = Connections([Response(404), Response(404)])
        receipt = execute(plan(rows), "synthetic.token", directory=self.root, now_ms=1000,
                          connection=transport)
        self.assertEqual([r["status"] for r in receipt["checks"]], [404, 404])
        self.assertTrue(all(call[4]["Authorization"] == "Bearer synthetic.token" for call in transport.calls))
        self.assertNotIn("synthetic.token", (self.root / "c41f23d11.t41-batch.json").read_text())
        self.assertEqual(transport.calls[1][2],
                         f"/v1/collections/synthetic-t22/sources/{self.source}/citations/{self.citation}")

    def test_fault_replay_and_ready_checks_are_exact_and_never_retried(self):
        rows = [{"id": "failed", "operation": "failure", "source": self.source,
                 "job": self.job, "acl": "operator", "expected_status": 200,
                 "expected_state": "failed", "trace": "optional"},
                {"id": "replay", "operation": "replay", "source": self.source,
                 "job": self.job, "generation": 1, "acl": "operator",
                 "expected_status": 202, "trace": "optional"},
                {"id": "ready", "operation": "status", "source": self.source,
                 "acl": "operator", "expected_status": 200,
                 "expected_state": "ready", "trace": "optional"}]
        transport = Connections([Response(200, b'{"status":"failed"}'), Response(202),
                                 Response(200, b'{"status":"ready"}')])
        execute(plan(rows), "synthetic.token", directory=self.root, now_ms=1000,
                connection=transport)
        self.assertEqual(len(transport.calls), 3)
        self.assertEqual(transport.calls[1][2],
                         f"/v1/collections/synthetic-t22/sources/{self.source}/failures/{self.job}/replay")
        self.assertEqual(json.loads(transport.calls[1][3]), {"generation": 1})
        with self.assertRaises(FileExistsError):
            execute(plan(rows), "synthetic.token", directory=self.root, now_ms=1000,
                    connection=Connections([]))

    def test_rejects_acl_status_trace_and_unreviewed_routes_before_transport(self):
        bad = self.denied()
        bad["expected_status"] = 200
        with self.assertRaisesRegex(ValueError, "denied ACL"):
            validate_plan(plan([bad]))
        bad = self.denied()
        bad["operation"] = "arbitrary"
        with self.assertRaisesRegex(ValueError, "invalid reviewed"):
            validate_plan(plan([bad]))
        transport = Connections([Response(404, headers=(("X-Foundry-Query-Trace", "1" * 32),))])
        with self.assertRaisesRegex(ValueError, "unexpectedly created"):
            execute(plan([self.denied()]), "synthetic.token", directory=self.root,
                    now_ms=1000, connection=transport)

    def test_loads_only_exact_pinned_plan_and_bounds_cutoff(self):
        raw = json.dumps(plan([self.denied()]), separators=(",", ":")).encode()
        path = self.root / "plan.json"
        path.write_bytes(raw)
        self.assertEqual(load_plan(path, sha256(raw).hexdigest())["run"], "c41f23d11")
        with self.assertRaisesRegex(ValueError, "differs"):
            load_plan(path, "f" * 64)
        with self.assertRaisesRegex(ValueError, "current reviewed window"):
            execute(plan([self.denied()]), "synthetic.token", directory=self.root,
                    now_ms=2000, connection=Connections([]))
