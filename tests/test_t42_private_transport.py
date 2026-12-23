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

    def test_current_profile_enforces_100_minute_cleanup_before_marker_or_network(self):
        from unittest.mock import Mock, patch
        from foundry_rag.t42_private_transport import execute_reviewed
        now = 1_800_000_000
        expiry = datetime.fromtimestamp(now + 115 * 60, timezone.utc).isoformat()
        target = {"tags": {"expiresUtc": expiry}}
        plan = {"run": "c41fabcde", "host": "not-used", "target": target,
                "fixture_pin": "a" * 64, "cases": [], "start_not_before_ms": now * 1000,
                "deadline_ms": (now + 20 * 60) * 1000, "commit": "b" * 40,
                "ready_pin": "c" * 64}
        connection = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            with patch("foundry_rag.t42_private_transport.PrivateTransport",
                       side_effect=ValueError("transport reached")) as transport:
                with self.assertRaisesRegex(ValueError, "100-minute cleanup margin"):
                    execute_reviewed(plan, (), "not-used", execute=True, directory=tmp,
                                     now=now, connection=connection)
                transport.assert_not_called()
                # Exactly 100 minutes remains permitted, and old c41 retains 90.
                with self.assertRaisesRegex(ValueError, "transport reached"):
                    execute_reviewed(dict(plan, deadline_ms=(now + 15 * 60) * 1000),
                                     (), "not-used", execute=True, directory=tmp,
                                     now=now, connection=connection)
                with self.assertRaisesRegex(ValueError, "transport reached"):
                    execute_reviewed(dict(plan, run="c41abcdef"), (), "not-used",
                                     execute=True, directory=tmp, now=now, connection=connection)
            connection.assert_not_called()
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_current_five_profile_accepts_exact_generated_set_and_preserves_legacy(self):
        from foundry_rag.t42_private_transport import guard_current_load_profile
        from hashlib import sha256
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "generated"
            rows = candidates(directory)
            for row in rows:
                row["normal_size_reviewed"] = True
            fixtures = reviewed_fixtures(directory, rows)
            guard_current_load_profile("c41fabcde", fixtures)
            self.assertTrue(all(row["normal_size_reviewed"] is True for row, _ in fixtures))
            # Valid hash/pin alone does not let a video fixture into c41f.
            video = b"synthetic video candidate bytes"
            file = directory / "parked.mp4"
            file.write_bytes(video)
            rows[0] = {"file": file.name, "sha256": sha256(video).hexdigest(), "modality": "video",
                       "bytes": len(video), "media_ms": 1000, "normal_size_reviewed": True}
            generic = reviewed_fixtures(directory, rows)
            guard_current_load_profile("c41abcdef", generic)
            with self.assertRaisesRegex(ValueError, "only reviewed synthetic PDF/text"):
                guard_current_load_profile("c41fabcde", generic)
            # A different rehashed PDF cannot silently replace canonical bytes.
            original, path = fixtures[0]
            alternate = b"%PDF-1.4\nlocal alternate"
            path.write_bytes(alternate)
            changed = [(dict(original, sha256=sha256(alternate).hexdigest(), bytes=len(alternate)), path),
                       *fixtures[1:]]
            with self.assertRaisesRegex(ValueError, "canonical generated"):
                guard_current_load_profile("c41fabcde", changed)

    def test_current_profile_main_rejects_reviewed_video_before_token_or_execution(self):
        import sys
        from hashlib import sha256
        from unittest.mock import patch
        from foundry_rag.t42_private_transport import main
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "generated"
            rows = candidates(directory)
            for row in rows:
                row["normal_size_reviewed"] = True
            receipt_dir = Path(tmp) / "receipt"
            receipt_dir.mkdir(mode=0o700)
            plan_path = Path(tmp) / "plan.json"
            def write_pins():
                raw = json.dumps(rows).encode()
                (directory / "manifest.json").write_bytes(raw)
                plan = json.dumps({"run": "c41fabcde", "fixture_pin": sha256(raw).hexdigest()}).encode()
                plan_path.write_bytes(plan)
                return ["t42_transport", "--plan", str(plan_path), "--plan-pin", sha256(plan).hexdigest(),
                        "--fixtures", str(directory), "--receipt-dir", str(receipt_dir), "--execute-reviewed"]
            valid = write_pins()
            with (patch.object(sys, "argv", valid), patch.object(sys.stdin, "isatty", return_value=True),
                  patch("getpass.getpass", return_value="synthetic.token.value") as get,
                  patch("foundry_rag.t42_private_transport.execute_reviewed",
                        return_value={"kind": "client-observations-only", "queries": [], "ingestions": []}) as execute):
                main()
                get.assert_called_once()
                execute.assert_called_once()
            video = b"synthetic-video-candidate"
            file = directory / "parked.mp4"
            file.write_bytes(video)
            rows[0] = {"file": file.name, "sha256": sha256(video).hexdigest(), "modality": "video",
                       "bytes": len(video), "media_ms": 1000, "normal_size_reviewed": True}
            invalid = write_pins()
            with (patch.object(sys, "argv", invalid), patch.object(sys.stdin, "isatty", return_value=True),
                  patch("getpass.getpass") as get,
                  patch("foundry_rag.t42_private_transport.execute_reviewed") as execute):
                with self.assertRaisesRegex(ValueError, "only reviewed synthetic PDF/text"):
                    main()
                get.assert_not_called()
                execute.assert_not_called()
            self.assertEqual(list(receipt_dir.iterdir()), [])

    def test_current_profile_direct_execution_rejects_before_marker_or_connection(self):
        import time
        from hashlib import sha256
        from unittest.mock import Mock
        from foundry_rag.t42_private_transport import execute_reviewed
        run = "c41fabcde"
        prefix = f"fdrt40-{run}"
        host = prefix + "-api.internal.synthetic.uksouth.azurecontainerapps.io"
        group = prefix + "-proof"
        scope = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{group}"
        target = {
            "id": scope+"/providers/Microsoft.App/containerApps/"+prefix+"-api",
            "location": "uksouth",
            "properties": {"environmentId": scope+"/providers/Microsoft.App/managedEnvironments/"+prefix,
                           "configuration": {"ingress": {"external": False, "allowInsecure": False, "fqdn": host}}},
            "tags": {"purpose": "foundry-rag-synthetic-t40", "smokeRun": run,
                     "expiresUtc": (datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()},
        }
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)/"generated"
            rows = candidates(directory)
            for row in rows:
                row["normal_size_reviewed"] = True
            video = b"generated video placeholder"
            file = directory/"parked.mp4"
            file.write_bytes(video)
            rows[0] = {"file": file.name, "sha256": sha256(video).hexdigest(), "modality": "video",
                       "bytes": len(video), "media_ms": 1000, "normal_size_reviewed": True}
            fixtures = reviewed_fixtures(directory, rows)
            now = time.time()
            plan = {"run": run, "host": host, "target": target, "fixture_pin": sha256(json.dumps(rows).encode()).hexdigest(),
                    "cases": [["1"*64, "What is the marker?", "Synthetic", "v1"]],
                    "start_not_before_ms": int((now-1)*1000), "deadline_ms": int((now+300)*1000),
                    "commit": "a"*40, "ready_pin": "b"*64}
            receipt_dir = Path(tmp)/"receipt"
            receipt_dir.mkdir(mode=0o700)
            transport = Mock(side_effect=AssertionError("no connection permitted"))
            with self.assertRaisesRegex(ValueError, "only reviewed synthetic PDF/text"):
                execute_reviewed(plan, fixtures, "synthetic.token.value", execute=True,
                                 directory=receipt_dir, connection=transport, now=now)
            transport.assert_not_called()
            self.assertEqual(list(receipt_dir.iterdir()), [])
