"""Strong Cosmos failure records and conditional, single-job replay outbox."""

import json
import re
from itertools import islice

from ..catalog.cosmos_scope import PRIMARY, access_database, database_name
from ..contracts import digest, SourceState
from ..blob_ingress import source_id, ingestion_job_id
from ..catalog.cosmos_publication import CatalogError, cosmos_headers, _ETAG, _ENDPOINT
from ..durable_pdf_worker import PdfJobRef
from ..extractors.private_formats import DEFAULT, check_formats, from_name

REASONS = {
    "invalid_document": "Check that the document is a supported, readable PDF.",
    "event_delivery_failed": "Delivery failed; verify the source and retry this job.",
    "provider_rejected": "Check the configured provider and its permissions.",
    "retry_budget": "Retries exhausted; correct the underlying failure before replay.",
    "job_not_enrolled": "The source is no longer enrolled for this processing scope.",
    "job_unavailable": "The registered job is unavailable.",
    "upload_not_eligible": "This upload is outside the supported processing profile.",
    "processing_failed": "Processing failed; review the redacted operator trace.",
}
_FIELDS = ("id", "sourceKey", "kind", "job_id", "tenant", "collection", "source", "policy",
           "version", "generation", "phase", "reason", "trace_id", "ttl")


class ReplayConflict(ValueError):
    pass


class FailureJournal:
    def __init__(self, store, *, published=lambda ref: False):
        self.store, self.access = store, store.access
        self.published = published

    def _url(self, key=None):
        return self.access.endpoint + f"/dbs/{access_database(self.access)}/colls/jobs/docs" + ("/" + key if key else "")

    def _headers(self, partition, strong=False):
        return cosmos_headers(self.access.get_token, partition, strong=strong)

    def read(self, ref):
        key = digest("t24_failure", ref.job_id)
        status, row = self.access.request("GET", self._url(key), self._headers(ref.source_key, True), None)
        if status == 404:
            return None
        if status != 200:
            raise CatalogError("failure record unavailable")
        self.validate(row, ref)
        job = self.store.lookup_job(ref.source_key, ref.job_id)
        if not job or any(row[k] != job.get(k) for k in ("tenant", "collection", "source", "policy", "version")):
            raise CatalogError("failure record differs from registered job")
        return row

    @staticmethod
    def validate(row, ref):
        if (not isinstance(row, dict) or any(k not in row for k in _FIELDS)
                or (row["id"], row["sourceKey"], row["job_id"], row["kind"]) !=
                (digest("t24_failure", ref.job_id), ref.source_key, ref.job_id, "t24_failure")
                or type(row["generation"]) is not int or not 0 <= row["generation"] <= 3
                or row["phase"] not in {"failed", "ready", "pending", "dispatched"}
                or row["reason"] not in REASONS
                or row["ttl"] != -1
                or row["trace_id"] != digest("t24_trace", ref.source_key, ref.job_id)[:32]
                or not isinstance(row.get("_etag"), str) or not _ETAG.fullmatch(row["_etag"])):
            raise CatalogError("invalid failure record")

    def _write(self, ref, row, previous):
        headers = self._headers(ref.source_key)
        headers["Content-Type"] = "application/json"
        if previous:
            headers["If-Match"] = previous["_etag"]
        body = json.dumps({k: row[k] for k in _FIELDS}).encode()
        status, result = self.access.request("PUT" if previous else "POST",
                                            self._url(row["id"] if previous else None), headers, body)
        if status in (409, 412):
            return None
        if status != (200 if previous else 201):
            raise CatalogError("failure state write unavailable")
        self.validate(result, ref)
        if any(result[k] != row[k] for k in _FIELDS):
            raise CatalogError("failure state acknowledgement differs")
        return result

    def finish(self, ref, generation, outcome):
        if type(generation) is not int or not 0 <= generation <= 3:
            raise ValueError("invalid replay generation")
        job = self.store.lookup_job(ref.source_key, ref.job_id)
        if job is None:
            raise CatalogError("registered job unavailable")
        if self.published(ref):
            outcome = {"state": "ready"}
        for _ in range(4):
            previous = self.read(ref)
            if previous and (previous["generation"] != generation or previous["phase"] == "ready"):
                return previous  # A late activity cannot overwrite a newer replay or success.
            if previous and previous["phase"] == "failed" and outcome.get("state") != "ready":
                return previous
            if not previous and generation != 0:
                raise ReplayConflict("replay record unavailable")
            row = {k: job[k] for k in ("tenant", "collection", "source", "policy", "version")}
            row.update(id=digest("t24_failure", ref.job_id), sourceKey=ref.source_key,
                       kind="t24_failure", job_id=ref.job_id, generation=generation,
                       phase="ready" if outcome.get("state") == "ready" else "failed",
                       reason=outcome.get("reason") if outcome.get("reason") in REASONS else "processing_failed",
                       trace_id=digest("t24_trace", ref.source_key, ref.job_id)[:32], ttl=-1)
            saved = self._write(ref, row, previous)
            if saved:
                return saved
        raise CatalogError("failure state changed concurrently")

    def replay(self, ref, generation):
        if type(generation) is not int or not 0 <= generation < 3:
            raise ReplayConflict("replay budget exhausted")
        for _ in range(4):
            row = self.read(ref)
            if row and row["generation"] == generation + 1:
                return row  # Retry of the same request, even after dispatch or completion.
            if not row or row["generation"] != generation or row["phase"] != "failed":
                raise ReplayConflict("job is not a replayable failure")
            saved = self._write(ref, {**row, "generation": generation + 1, "phase": "pending"}, row)
            if saved:
                return saved
        raise ReplayConflict("replay changed concurrently")

    def dispatched(self, ref, generation):
        row = self.read(ref)
        if row and row["generation"] == generation and row["phase"] in {"pending", "dispatched"}:
            self._write(ref, {**row, "phase": "dispatched"}, row)

    def query(self, partition=None):
        query = "SELECT TOP 20 * FROM c WHERE c.kind = 't24_failure'"
        if partition is None:
            query += " AND c.phase IN ('pending', 'dispatched')"
        query += " ORDER BY c._ts " + ("DESC" if partition else "ASC")
        scan = getattr(self.access, "failure_query", None)
        if scan is None:
            raise CatalogError("failure query adapter is not configured")
        try:
            rows = list(islice(scan(query, partition), 20))
        except Exception:
            raise CatalogError("failure query unavailable") from None
        for row in rows:
            ref = PdfJobRef(row["sourceKey"], row["job_id"])
            self.validate(row, ref)
            if partition and row["sourceKey"] != partition:
                raise CatalogError("failure query crossed source scope")
        return rows


