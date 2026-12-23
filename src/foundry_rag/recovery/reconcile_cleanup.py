"""Remove only registered obsolete versions; never expose data while cleanup retries."""

import json
import re

from azure.core import MatchConditions
from azure.core.exceptions import ResourceNotFoundError
from pypdf import __version__

from ..catalog.cosmos_scope import access_database
from ..blob_ingress import ingestion_job_id
from ..providers.azure_pdf_checkpoints import job_scope
from ..providers.azure_search import SearchError, _decode
from ..contracts import Modality, SourceVersion, digest
from ..catalog.cosmos_publication import CatalogError, cosmos_headers, _ETAG
from ..query.retrieval import odata, Scope


class ArtifactCleaner:
    def __init__(self, blobs, search, store):
        self.blobs, self.search, self.store = blobs, search, store

    def verify(self, manifest):
        source, embedding, expected = manifest
        predicate = (f"tenant_id eq {odata(source.tenant_id)} and source_id eq {odata(source.source_id)} "
                     f"and source_key eq {odata(source.key)} and access_policy_id eq {odata(source.access_policy_id)}")
        seen = set()
        for skip in range(0, 100_001, 200):
            body = self.search._request("search.post.search", {
                "search": "*", "filter": predicate,
                "select": "id,tenant_id,source_id,source_key,source_version,access_policy_id,embedding_version,"
                          "modality,locator_json,ordinal,text,extractor_version,chunker_version,parent_id,content_hash",
                "top": 200, "skip": skip, "orderby": "id asc", "minimumCoverage": 100,
            })
            rows = body.get("value") if isinstance(body, dict) else None
            if (not isinstance(rows, list) or len(rows) > 200 or "@odata.nextLink" in body
                    or "@search.nextPageParameters" in body):
                raise SearchError("incomplete reconciliation verification")
            for row in rows:
                if (not isinstance(row, dict) or row.get("id") not in expected or row["id"] in seen
                        or _decode(row, Scope(source.tenant_id, (source,)), embedding) is None
                        or any(row.get(k) != value for k, value in {
                            "tenant_id": source.tenant_id, "source_id": source.source_id,
                            "source_key": source.key, "source_version": source.version,
                            "access_policy_id": source.access_policy_id, "embedding_version": embedding,
                        }.items())):
                    return False
                seen.add(row["id"])
            if len(rows) < 200:
                return seen == set(expected)
        raise SearchError("reconciliation verification exceeded its bound")

    def reset(self, catalog, source):
        revision = catalog.revision()
        if catalog.active_source() is not None:
            raise CatalogError("cannot reset a published index")
        def guard():
            if catalog.revision() != revision or catalog.active_source() is not None:
                raise CatalogError("index reset fence changed")
        self._search(source, guard)

    def _search(self, source, guard):
        predicate = (f"tenant_id eq {odata(source.tenant_id)} and source_id eq {odata(source.source_id)} "
                     f"and source_key eq {odata(source.key)}")
        # Delete the first bounded page repeatedly, rather than skipping over shrinking results.
        for _ in range(500):
            body = self.search._request("search.post.search", {
                "search": "*", "filter": predicate, "select": "id,tenant_id,source_id,source_key",
                "top": 200, "orderby": "id asc", "minimumCoverage": 100,
            })
            rows = body.get("value") if isinstance(body, dict) else None
            if (not isinstance(rows, list) or len(rows) > 200 or "@odata.nextLink" in body
                    or "@search.nextPageParameters" in body):
                raise SearchError("incomplete cleanup inventory")
            ids = []
            for row in rows:
                if (not isinstance(row, dict) or not re.fullmatch(r"[a-f0-9]{64}", row.get("id", ""))
                        or (row.get("tenant_id"), row.get("source_id"), row.get("source_key")) !=
                        (source.tenant_id, source.source_id, source.key) or row["id"] in ids):
                    raise SearchError("cleanup inventory crossed source scope")
                ids.append(row["id"])
            if not ids:
                return
            guard()
            result = self.search._request("search.index", {
                "value": [{"@search.action": "delete", "id": key} for key in ids],
            })
            values = result.get("value") if isinstance(result, dict) else None
            if (not isinstance(values, list) or len(values) != len(ids)
                    or {r.get("key") for r in values} != set(ids)
                    or any(r.get("status") is not True or r.get("statusCode") != 200 for r in values)):
                raise SearchError("cleanup deletion not confirmed")
        raise SearchError("cleanup exceeded the bounded scan; retry reconciliation")

    def _blobs(self, prefix, guard):
        container = self.blobs.get_container_client("derived")
        for row in container.list_blobs(name_starts_with=prefix, include=["versions"]):
            if not row.name.startswith(prefix) or not row.version_id or not row.etag:
                raise CatalogError("unversioned cleanup artifact")
            guard()
            client = self.blobs.get_blob_client("derived", row.name, version_id=row.version_id)
            try:
                client.delete_blob(etag=row.etag, match_condition=MatchConditions.IfNotModified)
            except ResourceNotFoundError:
                pass  # An earlier acknowledged deletion is idempotent.

    def _state(self, job, status, reason):
        access = self.store.access
        for _ in range(4):
            row = self.store.lookup_job(job["sourceKey"], job["id"])
            if row is None:
                raise CatalogError("cleanup job unavailable")
            if row.get("status") == status and row.get("reconciliation_reason") == reason:
                return
            if not isinstance(row.get("_etag"), str) or not _ETAG.fullmatch(row["_etag"]):
                raise CatalogError("cleanup job revision unavailable")
            headers = cosmos_headers(access.get_token, job["sourceKey"], strong=False)
            headers.update({"If-Match": row["_etag"], "Content-Type": "application/json"})
            payload = {k: v for k, v in row.items() if not k.startswith("_")}
            payload.update(status=status, reconciliation_reason=reason)
            code, result = access.request("PUT", access.endpoint +
                f"/dbs/{access_database(access)}/colls/jobs/docs/" + job["id"], headers, json.dumps(payload).encode())
            if code in (409, 412):
                continue
            if code != 200 or any(result.get(k) != v for k, v in payload.items()):
                raise CatalogError("cleanup job state not confirmed")
            return
        raise CatalogError("cleanup job state changed concurrently")

    def clean(self, catalog, jobs):
        revision = catalog.revision()
        desired = catalog.desired()
        active = catalog.active_source()
        retained = {digest(catalog.tenant_id, catalog.source_id, desired["version"])} if desired else set()
        if active:
            retained.add(active.key)

        def guard():
            if catalog.revision() != revision:
                raise CatalogError("cleanup publication fence changed")

        cleaned = set()
        for job in jobs:
            if (job.get("tenant"), job.get("source"), job.get("sourceKey")) != (
                    catalog.tenant_id, catalog.source_id, digest("source", catalog.tenant_id, catalog.source_id)):
                raise CatalogError("cleanup job crossed source scope")
            source = SourceVersion(job["tenant"], job["source"], job["version"], job["policy"], Modality.PDF)
            if job["id"] != ingestion_job_id(
                    job["tenant"], job["source"], job["version"], job["pipeline"], job.get("reconcile_epoch")):
                raise CatalogError("invalid cleanup job identity")
            current = bool(desired and desired["version"] == job["version"]
                           and desired["access_policy_id"] == job["policy"]
                           and desired["pipeline"] == job["pipeline"]
                           and desired["epoch"] == job.get("reconcile_epoch"))
            if current:
                if active and (active.version, active.access_policy_id) == (job["version"], job["policy"]):
                    self._state(job, "ready", "current")
                continue
            guard()
            if source.key not in retained and source.key not in cleaned:
                self._search(source, guard)
                self._blobs(f"previews/{source.key}/", guard)
                cleaned.add(source.key)
            # Checkpoints belong to the exact job/policy, unlike preview source-version namespaces.
            scope = job_scope(source, job)
            self._blobs(f"checkpoints/pdf-layout-v1/pypdf-{__version__}/{scope}/", guard)
            guard()
            self._state(job, "failed", "superseded" if desired else "source_unavailable")
