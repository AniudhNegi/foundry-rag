"""New staging names identify precisely one run, never legacy or arbitrary resources."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

from foundry_rag.blob_ingress import source_id
from foundry_rag.bounded_wsgi import trace_receipts_enabled
from foundry_rag.cosmos_scope import database_from_settings, database_name
from foundry_rag.staging_job_restore import JobPin
from foundry_rag.staging_names import names_for
from foundry_rag.staging_recovery import Scope, RecoveryError
from foundry_rag.t40_smoke import SUBSCRIPTION, check_target, StagingConsole
from foundry_rag.t41_private_batch import validate_plan
from foundry_rag.t42_private_transport import PrivateTransport
from foundry_rag.t42_workload import reviewed_fixtures
from foundry_rag.t43_worker_upgrade import PackagePin, verify_deployed_content, zip_content_manifest
from scripts.t42_generate_fixtures import candidates

D12 = "c41f23d12"
D11 = "c41f23d11"


def target(run):
    names = names_for(run)
    app, group = names.app("api"), names.resource_group
    host = app + ".internal.synthetic.uksouth.azurecontainerapps.io"
    root = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{group}/providers/Microsoft.App"
    row = {"id": root + "/containerApps/" + app, "location": "UK South",
           "properties": {"environmentId": root + "/managedEnvironments/" + names.aca_env,
                          "configuration": {"ingress": {"fqdn": host, "external": False,
                                                        "allowInsecure": False}}},
           "tags": {"purpose": "foundry-rag-synthetic-t40", "smokeRun": run,
                    "expiresUtc": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}}
    return names, host, row


class D12ApplicationScope(TestCase):
    def test_wsgi_and_recovery_endpoints_match_only_the_selected_profile(self):
        for run in (D11, D12):
            names = names_for(run)
            env = {"FOUNDRY_T42_QUERY_RUN": run, "FOUNDRY_STAGE_OPERATION_LOGS": "1",
                   "FOUNDRY_T43_RECOVERY_RUN": run,
                   "FOUNDRY_COSMOS_DATABASE": "foundry-recovery-" + run,
                   "FOUNDRY_COSMOS_ENDPOINT": f"https://{names.cosmos}.documents.azure.com",
                   "FOUNDRY_SEARCH_ENDPOINT": f"https://{names.search}.search.windows.net",
                   "FOUNDRY_BLOB_ENDPOINT": f"https://{names.storage}.blob.core.windows.net",
                   "FOUNDRY_SEARCH_INDEX": "synthetic-t43-" + run}
            self.assertTrue(trace_receipts_enabled(env, "0.0.0.0"))
            self.assertEqual(database_from_settings(env), env["FOUNDRY_COSMOS_DATABASE"])
            other = names_for(D11 if run == D12 else D12)
            for field, value in (("FOUNDRY_COSMOS_ENDPOINT", f"https://{other.cosmos}.documents.azure.com"),
                                 ("FOUNDRY_SEARCH_ENDPOINT", f"https://{other.search}.search.windows.net")):
                with self.assertRaises(ValueError):
                    trace_receipts_enabled({**env, field: value}, "0.0.0.0")
                with self.assertRaises(ValueError):
                    database_from_settings({**env, field: value})
            with self.assertRaises(ValueError):
                database_from_settings({**env, "FOUNDRY_BLOB_ENDPOINT": f"https://{other.storage}.blob.core.windows.net"})
        with self.assertRaises(ValueError):
            database_name("https://fdrt40-c41f23d12.documents.azure.com", "foundry-recovery-" + D12)

    def test_recovery_scope_and_job_pin_use_the_same_physical_account(self):
        scope = Scope.synthetic(D12)
        self.assertEqual((scope.resource_group, scope.app, scope.worker, scope.namespace, scope.search, scope.cosmos),
                         ("foundry-rag-stg-d12-proof", "foundry-rag-stg-d12-api",
                          "foundry-rag-stg-d12-worker-fn-64010", "foundry-rag-stg-d12-bus-64010",
                          "foundry-rag-stg-d12-search-64010", "foundry-rag-stg-d12-cosmos-64010"))
        scope.check(scope.resource_group)
        with self.assertRaises(RecoveryError):
            replace(scope, cosmos="fdrt40-" + D12).check(scope.resource_group)
        pin = JobPin("11111111-1111-1111-1111-111111111111", "synthetic-t22/demo.pdf",
                     "v1", "etag", "synthetic-t41-media-v1", 1)
        self.assertEqual(pin.identity(scope)[0], source_id("fdragstgd12docs64010", pin.name))
        self.assertEqual(pin.identity(Scope.synthetic(D11))[0], source_id("fdrt40" + D11, pin.name))
        self.assertNotEqual(pin.identity(scope), pin.identity(Scope.synthetic(D11)))

    def test_private_browser_and_batch_reject_legacy_or_cross_run_targets(self):
        names, host, row = target(D12)
        connect = Mock()
        relay = StagingConsole(D12, host, connect=connect)
        relay.connect(host, relay.worker)
        self.assertEqual(connect.call_args.kwargs["group"], names.resource_group)
        connect.call_args.kwargs["check_app"](row)
        legacy, legacy_host, legacy_row = target(D11)
        with self.assertRaises(ValueError):
            StagingConsole(D12, legacy_host)
        with self.assertRaises(ValueError):
            check_target(legacy_row, group=legacy.resource_group, name=legacy.app("api"), host=legacy_host, run=D12)
        plan = {"run": D12, "host": host, "target": row, "commit": "a" * 40,
                "cutoff_ms": int(datetime.now(timezone.utc).timestamp()*1000),
                "identity": {"tenant": "1"*8+"-1111-1111-1111-"+"1"*12,
                             "audience": "2"*8+"-2222-2222-2222-"+"2"*12,
                             "client": "3"*8+"-3333-3333-3333-"+"3"*12,
                             "oid": "4"*8+"-4444-4444-4444-"+"4"*12, "acl": "outside"},
                "checks": [{"id": "outside-answer", "operation": "answer", "source": "a"*64,
                            "acl": "outside", "expected_status": 404, "trace": "absent", "question": "marker?"}]}
        self.assertEqual(validate_plan(plan), plan)
        for bad_host, bad_row in ((legacy_host, legacy_row), (host, legacy_row)):
            with self.assertRaises(ValueError):
                validate_plan({**plan, "host": bad_host, "target": bad_row})
        wrong_env = deepcopy(row)
        wrong_env["properties"]["environmentId"] = legacy_row["properties"]["environmentId"]
        with self.assertRaises(ValueError):
            validate_plan({**plan, "target": wrong_env})

    def test_private_load_transport_preserves_reviewed_profile_and_exact_target(self):
        _, host, row = target(D12)
        _, previous_host, previous_row = target(D11)
        with TemporaryDirectory() as tmp:
            location = Path(tmp) / "generated"
            rows = candidates(location)
            for item in rows:
                item["normal_size_reviewed"] = True
            fixtures = reviewed_fixtures(location, rows)
            connection = Mock(side_effect=AssertionError("no private request expected"))
            opts = {"run": D12, "host": host, "target": row, "token": "synthetic.token.value",
                    "fixtures": fixtures, "cases": [("a"*64, "marker?", "value", "v1")],
                    "connection": connection}
            PrivateTransport(**opts)
            for other in ({"host": previous_host}, {"target": previous_row}):
                with self.assertRaises(ValueError):
                    PrivateTransport(**{**opts, **other})
            connection.assert_not_called()

    def test_functions_content_link_requires_d12_host_storage(self):
        scope = Scope.synthetic(D12)
        commit = "b" * 40
        output = BytesIO()
        with ZipFile(output, "w") as bundle:
            bundle.writestr("FOUNDRY_SOURCE_COMMIT", commit + "\n")
            bundle.writestr("function_app.py", "# synthetic fixture\n")
        raw = output.getvalue()
        pin = PackagePin(commit, sha256(raw).hexdigest(), "c"*64, "d"*64, *zip_content_manifest(raw, commit))
        manifest = "a"*64
        etag = "0x123"
        etag_hash = sha256(etag.encode()).hexdigest()
        deployment = "11111111-1111-1111-1111-111111111111"
        worker = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{scope.resource_group}/providers/Microsoft.Web/sites/{scope.worker}"
        link = {"run": D12, "manifest_sha256": manifest, "worker_resource": worker,
                "deployment_container": "fdragstgd12func64010/function-packages", "active_verified": True,
                "complete": True, "deployment_status": 4, "deployment_event_id": deployment,
                "active_blob_name": deployment+".zip", "deployment_package_bytes": len(raw),
                "active_blob_etag": etag, "etag_canonical_sha256": etag_hash, "etag_raw_sha256": etag_hash}
        props = Mock(return_value={"size": len(raw), "etag": etag})
        download = Mock(return_value=raw)
        observed = verify_deployed_content(scope, manifest, pin, link, get_properties=props, download=download,
                                           observed_epoch_ms=1)
        self.assertEqual(observed["deployed_zip_sha256"], sha256(raw).hexdigest())
        props.reset_mock()
        download.reset_mock()
        with self.assertRaises(RecoveryError):
            verify_deployed_content(scope, manifest, pin,
                                    {**link, "deployment_container": "fdrt40fn"+D12+"/function-packages"},
                                    get_properties=props, download=download, observed_epoch_ms=1)
        props.assert_not_called()
        download.assert_not_called()