class FailureQuery:
    """Use the native SDK for cross-partition ordering and continuation handling."""

    def __init__(self, endpoint, credential, *, client_factory=None, database=PRIMARY):
        if not _ENDPOINT.fullmatch(endpoint):
            raise ValueError("expected Azure Cosmos endpoint")
        if client_factory is None:
            from azure.cosmos import CosmosClient
            client_factory = CosmosClient
        self.client = client_factory(endpoint, credential=credential, consistency_level="Strong",
                                     connection_timeout=10, read_timeout=10, retry_total=2)
        self.container = self.client.get_database_client(database_name(endpoint, database)).get_container_client("jobs")

    def __call__(self, query, partition):
        options = {"query": query, "max_item_count": 20}
        if partition is None:
            options["enable_cross_partition_query"] = True
        else:
            options["partition_key"] = partition
        return self.container.query_items(**options)

    def close(self):
        self.client.close()


def eligible(ref, *, store, access, blobs, entries, pipeline, private_formats=DEFAULT):
    """Recheck immutable input, current policy and revocation before every replay."""
    check_formats(private_formats)
    job = store.lookup_job(ref.source_key, ref.job_id)
    if not job or job.get("pipeline") != pipeline:
        return False
    entry = next((e for e in entries if (e.tenant, e.collection, e.policy) ==
                  (job.get("tenant"), job.get("collection"), job.get("policy"))), None)
    modality = from_name(job.get("name", ""), private_formats, prefix=entry.prefix) if entry else None
    if modality is None:
        return False
    source = source_id(blobs.account_name, job["name"])
    if (job.get("container") != "inputs" or job.get("source") != source
            or ref.source_key != digest("source", entry.tenant, source)
            or ref.job_id != ingestion_job_id(entry.tenant, source, job.get("version"), pipeline, job.get("reconcile_epoch"))):
        return False
    binding = access.source_binding(entry.tenant, entry.collection, job["source"])
    if not binding or any(binding.get(k) != job.get(k) for k in
                          ("policy", "name", "account", "container", "sourceKey")):
        return False
    catalog = access.open_catalog(entry.tenant, entry.collection, job["source"])
    if catalog is None or catalog.is_revoked():
        return False
    if job.get("reconcile_epoch") is not None:
        from ..contracts import SourceVersion
        version = SourceVersion(entry.tenant, source, job["version"], entry.policy, modality)
        if not catalog.permits(version, job["reconcile_epoch"]):
            return False
    properties = blobs.get_blob_client("inputs", job["name"]).get_blob_properties()
    return (blobs.account_name == job["account"] and properties.version_id == job["version"]
            and properties.etag.strip('"') == job["etag"])


def worker_journal(store, access):
    def published(ref):
        job = store.lookup_job(ref.source_key, ref.job_id)
        if job is None:
            return False
        binding = access.source_binding(job["tenant"], job["collection"], job["source"])
        if not binding or binding["policy"] != job["policy"]:
            return False
        catalog = access.open_catalog(job["tenant"], job["collection"], job["source"])
        manifest = catalog.active_manifest() if catalog is not None else None
        return bool(manifest and manifest[0].state is SourceState.ACTIVE
                    and (manifest[0].tenant_id, manifest[0].source_id,
                                  manifest[0].version, manifest[0].access_policy_id) ==
                    (job["tenant"], job["source"], job["version"], job["policy"]))
    return FailureJournal(store, published=published)
