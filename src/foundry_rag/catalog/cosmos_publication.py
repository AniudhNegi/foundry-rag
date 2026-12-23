"""ETag-guarded publication and preview records in a single Cosmos partition."""

from dataclasses import asdict, dataclass
from email.utils import formatdate
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, build_opener

from ..providers.azure_blob import BlobSlice
from ..azure_models import _NoRedirect
from .cosmos_scope import PRIMARY, database_name
from ..contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest, require_text

_ENDPOINT = re.compile(r"https://[a-z0-9][a-z0-9-]{1,42}[a-z0-9]\.documents\.azure\.com/?")
_ETAG = re.compile(r'"[0-9A-Za-z._-]{1,128}"')
_PATH = "/dbs/foundry-operations/colls/publication/docs"
_LIMIT = 1024 * 1024


class CatalogError(RuntimeError):
    """A redacted publication catalog failure."""


def _request(method, url, headers, data):
    request = Request(url, headers=headers, data=data, method=method)
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            body = response.read(_LIMIT + 1)
            if len(body) > _LIMIT:
                raise CatalogError("Cosmos publication response is too large")
            return response.status, json.loads(body)
    except HTTPError as error:
        status = error.code
        error.close()
        if status in (404, 409, 412):
            return status, None
        raise CatalogError(f"Cosmos publication returned HTTP {status}") from None
    except (URLError, OSError, ValueError, RecursionError):
        raise CatalogError("Cosmos publication request failed") from None


def cosmos_headers(get_token, partition, *, strong):
    try:
        token = get_token()
    except Exception:
        raise CatalogError("Could not acquire an Entra token for Cosmos") from None
    if (not isinstance(token, str) or not token.isascii() or not token
            or any(ord(ch) < 33 or ord(ch) == 127 for ch in token)):
        raise CatalogError("Cosmos Entra token is missing or invalid")
    headers = {
        "Authorization": quote(f"type=aad&ver=1.0&sig={token}", safe=""),
        "x-ms-date": formatdate(usegmt=True), "x-ms-version": "2018-12-31",
        "x-ms-documentdb-partitionkey": json.dumps([partition]),
    }
    if strong:
        headers["x-ms-consistency-level"] = "Strong"
    return headers


def _source(source):
    return {"tenant_id": source.tenant_id, "source_id": source.source_id,
            "version": source.version, "access_policy_id": source.access_policy_id,
            "modality": source.modality.value}


@dataclass(frozen=True)
class _Candidate:
    catalog: object
    source: SourceVersion
    ids: frozenset
    previews: tuple

    def activate(self, source, expected_revision, expected_ids, embedding_version):
        if self.source != source or self.ids != expected_ids:
            return False
        require_text(embedding_version, "embedding version")
        return self.catalog._activate(self, expected_revision, embedding_version)


