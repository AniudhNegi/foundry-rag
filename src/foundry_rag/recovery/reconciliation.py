"""Default-off Blob truth reconciliation with publication fencing and repeatable cleanup."""

import json

from azure.core.exceptions import ResourceNotFoundError

from ..catalog.cosmos_scope import PRIMARY, access_database
from ..blob_ingress import BlobDiscovery, event_location, ingestion_job_id, source_id
from ..contracts import SourceVersion, digest
from ..catalog.cosmos_publication import CatalogError, CosmosPublicationCatalog, cosmos_headers, _ETAG
from ..durable_pdf_worker import PdfJobRef
from ..extractors.private_formats import DEFAULT, check_formats, from_name


class ReconcileQueries:
    """SDK continuation handling; inventory metadata is never caller supplied."""

    def __init__(self, client, *, database=PRIMARY):
        self.db = client.get_database_client(database)

    def sources(self, account):
        return self.db.get_container_client("sources").query_items(
            query="SELECT * FROM c WHERE c.account = @account AND c.container = 'inputs'",
            parameters=[{"name": "@account", "value": account}],
            enable_cross_partition_query=True, max_item_count=100)

    def jobs(self, partition):
        return self.db.get_container_client("jobs").query_items(
            query="SELECT * FROM c WHERE IS_DEFINED(c.version) AND NOT IS_DEFINED(c.kind)",
            partition_key=partition, max_item_count=100)


