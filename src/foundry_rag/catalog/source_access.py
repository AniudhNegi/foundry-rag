"""Strong point reads of server-owned collection grants and source inventory."""

from .cosmos_scope import PRIMARY, database_name
from ..contracts import JobState, Modality, digest
from .cosmos_publication import CatalogError, CosmosPublicationCatalog, _ENDPOINT, _request, cosmos_headers


_JOB_STATES = {state.value for state in JobState}


class CosmosSourceAccess:
    def __init__(self, endpoint, get_token, *, request=_request, database=PRIMARY):
        if not _ENDPOINT.fullmatch(endpoint):
            raise ValueError("expected an Azure Cosmos HTTPS endpoint")
        self.endpoint = endpoint.rstrip("/")
        self.database = database_name(endpoint, database)
        self.get_token = get_token
        self.request = request

    def _read(self, key, *, original=False):
        database = PRIMARY if original else self.database
        url = f"{self.endpoint}/dbs/{database}/colls/sources/docs/{key}"
        status, row = self.request("GET", url, cosmos_headers(self.get_token, key, strong=True), None)
        if status == 404:
            return None
        if (status != 200 or not isinstance(row, dict) or row.get("id") != key
                or row.get("sourceKey") != key):
            raise CatalogError("source access record unavailable")
        return row

    def _grant(self, key):
        # Never restore historical ACLs. Recovery probes consult current grants.
        return self._read(key, original=True) if self.database != PRIMARY else self._read(key)

    def _binding(self, tenant, collection, source):
        row = self._read(digest("source", tenant, source))
        if (row and row.get("tenant") == tenant and row.get("collection") == collection
                and row.get("source") == source and isinstance(row.get("policy"), str)
                and row["policy"].strip() and isinstance(row.get("status"), str)
                and row["status"] in _JOB_STATES):
            return row
        return None

    def _authorized(self, principal, collection, source):
        tenant, subject = principal.tenant_id, principal.object_id
        grant = self._grant(digest("reader", tenant, collection, subject))
        if (not grant or grant.get("tenant") != tenant or grant.get("collection") != collection
                or grant.get("subject") != subject or not isinstance(grant.get("policies"), list)
                or not all(isinstance(policy, str) and policy.strip() for policy in grant["policies"])):
            return None
        binding = self._binding(tenant, collection, source)
        if binding and self.database != PRIMARY:
            current = self._read(digest("source", tenant, source), original=True)
            # The recovery proof is restricted to the current synthetic Blob
            # version. Original revocation or changed state must fail closed.
            if (not current or collection != "synthetic-t22"
                    or binding.get("kind") is not None
                    or binding.get("container") != "inputs"
                    or not isinstance(binding.get("name"), str)
                    or not binding["name"].startswith("synthetic-t22/")
                    or not binding["name"].endswith(".pdf")
                    or any(current.get(k) != binding.get(k) for k in (
                        "tenant", "collection", "source", "policy", "current_version",
                        "account", "container", "name"))
                    or not current.get("current_version")):
                return None
            original_active = CosmosPublicationCatalog(self.endpoint, tenant, source,
                self.get_token, request=self.request).active_source()
            if (original_active is None or original_active.modality is not Modality.PDF
                    or original_active.version != current["current_version"]
                    or original_active.access_policy_id != current["policy"]):
                return None
        if binding and binding["policy"] in grant["policies"] and not (
                binding.get("reconciled") and binding.get("current_version") is None):
            if binding.get("kind") == "github_source":
                from ..github.repository_entitlements import RepositoryEntitlements, source_for
                try:
                    if source_for(binding) != source or not RepositoryEntitlements(self).reader(principal, binding):
                        return None
                except (TypeError, KeyError, ValueError):
                    return None
            return binding
        return None

    def can_upload(self, principal, collection, policy):
        if self.database != PRIMARY:
            return False
        grant = self._grant(digest("uploader", principal.tenant_id, collection, principal.object_id))
        return bool(grant and grant.get("tenant") == principal.tenant_id and grant.get("collection") == collection
                    and grant.get("subject") == principal.object_id and isinstance(grant.get("policies"), list)
                    and all(isinstance(value, str) and value.strip() for value in grant["policies"])
                    and policy in grant["policies"])

    def can_read_policy(self, principal, collection, policy):
        grant = self._grant(digest("reader", principal.tenant_id, collection, principal.object_id))
        return bool(grant and grant.get("tenant") == principal.tenant_id and grant.get("collection") == collection
                    and grant.get("subject") == principal.object_id and isinstance(grant.get("policies"), list)
                    and all(isinstance(value, str) and value.strip() for value in grant["policies"])
                    and policy in grant["policies"])

    def can_read_github(self, principal, selected):
        if self.database != PRIMARY:
            return False
        from ..github.repository_entitlements import RepositoryEntitlements
        return RepositoryEntitlements(self).reader(principal, selected)

    def can_replay(self, principal, collection, policy):
        if self.database != PRIMARY:
            return False
        grant = self._grant(digest("operator", principal.tenant_id, collection, principal.object_id))
        return bool(grant and grant.get("tenant") == principal.tenant_id
                    and grant.get("collection") == collection and grant.get("subject") == principal.object_id
                    and isinstance(grant.get("policies"), list)
                    and all(isinstance(p, str) and p.strip() for p in grant["policies"])
                    and policy in grant["policies"])

    def status(self, principal, collection, source):
        row = self._authorized(principal, collection, source)
        if row is None:
            return None
        if row["status"] != JobState.QUEUED.value:
            return row["status"]
        catalog = self.open_catalog(principal.tenant_id, collection, source)
        manifest = catalog.active_manifest() if catalog is not None else None
        if manifest is not None and manifest[0].access_policy_id == row["policy"]:
            return JobState.READY.value
        return row["status"]

    def allowed(self, principal, collection, source):
        return self._authorized(principal, collection, source) is not None

    def can_read(self, principal, collection, version):
        if version.tenant_id != principal.tenant_id:
            return False
        row = self._authorized(principal, collection, version.source_id)
        return bool(row and row['policy'] == version.access_policy_id and
                    (self.database == PRIMARY or (version.modality is Modality.PDF and row.get('current_version') == version.version)) and
                    (version.modality is not Modality.CODE or row.get('kind') == 'github_source'))

    def source_binding(self, tenant, collection, source):
        """Trusted background worker entry; not a caller authorization check."""
        return self._binding(tenant, collection, source)

    def open_catalog(self, tenant, collection, source):
        if self._binding(tenant, collection, source) is None:
            return None
        return CosmosPublicationCatalog(self.endpoint, tenant, source, self.get_token, request=self.request, database=self.database)
