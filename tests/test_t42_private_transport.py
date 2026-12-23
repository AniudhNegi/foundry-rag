import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from foundry_rag.t40_smoke import SUBSCRIPTION
from foundry_rag.t42_private_transport import PrivateTransport
from foundry_rag.t42_workload import reviewed_fixtures
from scripts.t42_generate_fixtures import candidates


class PrivateTransportTest(unittest.TestCase):
    def test_exact_private_target_and_one_attempt(self):
        run = "c41abcdef"
        name = f"fdrt40-{run}-api"
        host = f"{name}.internal.synthetic.uksouth.azurecontainerapps.io"
        group = f"fdrt40-{run}-proof"
        scope = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{group}"
        target = {
            "id": f"{scope}/providers/Microsoft.App/containerApps/{name}", "location": "uksouth",
            "properties": {"environmentId": f"{scope}/providers/Microsoft.App/managedEnvironments/fdrt40-{run}",
                           "configuration": {"ingress": {"external": False, "allowInsecure": False, "fqdn": host}}},
            "tags": {"purpose": "foundry-rag-synthetic-t40", "smokeRun": run,
                     "expiresUtc": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()},
        }
        source, evidence = "1" * 64, "2" * 64
        cases = [(source, "Synthetic question?", "Cobalt", "v1")]
        seen = []

        class Connection:
            def __init__(self, hostname, **kwargs):
                self.assert_host = hostname
            def request(self, method, path, **kwargs):
                seen.append((self.assert_host, method, path))
                if path.endswith("/answer"):
                    self.row = {"abstained": False, "claims": [{"version": "v1", "quote": "Cobalt",
                                "citation_url": path.removesuffix("/answer") + "/citations/" + evidence}]}
                elif path.endswith("/status"):
                    self.row = {"source": source, "status": "ready"}
                else:
                    self.row = {"source": source}
            def getresponse(self):
                return SimpleNamespace(status=200, read=BytesIO(json.dumps(self.row).encode()).read,
                                       getheaders=lambda: [("X-Foundry-Query-Trace", "f" * 32)])
            def close(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            location = Path(tmp) / "generated"
            rows = candidates(location)
            self.assertEqual(len(rows), 30)
            self.assertFalse(any(r["normal_size_reviewed"] for r in rows))
            with self.assertRaises(ValueError):
                reviewed_fixtures(location, rows)
            for row in rows:  # mock owner review; no live scope is approved here.
                row["normal_size_reviewed"] = True
            fixtures = reviewed_fixtures(location, rows)
            kwargs = dict(run=run, host=host, target=target, token="dummy.synthetic.jwt",
                          fixtures=fixtures, cases=cases, connection=Connection)
            adapter = PrivateTransport(**kwargs)
            self.assertEqual(adapter.query(cases[0], 2), {"outcome": "ok", "trace_id": "f" * 32})
            self.assertEqual(adapter.upload(*fixtures[0], 2), source)
            self.assertEqual(adapter.status(source, 2), "ready")
            with self.assertRaises(ValueError):
                adapter.upload(*fixtures[0], 2)
            with self.assertRaises(ValueError):
                adapter.status("3" * 64, 2)
            with self.assertRaises(ValueError):
                PrivateTransport(**{**kwargs, "host": "public.example"})
            self.assertEqual(len(seen), 3)

    def test_query_server_wall_interval_and_monotonic_duration(self):
        from foundry_rag.operations import operation, observe_with
        from unittest.mock import patch
        events = []
        with patch("foundry_rag.operations.time.time_ns", side_effect=[1000000000, 1030000000]):
            with observe_with(events.append, monotonic=iter([90000000, 120000000]).__next__):
                with operation("query", version="a" * 64):
                    pass
        self.assertEqual(events[0]["start_utc_ms"], 1000)
        self.assertEqual(events[0]["end_utc_ms"], 1030)
        self.assertEqual(events[0]["duration_ms"], 30)
        self.assertEqual(len(events[0]["trace_id"]), 32)

    def test_json_pin_and_execution_cutoff(self):
        from hashlib import sha256
        from foundry_rag.t42_private_transport import load_pinned_json, execute_reviewed
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "plan.json"
            raw = b'{"example":true}'
            p.write_bytes(raw)
            self.assertEqual(load_pinned_json(p, sha256(raw).hexdigest(), limit=99), {"example": True})
            with self.assertRaises(ValueError):
                load_pinned_json(p, "a" * 64, limit=99)
            with self.assertRaises(ValueError):
                execute_reviewed({}, (), "not-used", execute=False, directory=tmp)