class BlobReconciler:
    """One serialized controller; re-read Blob truth rather than ordering event timestamps."""

    def __init__(self, blobs, entries, store, pipeline, queries, *, process=None, cleaner=None, private_formats=DEFAULT):
        self.blobs, self.entries, self.store = blobs, entries, store
        self.pipeline, self.queries = pipeline, queries
        self.access = store.access
        self.discovery = BlobDiscovery(blobs, entries, store, pipeline)
        self.process, self.cleaner = process, cleaner
        self.private_formats = check_formats(private_formats)

    def _catalog(self, tenant, source):
        return CosmosPublicationCatalog(self.access.endpoint, tenant, source, self.access.get_token,
                                        request=self.access.request, database=access_database(self.access))

    def _binding(self, row):
        """Preserve unrelated control fields; replay after interrupted cross-container writes."""
        key = row["sourceKey"]
        for _ in range(4):
            old = self.access._read(key)
            if old is None:
                saved = self.store.create("sources", row)
                if all(saved.get(k) == v for k, v in row.items()):
                    return
                continue
            identity = ("tenant", "collection", "source", "account", "container", "name")
            if any(old.get(k) != row[k] for k in identity):
                raise CatalogError("reconciliation source identity conflict")
            payload = {k: v for k, v in old.items() if not k.startswith("_")}
            payload.update(row)
            if all(old.get(k) == v for k, v in payload.items()):
                return
            if not isinstance(old.get("_etag"), str) or not _ETAG.fullmatch(old["_etag"]):
                raise CatalogError("source revision unavailable")
            headers = cosmos_headers(self.access.get_token, key, strong=False)
            headers.update({"If-Match": old["_etag"], "Content-Type": "application/json"})
            status, result = self.access.request("PUT", self.access.endpoint +
                f"/dbs/{access_database(self.access)}/colls/sources/docs/" + key, headers, json.dumps(payload).encode())
            if status in (409, 412):
                continue
            if status != 200 or any(result.get(k) != v for k, v in payload.items()):
                raise CatalogError("source reconciliation not confirmed")
            return
        raise CatalogError("source reconciliation changed concurrently")

    def reconcile(self, tenant, collection, name):
        # Only server-owned input bindings or registered prefixes reach this method.
        modality = from_name(name, self.private_formats)
        if modality is None:
            return None
        source = source_id(self.blobs.account_name, name)
        partition = digest("source", tenant, source)
        catalog = self._catalog(tenant, source)
        entry = next((e for e in self.entries if (e.tenant, e.collection) == (tenant, collection)
                      and name.startswith(e.prefix)), None)
        for _ in range(4):
            revision = catalog.revision()  # Capture BEFORE reading Blob, so stale controllers lose CAS.
            properties = None
            if entry is not None:
                try:
                    properties = self.blobs.get_blob_client("inputs", name).get_blob_properties()
                except ResourceNotFoundError:
                    pass  # Only a confirmed absence, never a timeout or 403, fences a deletion.
            wanted = None
            if properties is not None:
                if not properties.version_id or not properties.etag:
                    raise CatalogError("reconciliation requires versioned inputs")
                wanted = SourceVersion(tenant, source, properties.version_id, entry.policy, modality)
            observed = catalog.observe(wanted, properties.etag.strip('"') if properties else None,
                                       self.pipeline, revision)
            if observed is not None:
                break
        else:
            raise CatalogError("publication reconciliation changed concurrently")
        desired = observed.get("desired") if not observed["revoked"] else None
        old = self.access._read(partition)
        if entry is None and old is None:
            return None
        binding = dict(id=partition, sourceKey=partition, tenant=tenant, collection=collection,
                       source=source, policy=entry.policy if entry else old["policy"],
                       account=self.blobs.account_name, container="inputs", name=name,
                       reconciled=True, reconcile_epoch=observed.get("epoch", 0),
                       current_version=desired["version"] if desired else None,
                       current_etag=desired["input_etag"] if desired else None,
                       status="queued" if desired else "failed")
        active = catalog.active_manifest()
        if desired and active and active[0].version == desired["version"] and active[0].access_policy_id == desired["access_policy_id"]:
            binding["status"] = "ready"
        if (desired and active and self.cleaner is not None
                and active[0].version == desired["version"]
                and active[0].access_policy_id == desired["access_policy_id"]
                and not self.cleaner.verify(active)):
            revision = catalog.revision()
            if not catalog.rebuild(revision):
                raise CatalogError("index repair fence changed")
            desired = catalog.desired()
        if desired and desired.get("reset"):
            if self.cleaner is None:
                raise CatalogError("index reset requires artifact cleaner")
            reset_source = SourceVersion(tenant, source, desired["version"], desired["access_policy_id"], modality)
            self.cleaner.reset(catalog, reset_source)
            if not catalog.complete_reset(catalog.revision()):
                raise CatalogError("index repair completion changed")
            desired = catalog.desired()
            binding.update(reconcile_epoch=desired["epoch"], status="queued")
        self._binding(binding)
        if self.cleaner is not None:
            self.cleaner.clean(catalog, self.queries.jobs(partition))
        if not desired:
            return None
        job = {**binding, "id": ingestion_job_id(tenant, source, desired["version"], self.pipeline, desired["epoch"]),
               "version": desired["version"], "etag": desired["input_etag"], "pipeline": self.pipeline,
               "status": "queued", "ttl": -1}
        saved = self.store.create("jobs", job)
        if any(saved.get(k) != v for k, v in job.items() if k != "status"):
            raise CatalogError("reconciled job differs from its immutable identity")
        ref = PdfJobRef(partition, job["id"])
        if self.process is not None:
            self.process(entry, job)
        return ref

    def inventory(self):
        # Never infer absence from a listing. Check each registered input directly,
        # then discover new current inputs. Repetition repairs interrupted work.
        refs = {}
        for row in self.queries.sources(self.blobs.account_name):
            source = source_id(self.blobs.account_name, row["name"])
            if (row.get("account") != self.blobs.account_name or row.get("container") != "inputs"
                    or row.get("source") != source or row.get("id") != digest("source", row["tenant"], source)
                    or row.get("sourceKey") != row["id"]):
                raise CatalogError("invalid reconciliation inventory binding")
            ref = self.reconcile(row["tenant"], row["collection"], row["name"])
            if ref:
                refs[ref.instance] = ref
        for entry in self.entries:
            for blob in self.discovery.container.list_blobs(name_starts_with=entry.prefix, include=["versions"]):
                if blob.is_current_version and not blob.deleted:
                    ref = self.reconcile(entry.tenant, entry.collection, blob.name)
                    if ref:
                        refs[ref.instance] = ref
        return tuple(refs.values())

    def event(self, event):
        if event.get("eventType") not in {"Microsoft.Storage.BlobCreated", "Microsoft.Storage.BlobDeleted"}:
            raise ValueError("unsupported reconciliation delivery")
        name = event_location(event, self.discovery.container)
        entry = next((e for e in self.entries if name.startswith(e.prefix)), None)
        if entry is None:
            return None  # Removed enrollments are reconciled from trusted catalog inventory.
        return self.reconcile(entry.tenant, entry.collection, name)