class CosmosPublicationCatalog:
    """Use the trusted control plane to stage/revoke; scope the read-only identity separately."""

    def __init__(self, endpoint, tenant_id, source_id, get_token, *, request=_request, database=PRIMARY):
        if not isinstance(endpoint, str) or not _ENDPOINT.fullmatch(endpoint):
            raise ValueError("expected an Azure Cosmos HTTPS endpoint")
        require_text(tenant_id, "tenant")
        require_text(source_id, "source")
        self.endpoint = endpoint.rstrip("/")
        self.database = database_name(endpoint, database)
        self.tenant_id, self.source_id = tenant_id, source_id
        self.key = digest(tenant_id, source_id)
        self.get_token, self.request = get_token, request

    def _call(self, method, *, payload=None, etag=None):
        headers = cosmos_headers(self.get_token, self.key, strong=method == "GET")
        if etag is not None:
            headers["If-Match"] = etag
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(data) > _LIMIT - 4096:
                raise CatalogError("publication manifest exceeds the supported size")
        url = self.endpoint + f"/dbs/{self.database}/colls/publication/docs" + (f"/{self.key}" if method != "POST" else "")
        return self.request(method, url, headers, data)

    def _record(self, row):
        fields = ("id", "sourceKey", "revoked", "staged", "active")
        if (not isinstance(row, dict) or any(field not in row for field in fields)
                or row["id"] != self.key or row["sourceKey"] != self.key
                or type(row["revoked"]) is not bool
                or any(row[field] is not None and not isinstance(row[field], dict)
                       for field in ("staged", "active"))
                or not isinstance(row.get("_etag"), str) or not _ETAG.fullmatch(row["_etag"])):
            raise CatalogError("Cosmos publication record was malformed")
        result = {field: row[field] for field in fields}
        if "desired" in row:
            desired = row["desired"]
            if desired is not None:
                try:
                    value = {k: desired[k] for k in ("tenant_id", "source_id", "version", "access_policy_id")}
                    value["modality"] = Modality(desired["modality"])
                    self._check_source(SourceVersion(**value))
                    require_text(desired["input_etag"], "input ETag")
                    require_text(desired["pipeline"], "pipeline")
                    if type(desired["epoch"]) is not int or desired["epoch"] < 1 or desired["epoch"] != row.get("epoch"):
                        raise ValueError
                except (ValueError, TypeError, KeyError):
                    raise CatalogError("invalid reconciliation fence") from None
            if type(row.get("epoch")) is not int or row["epoch"] < 1:
                raise CatalogError("invalid reconciliation epoch")
            result.update(desired=desired, epoch=row["epoch"])
        return result, row["_etag"]

    def _read(self):
        status, row = self._call("GET")
        if status == 404:
            return None, None
        if status != 200:
            raise CatalogError("Cosmos publication read failed")
        return self._record(row)

    def _write(self, row, expected_revision):
        method = "POST" if expected_revision is None else "PUT"
        status, result = self._call(method, payload=row, etag=expected_revision)
        if status in (409, 412) or (method == "PUT" and status == 404):
            return None
        if status != (201 if method == "POST" else 200):
            raise CatalogError("Cosmos publication write failed")
        observed, revision = self._record(result)
        if observed != row:
            raise CatalogError("Cosmos did not acknowledge the intended publication state")
        return revision

    def _check_source(self, source):
        if (not isinstance(source, SourceVersion)
                or (source.tenant_id, source.source_id) != (self.tenant_id, self.source_id)):
            raise ValueError("source is outside the publication partition")

    def revision(self):
        """Read the current ETag before a trusted control-plane mutation."""
        return self._read()[1]

    def is_revoked(self):
        row, _ = self._read()
        return bool(row and row["revoked"])

    def observe(self, source, etag, pipeline, expected_revision):
        """Trusted reconciler: fence older jobs without reversing explicit revocation."""
        if source is not None:
            self._check_source(source)
            require_text(etag, "input ETag")
            require_text(pipeline, "pipeline")
        row, revision = self._read()
        if revision != expected_revision:
            return None
        if row and row["revoked"]:
            return row
        row = row or {"id": self.key, "sourceKey": self.key, "revoked": False,
                      "active": None, "staged": None}
        wanted = {**_source(source), "input_etag": etag, "pipeline": pipeline} if source else None
        previous = row.get("desired")
        if "desired" in row and (previous is None if wanted is None else
                previous is not None and {k: v for k, v in previous.items() if k not in {"epoch", "reset"}} == wanted):
            return row
        epoch = row.get("epoch", 0) + 1
        row.update(desired={**wanted, "epoch": epoch} if wanted else None, epoch=epoch, staged=None)
        if (wanted is None or (row["active"] and any(
                row["active"]["source"].get(k) != wanted[k]
                for k in ("access_policy_id", "modality")))):
            row["active"] = None
        return row if self._write(row, revision) is not None else None

    def rebuild(self, expected_revision):
        """Fence a damaged current index before a fresh generation can repair it."""
        row, revision = self._read()
        if (revision != expected_revision or not row or row["revoked"]
                or not row.get("desired")):
            return False
        row["epoch"] += 1
        row["desired"]["epoch"] = row["epoch"]
        row["desired"]["reset"] = True
        row.update(active=None, staged=None)
        return self._write(row, revision) is not None

    def complete_reset(self, expected_revision):
        row, revision = self._read()
        if (revision != expected_revision or not row or row["revoked"]
                or not row.get("desired") or not row["desired"].get("reset")):
            return False
        row["desired"].pop("reset")
        return self._write(row, revision) is not None

    def desired(self):
        row, _ = self._read()
        return None if not row or row["revoked"] else row.get("desired")

    def permits(self, source, epoch=None):
        row, _ = self._read()
        return self._permits(row, source, epoch)

    @staticmethod
    def _permits(row, source, epoch=None):
        if row and row["revoked"]:
            return False
        if row is None or "desired" not in row:
            return epoch is None
        desired = row["desired"]
        return bool(desired and not desired.get("reset") and all(desired.get(k) == v for k, v in _source(source).items())
                    and epoch is not None and desired["epoch"] == epoch)

    def stage(self, source, expected_revision):
        """Trusted control-plane operation, after source authorization; returns a new revision."""
        self._check_source(source)
        if source.state is not SourceState.STAGED:
            raise ValueError("only a staged source can enter publication")
        row, revision = self._read()
        if revision != expected_revision or not self._permits(row, source, getattr(self, "fence_epoch", None)):
            return None
        if row is None:
            row = {"id": self.key, "sourceKey": self.key, "revoked": False, "active": None}
        if row["active"] and row["active"].get("source", {}).get("version") == source.version:
            return None
        staged = _source(source)
        if row.get("staged") == staged:
            return revision
        row["staged"] = staged
        return self._write(row, revision)

    def candidate(self, source, chunks, previews):
        """Bind the Search manifest to complete, versioned previews before indexing."""
        self._check_source(source)
        if source.state is not SourceState.STAGED:
            raise ValueError("publication requires a staged source")
        chunks = tuple(chunks)
        if not chunks or any(not isinstance(c, Chunk) or c.citation.source != source for c in chunks):
            raise ValueError("publication manifest does not match the staged source")
        ids = frozenset(c.key for c in chunks)
        citations = {c.citation.key for c in chunks}
        previews = tuple(previews)
        if (len(ids) != len(chunks) or len(previews) != len(citations)
                or any(not isinstance(p, BlobSlice) for p in previews)
                or {p.citation_key for p in previews} != citations):
            raise ValueError("every manifest citation needs one pinned preview")
        return _Candidate(self, source, ids, previews)

    def _activate(self, candidate, expected_revision, embedding_version):
        row, revision = self._read()
        if (not row or not self._permits(row, candidate.source, getattr(self, "fence_epoch", None)) or revision != expected_revision
                or row["staged"] != _source(candidate.source)):
            return False
        row["active"] = {"source": _source(candidate.source), "embeddingVersion": embedding_version,
                         "manifestIds": sorted(candidate.ids),
                         "previews": {p.citation_key: asdict(p) for p in candidate.previews}}
        row["staged"] = None
        return self._write(row, revision) is not None

    def clear_active_for_desired(self, source, epoch, expected_revision):
        """An authorized empty source may atomically retire earlier searchable evidence."""
        self._check_source(source)
        row, revision = self._read()
        if not row or revision != expected_revision or not self._permits(row, source, epoch):
            return False
        if row["active"] is None and row.get("staged") is None:
            return True
        row.update(active=None, staged=None)
        return self._write(row, revision) is not None

    def revoke(self, expected_revision):
        """Trusted control-plane operation; atomically clear both active and staged data."""
        row, revision = self._read()
        if revision != expected_revision or (row and row["revoked"]):
            return False
        if row is None:
            row = {"id": self.key, "sourceKey": self.key}
        row.update(revoked=True, active=None, staged=None)
        return self._write(row, revision) is not None

    def _active(self):
        row, _ = self._read()
        if not row or row["revoked"] or row["active"] is None:
            return None, None
        active = row["active"]
        desired = row.get("desired")
        if not isinstance(active.get("source"), dict):
            raise CatalogError("Cosmos active source was malformed")
        if "desired" in row and (desired is None or desired.get("reset")
                or active.get("source", {}).get("access_policy_id") != desired["access_policy_id"]):
            return None, None
        try:
            fields = dict(active["source"])
            fields["modality"] = Modality(fields["modality"])
            source = SourceVersion(**fields, state=SourceState.ACTIVE)
            self._check_source(source)
            return source, active
        except (ValueError, TypeError, KeyError):
            raise CatalogError("Cosmos active source was malformed") from None

    def active_source(self):
        """Return the active version for the caller's independent authorization check."""
        return self._active()[0]

    def active_manifest(self):
        """Return the active source, embedding version and immutable evidence IDs."""
        source, active = self._active()
        if source is None:
            return None
        ids = active.get("manifestIds")
        version = active.get("embeddingVersion")
        if (not isinstance(ids, list) or not ids or any(
            not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key) for key in ids
        ) or len(ids) != len(set(ids)) or not isinstance(version, str) or not version.strip()):
            raise CatalogError("Cosmos active manifest was malformed")
        return source, version, frozenset(ids)

    def lookup_preview(self, citation):
        """Call only after authenticating and authorizing the citation."""
        if not isinstance(citation, Citation):
            return None
        source, active = self._active()
        if source is None or _source(source) != _source(citation.source):
            return None
        try:
            value = active["previews"].get(citation.key)
            if value is None:
                return None
            target = BlobSlice(**value)
            if target.citation_key != citation.key:
                raise ValueError("citation key mismatch")
            return target
        except (ValueError, TypeError, KeyError, AttributeError):
            raise CatalogError("Cosmos preview locator was malformed") from None
