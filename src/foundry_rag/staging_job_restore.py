"""Private T43 logical restore data-plane primitives for an isolated Cosmos DB.

Only one reviewed synthetic Blob job may be copied; never overwrite existing
records, ACLs or source catalogs. A private adapter provides the credential and
request callable, after provisioning exact isolated database scope. No network
entrypoint or Cosmos PITR claim. The recovered runtime must independently prove
it consumes this job, not the original catalog.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from .blob_ingress import ingestion_job_id, source_id
from .contracts import digest
from .cosmos_publication import cosmos_headers
from .staging_recovery import RecoveryError, Scope
from .staging_names import names_for


def _canonical(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _hash(row):
    return sha256(_canonical(row)).hexdigest()


@dataclass(frozen=True)
class JobPin:
    tenant: str
    name: str
    version: str
    etag: str
    pipeline: str
    epoch: int

    def identity(self, scope):
        if (not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", self.tenant)
                or not re.fullmatch(r"synthetic-t22/[A-Za-z0-9_-]{1,100}\.pdf", self.name)
                or not isinstance(self.version, str) or not 1 <= len(self.version) <= 128
                or not isinstance(self.etag, str) or not 1 <= len(self.etag) <= 128
                or self.pipeline not in {"synthetic-t40-v1", "synthetic-t41-text-v1", "synthetic-t41-media-v1"}
                or type(self.epoch) is not int or self.epoch < 1):
            raise RecoveryError("job does not match approved synthetic PDF scope")
        source = source_id(names_for(scope.run_id).storage, self.name)
        partition = digest("source", self.tenant, source)
        key = ingestion_job_id(self.tenant, source, self.version, self.pipeline, self.epoch)
        return source, partition, key


def restore_job(scope: Scope, pin: JobPin, *, expected_group, get_token,
                request, write_gate, target_grant_verified, current_acl_hash):
    """Strong original read, conditional create in isolated jobs, exact readback.

    current_acl_hash is independently observed for the existing app. We do not
    copy any ACL or entitlement records from the historical backup.
    """
    scope.check(expected_group)
    if not scope.run_id.startswith("c41"):
        raise RecoveryError("combined staging scope is required")
    source, partition, key = pin.identity(scope)
    host = f"https://{scope.cosmos}.documents.azure.com"
    original = host + "/dbs/foundry-operations/colls/jobs/docs/" + key
    destination = host + "/dbs/" + scope.recovery_database + "/colls/jobs/docs"
    destination_item = destination + "/" + key
    if target_grant_verified(scope, destination) is not True:
        raise RecoveryError("isolated recovery Cosmos grant not verified")

    before_acl = current_acl_hash()
    if not isinstance(before_acl, str) or not re.fullmatch(r"[a-f0-9]{64}", before_acl):
        raise RecoveryError("current access evidence unavailable")
    read_headers = lambda: cosmos_headers(get_token, partition, strong=True)
    status, row = request("GET", original, read_headers(), None)
    expected = {"id": key, "sourceKey": partition, "tenant": pin.tenant,
                "collection": "synthetic-t22", "source": source,
                "policy": "synthetic-t22", "account": names_for(scope.run_id).storage,
                "container": "inputs", "name": pin.name, "version": pin.version,
                "etag": pin.etag, "pipeline": pin.pipeline, "reconcile_epoch": pin.epoch,
                "ttl": -1}
    if (status != 200 or not isinstance(row, dict)
            or any(row.get(k) != v for k, v in expected.items())
            or row.get("status") not in {"ready", "queued", "failed"}
            or row.get("kind") is not None):
        raise RecoveryError("original immutable job readback mismatch")
    # Fail closed on unknown application fields (never snapshot arbitrary
    # sensitive content). Cosmos-generated system metadata is not job state.
    allowed = set(expected) | {"status", "reconciled", "current_version", "current_etag"}
    # ArtifactCleaner._state marks the active current source job ready/current.
    # Preserve that exact metadata when present, but never restore a failed,
    # superseded, fabricated or mismatched reconciliation reason.
    if "reconciliation_reason" in row:
        if row["status"] != "ready" or row["reconciliation_reason"] != "current":
            raise RecoveryError("unreviewed job reconciliation state")
        allowed.add("reconciliation_reason")
    system = {"_rid", "_self", "_etag", "_attachments", "_ts"}
    if set(row) - allowed - system:
        raise RecoveryError("unreviewed job fields")
    snapshot = {k: v for k, v in row.items() if k not in system}
    if len(_canonical(snapshot)) > 8192:
        raise RecoveryError("synthetic job snapshot too large")
    status, existing = request("GET", destination_item, read_headers(), None)
    if status != 404:
        raise RecoveryError("isolated restore target already exists or is inaccessible")
    if current_acl_hash() != before_acl or write_gate(scope) is not True:
        raise RecoveryError("maintenance, current access or cutoff changed")
    headers = cosmos_headers(get_token, partition, strong=False)
    headers.update({"Content-Type":"application/json", "If-None-Match":"*",
                    "x-ms-documentdb-is-upsert":"false"})
    status, _ = request("POST", destination, headers, _canonical(snapshot))
    if status != 201:
        # A conflict/timeout cannot authorize replay or overwriting.
        raise RecoveryError("conditional restore not confirmed")
    status, restored = request("GET", destination_item, read_headers(), None)
    if (status != 200 or not isinstance(restored, dict)
            or {k: v for k, v in restored.items() if k not in system} != snapshot
            or current_acl_hash() != before_acl):
        raise RecoveryError("restored state/access mismatch")
    return {"job_manifest_hash": _hash(snapshot), "acl_hash": before_acl,
            "jobs_restored": 1, "logical_copy_exact": True,
            "target_database": scope.recovery_database, "pitr_proved": False,
            "recovered_runtime_proved": False}
