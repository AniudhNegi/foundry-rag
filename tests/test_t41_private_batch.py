from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import io
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from foundry_rag.t41_private_batch import execute, load_plan, validate_plan
from foundry_rag.entra_api import Unauthorized

TENANT = "11111111-1111-1111-1111-111111111111"
AUDIENCE = "22222222-2222-2222-2222-222222222222"
CLIENT = "33333333-3333-3333-3333-333333333333"
OWNER = "44444444-4444-4444-4444-444444444444"
OUTSIDE = "55555555-5555-5555-5555-555555555555"


class Response:
    def __init__(self, status, body=b'{"error":"source_not_found"}', headers=()):
        self.status, self.body, self.headers = status, io.BytesIO(body), headers
    def read(self, limit):
        return self.body.read(limit)
    def getheaders(self):
        return self.headers


class Connections:
    def __init__(self, responses):
        self.responses, self.calls, self.timeouts = list(responses), [], []
    def __call__(self, host, **kwargs):
        owner = self
        self.timeouts.append(kwargs["timeout"])
        class Connection:
            def request(self, method, path, body=None, headers=None):
                owner.calls.append((host, method, path, body, dict(headers)))
            def getresponse(self):
                response = owner.responses.pop(0)
                if callable(response):
                    return response()
                if isinstance(response, Exception):
                    raise response
                return response
            def close(self):
                pass
        return Connection()


def plan(checks, *, acl="outside", cutoff=2000):
    run = "c41f23d11"
    host = f"fdrt40-{run}-api.internal.synthetic.uksouth.azurecontainerapps.io"
    expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    return {"run": run, "host": host, "commit": "a" * 40, "cutoff_ms": cutoff,
            "identity": {"tenant": TENANT, "audience": AUDIENCE, "client": CLIENT,
                         "oid": OUTSIDE if acl == "outside" else OWNER, "acl": acl},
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
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.root.chmod(0o700)
        self.source, self.citation, self.job = "a" * 64, "b" * 64, "c" * 64
        self.trace = "1" * 32
        self.clock, self.mono = 1000, 1.0

    def token(self, *, key=None, acl="outside", **changes):
        now = datetime.now(timezone.utc)
        claims = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
                  "aud": AUDIENCE, "azp": CLIENT, "tid": TENANT,
                  "oid": OUTSIDE if acl == "outside" else OWNER, "ver": "2.0",
                  "scp": "Sources.Read Sources.Write", "nbf": now - timedelta(minutes=1),
                  "iat": now - timedelta(minutes=1), "exp": now + timedelta(minutes=5)}
        return jwt.encode({**claims, **changes}, key or self.key, algorithm="RS256", headers={"kid": "synthetic-key"})

    def run_batch(self, p, transport, token=None):
        return execute(p, token or self.token(acl=p["identity"]["acl"]), directory=self.root,
                       clock_ms=lambda: self.clock, monotonic=lambda: self.mono,
                       connection=transport, select_key=lambda _: self.key.public_key())

    def denied(self, name="outside-answer", *, op="answer", source=None, acl="outside"):
        row = {"id": name, "operation": op, "source": source or self.source, "acl": acl,
               "expected_status": 404, "trace": "absent"}
        if op == "answer":
            row["question"] = "What is the cited synthetic marker?"
        if op in {"preview", "media"}:
            row["citation"] = self.citation
        if op == "failure":
            row["job"] = self.job
        return row

    def test_exact_seventeen_denials_one_signed_identity_and_media(self):
        rows = [self.denied(f"{op}-{i}", op=op, source=f"{i+1:064x}")
                for i in range(5) for op in ("answer", "preview", "status")]
        rows += [self.denied("failure", op="failure", source=f"{1:064x}"),
                 self.denied("audio-media", op="media", source=f"{5:064x}")]
        transport = Connections([Response(404) for _ in rows[:-2]] +
                                [Response(404, b'{"error":"not_available"}'), Response(404)])
        token = self.token()
        result = self.run_batch(plan(rows), transport, token)
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["checks"]), 17)
        self.assertTrue(all(r["verified"] and r["status"] == 404 for r in result["checks"]))
        self.assertTrue(all(call[4]["Authorization"] == "Bearer " + token for call in transport.calls))
        self.assertEqual(transport.calls[-1][2], f"/v1/collections/synthetic-t22/sources/{5:064x}/citations/{self.citation}/media")
        self.assertEqual(transport.calls[-2][2], f"/v1/collections/synthetic-t22/sources/{1:064x}/failures")
        self.assertTrue(all(0 < t <= 1 for t in transport.timeouts))
        self.assertNotIn(token, (self.root / "c41f23d11.t41-batch.json").read_text())
        self.assertEqual(len(list(self.root.glob("*.attempted"))), 18)
        self.assertEqual(len(list(self.root.glob("*.json"))), 18)

    def test_wrong_signed_claims_and_mixed_identities_fail_before_transport(self):
        p = plan([self.denied()])
        tokens = [self.token(oid=OWNER), self.token(key=self.other), self.token(tid=OWNER),
                  self.token(aud=OWNER), self.token(azp=OWNER), self.token(scp="Sources.Write"),
                  self.token(iss="https://untrusted.invalid"), self.token(ver="1.0"),
                  self.token(idtyp="app"), self.token(exp=0)]
        for token in tokens:
            with self.subTest(token=token[:10]):
                transport = Connections([])
                with self.assertRaises((Unauthorized, ValueError)):
                    self.run_batch(p, transport, token)
                self.assertFalse(transport.calls)
        with self.assertRaisesRegex(ValueError, "one exact ACL"):
            validate_plan(plan([self.denied(), self.denied("revoked", op="preview", acl="revoked")]))
        self.assertFalse(list(self.root.iterdir()))

    def test_fault_replay_uses_collection_failure_route_and_exact_generation(self):
        rows = [{"id": "failed", "operation": "failure", "source": self.source,
                 "job": self.job, "generation": 1, "acl": "operator", "expected_status": 200,
                 "expected_state": "failed", "expected_trace_id": self.trace, "trace": "absent"},
                {"id": "replay", "operation": "replay", "source": self.source,
                 "job": self.job, "generation": 1, "acl": "operator", "expected_status": 202,
                 "expected_state": "pending", "expected_trace_id": self.trace, "trace": "absent"},
                {"id": "ready", "operation": "status", "source": self.source,
                 "acl": "operator", "expected_status": 200, "expected_state": "ready", "trace": "absent"}]
        failed = {"failures": [{"job_id": self.job, "generation": 1, "phase": "failed", "trace_id": self.trace}], "can_replay": True}
        accepted = {"job_id": self.job, "generation": 2, "state": "pending", "trace_id": self.trace}
        transport = Connections([Response(200, json.dumps(failed).encode()), Response(202, json.dumps(accepted).encode()),
                                 Response(200, json.dumps({"source": self.source, "status": "ready"}).encode())])
        p = plan(rows, acl="operator")
        with self.assertRaises(Unauthorized):
            self.run_batch(p, Connections([]), self.token(acl="operator", scp="Sources.Read"))
        receipt = self.run_batch(p, transport)
        self.assertEqual(len(transport.calls), 3)
        self.assertEqual(transport.calls[0][2], f"/v1/collections/synthetic-t22/sources/{self.source}/failures")
        self.assertEqual(transport.calls[1][2], f"/v1/collections/synthetic-t22/sources/{self.source}/failures/{self.job}/replay")
        self.assertEqual(json.loads(transport.calls[1][3]), {"generation": 1})
        self.assertEqual(receipt["checks"][1]["journal_trace_id"], self.trace)
        with self.assertRaises(FileExistsError):
            self.run_batch(p, Connections([]))

    def positive(self):
        row = {"id": "answer", "operation": "answer", "source": self.source,
               "question": "What exact synthetic number?", "acl": "operator", "expected_status": 200,
               "expected_marker": "1.29", "expected_version": "version-pinned",
               "citation": self.citation, "trace": "required"}
        claim = {"quote": "Document D: 1.29", "version": row["expected_version"],
                 "locator": {"page": 2}, "citation_url": f"/v1/collections/synthetic-t22/sources/{self.source}/citations/{self.citation}"}
        return row, claim

    def test_positive_marker_and_version_citation_trace(self):
        row, claim = self.positive()
        data = {"abstained": False, "claims": [claim]}
        transport = Connections([Response(200, json.dumps(data).encode(), (("X-Foundry-Query-Trace", self.trace),))])
        receipt = self.run_batch(plan([row], acl="operator"), transport)
        self.assertEqual(json.loads(transport.calls[0][3]), {"question": row["question"]})
        self.assertTrue(receipt["checks"][0]["verified"])
        self.assertEqual(receipt["checks"][0]["trace_id"], self.trace)
        self.assertNotIn("1.29", (self.root / "c41f23d11.t41-batch.json").read_text())

    def test_wrong_positive_marker_wrong_status_or_trace_persists_unverified_check(self):
        row, claim = self.positive()
        bad = dict(claim, version="wrong")
        transport = Connections([Response(200, json.dumps({"abstained": False, "claims": [bad]}).encode(),
                                          (("X-Foundry-Query-Trace", self.trace),))])
        with self.assertRaisesRegex(ValueError, "pinned marker"):
            self.run_batch(plan([row], acl="operator"), transport)
        saved = json.loads((self.root / "c41f23d11.t41-batch.answer.json").read_text())
        self.assertFalse(saved["verified"])
        self.assertEqual(saved["status"], 200)
        self.assertFalse(json.loads((self.root / "c41f23d11.t41-batch.json").read_text())["complete"])
        for key, bad in (("operation", "arbitrary"), ("expected_status", 202), ("trace", "absent")):
            with self.assertRaises(ValueError):
                validate_plan(plan([dict(row, **{key: bad})], acl="operator"))

    def test_mid_batch_expiry_stops_next_request_and_preserves_prior_receipt(self):
        rows = [self.denied(), self.denied("preview", op="preview")]
        transport = Connections([Response(404), Response(404)])
        original = transport.__call__
        def connection(*args, **kwargs):
            if transport.calls:
                raise AssertionError("no second request")
            conn = original(*args, **kwargs)
            close = conn.close
            def closed():
                close()
                self.clock = 2000
            conn.close = closed
            return conn
        with self.assertRaises(TimeoutError):
            execute(plan(rows), self.token(), directory=self.root,
                    clock_ms=lambda: self.clock, monotonic=lambda: self.mono,
                    connection=connection, select_key=lambda _: self.key.public_key())
        saved = json.loads((self.root / "c41f23d11.t41-batch.json").read_text())
        self.assertFalse(saved["complete"])
        self.assertEqual(len(saved["checks"]), 1)
        self.assertTrue(saved["checks"][0]["verified"])
        self.assertEqual(len(transport.calls), 1)

    def test_monotonic_expiry_or_status_trace_mismatch_preserves_partial_receipt(self):
        rows = [self.denied(), self.denied("preview", op="preview"), self.denied("status", op="status")]
        def expired():
            self.mono = 2.0
            return Response(404)
        transport = Connections([Response(404), expired, Response(404)])
        with self.assertRaises(TimeoutError):
            self.run_batch(plan(rows), transport)
        saved = json.loads((self.root / "c41f23d11.t41-batch.json").read_text())
        self.assertEqual([r["verified"] for r in saved["checks"]], [True, False])
        self.assertEqual(len(transport.calls), 2)

    def test_denied_trace_rejects_and_records_status_without_body(self):
        transport = Connections([Response(404, headers=(("X-Foundry-Query-Trace", self.trace),))])
        with self.assertRaisesRegex(ValueError, "unexpectedly created"):
            self.run_batch(plan([self.denied()]), transport)
        saved = json.loads((self.root / "c41f23d11.t41-batch.json").read_text())
        self.assertFalse(saved["complete"])
        self.assertEqual(saved["checks"][0]["trace_id"], self.trace)
        self.assertNotIn("source_not_found", json.dumps(saved))

    def test_wrong_status_is_retained_and_never_retried(self):
        transport = Connections([Response(403), Response(404)])
        with self.assertRaisesRegex(ValueError, "reviewed status"):
            self.run_batch(plan([self.denied(), self.denied("other", op="status")]), transport)
        self.assertEqual(len(transport.calls), 1)
        saved = json.loads((self.root / "c41f23d11.t41-batch.json").read_text())
        self.assertFalse(saved["complete"])
        self.assertEqual(saved["checks"][0]["status"], 403)
        self.assertFalse(saved["checks"][0]["verified"])

    def test_wrong_failure_route_envelope_rejected(self):
        transport = Connections([Response(404, b'{"error":"source_not_found"}')])
        with self.assertRaisesRegex(ValueError, "denial envelope"):
            self.run_batch(plan([self.denied("wrong-failure", op="failure")]), transport)
        self.assertFalse(json.loads((self.root / "c41f23d11.t41-batch.json").read_text())["checks"][0]["verified"])

    def test_loads_only_exact_pinned_plan_and_bounds_cutoff(self):
        raw = json.dumps(plan([self.denied()]), separators=(",", ":")).encode()
        path = self.root / "plan.json"
        path.write_bytes(raw)
        self.assertEqual(load_plan(path, sha256(raw).hexdigest())["run"], "c41f23d11")
        with self.assertRaisesRegex(ValueError, "differs"):
            load_plan(path, "f" * 64)
        self.clock = 2000
        with self.assertRaisesRegex(ValueError, "current reviewed window"):
            self.run_batch(plan([self.denied()]), Connections([]))
