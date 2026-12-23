"""Scope direct uploads and translate trusted Blob versions into durable job references."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import re
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from azure.core.exceptions import AzureError
from azure.storage.blob import BlobSasPermissions, generate_blob_sas

from .catalog.cosmos_scope import access_database
from .contracts import JobState, digest, require_text
from .catalog.cosmos_publication import CatalogError, cosmos_headers
from .entra_api import Unauthorized, guid
from .extractors.private_formats import DEFAULT, check_formats, from_media_type, validate_body

_ROUTE = re.compile(r"/v1/collections/([A-Za-z0-9_-]{1,64})/uploads")
_EXT = re.compile(r"[a-z0-9]{1,12}")
_JOB_STATES = frozenset(state.value for state in JobState)
MAX_PDF_BYTES = 12 * 1024 * 1024
_SUBJECT = "/blobServices/default/containers/inputs/blobs/"


@dataclass(frozen=True)
class Enrollment:
    tenant: str
    collection: str
    prefix: str
    policy: str


def enrollments(raw):
    entries = tuple(Enrollment(**row) for row in json.loads(raw))
    if not entries:
        raise ValueError("input enrollments required")
    for entry in entries:
        guid(entry.tenant)
        require_text(entry.policy, "registered access policy")
        if (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", entry.collection)
                or not re.fullmatch(r"(?:[A-Za-z0-9_-]+/)+", entry.prefix)):
            raise ValueError("invalid collection or input prefix")
    for i, entry in enumerate(entries):
        for other in entries[:i]:
            if ((other.tenant, other.collection) == (entry.tenant, entry.collection)
                    or other.prefix.startswith(entry.prefix) or entry.prefix.startswith(other.prefix)):
                raise ValueError("ambiguous collection or input prefix")
    return entries


def source_id(account, name):
    return digest(account, "inputs", name)


def ingestion_job_id(tenant, source, version, pipeline, epoch=None):
    if epoch is not None and (type(epoch) is not int or epoch < 1):
        raise ValueError("invalid reconciliation epoch")
    key = digest(tenant, source, version)
    return digest(key, pipeline) if epoch is None else digest(key, pipeline, "reconcile", epoch)


def event_location(event, container):
    """Validate an enrolled storage location without dereferencing event-supplied URLs."""
    subject = event["subject"]
    parsed, expected = urlsplit(event["data"]["url"]), urlsplit(container.url)
    base = expected.path.rstrip("/") + "/"
    if (not subject.startswith(_SUBJECT) or
            (parsed.scheme, parsed.netloc) != (expected.scheme, expected.netloc)
            or parsed.query or parsed.fragment or not parsed.path.startswith(base)):
        raise ValueError("unexpected event location")
    encoded = parsed.path[len(base):]
    name = unquote(encoded)
    if subject[len(_SUBJECT):] not in (name, encoded):
        raise ValueError("event subject mismatch")
    return name


def issue_upload(service, name):
    now = datetime.now(timezone.utc)
    start, end = now - timedelta(minutes=2), now + timedelta(minutes=15)
    key = service.get_user_delegation_key(start, end)
    signature = generate_blob_sas(service.account_name, "inputs", name, user_delegation_key=key,
                                  permission=BlobSasPermissions(create=True), expiry=end, protocol="https")
    return service.get_blob_client("inputs", name).url + "?" + signature


def upload_routes(fallback, tokens, access, service, entries, *, private_pdf=False, private_formats=DEFAULT):
    from .operations import operation
    check_formats(private_formats)
    if private_formats != DEFAULT and not private_pdf:
        raise ValueError("private formats require the private upload route")
    def app(env, start_response):
        match = _ROUTE.fullmatch(env.get("PATH_INFO", ""))
        if not match:
            return fallback(env, start_response)

        def send(status, body, extra=()):
            start_response(status, [("Content-Type", "application/json"), ("Cache-Control", "no-store"), *extra])
            return [json.dumps(body).encode()]

        if env.get("REQUEST_METHOD") != "POST":
            return send("405 Method Not Allowed", {"error": "method_not_allowed"}, [("Allow", "POST")])
        try:
            user = tokens.authenticate(env.get("HTTP_AUTHORIZATION"))
        except Unauthorized:
            return send("401 Unauthorized", {"error": "unauthorized"}, [("WWW-Authenticate", "Bearer")])
        entry = next((e for e in entries if (e.tenant, e.collection) == (user.tenant_id, match[1])), None)
        try:
            if not entry or not access.can_upload(user, entry.collection, entry.policy):
                return send("403 Forbidden", {"error": "upload_denied"})
            size = env.get("CONTENT_LENGTH", "")
            if private_pdf:
                media_type = env.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower()
                if "mp4" not in private_formats and media_type.startswith("video/"):
                    return send("415 Unsupported Media Type", {"error_code": "unsupported_video"})
                media = from_media_type(media_type, private_formats)
                if media is None:
                    return send("415 Unsupported Media Type", {"error": "pdf_required" if private_formats == DEFAULT else "unsupported_private_type"})
                extension, limit = media
                if not re.fullmatch(r"[1-9][0-9]{0,7}", size):
                    raise ValueError
                length = int(size)
                if length > limit:
                    return send("413 Content Too Large", {"error": "upload_too_large"})
                raw = env["wsgi.input"].read(length)
                if len(raw) != length:
                    raise ValueError
                validate_body(extension, raw)
                if not access.can_upload(user, entry.collection, entry.policy):
                    return send("403 Forbidden", {"error": "upload_denied"})
                name = f"{entry.prefix}{uuid4().hex}.{extension}"
                # A server-generated name, a create-only write, and no signed URL returned.
                with operation("upload"):
                    service.get_blob_client("inputs", name).upload_blob(raw, overwrite=False)
                return send("201 Created", {"source": source_id(service.account_name, name)})
            if (not re.fullmatch(r"[1-9][0-9]{0,3}", size) or int(size) > 1024
                    or env.get("CONTENT_TYPE", "").split(";")[0].strip() != "application/json"):
                raise ValueError
            raw = env["wsgi.input"].read(int(size))
            if len(raw) != int(size):
                raise ValueError
            body = json.loads(raw)
            if not isinstance(body, dict) or set(body) != {"extension"} or not isinstance(body["extension"], str):
                raise ValueError
            ext = body["extension"].lower()
            if not _EXT.fullmatch(ext):
                raise ValueError
            name = f"{entry.prefix}{uuid4().hex}.{ext}"
            signed = issue_upload(service, name)
            if not access.can_upload(user, entry.collection, entry.policy):
                return send("403 Forbidden", {"error": "upload_denied"})
            return send("201 Created", {"source": source_id(service.account_name, name), "url": signed,
                                        "method": "PUT", "headers": {"x-ms-blob-type": "BlockBlob",
                                                                       "If-None-Match": "*",
                                                                       "x-ms-version": "2023-11-03"}})
        except (ValueError, RecursionError):
            return send("400 Bad Request", {"error": "invalid_upload_request"})
        except (CatalogError, AzureError):
            return send("503 Service Unavailable", {"error": "upload_unavailable"})

    return app


class BlobDiscovery:
    def __init__(self, service, entries, store, pipeline, *, process=None):
        require_text(pipeline, "pipeline version")
        self.container = service.get_container_client("inputs")
        self.account = service.account_name
        self.entries, self.store, self.pipeline = entries, store, pipeline
        self.process = process

    def record(self, entry, blob):
        if not blob.version_id or not blob.etag:
            raise ValueError("versioned input storage is required")
        name = blob.name
        source = source_id(self.account, name)
        partition = digest("source", entry.tenant, source)
        binding = dict(id=partition, sourceKey=partition, tenant=entry.tenant, collection=entry.collection,
                       source=source, policy=entry.policy, account=self.account, container="inputs", name=name)
        registered = self.store.create("sources", {**binding, "status": "queued"})
        if (any(registered.get(k) != v for k, v in binding.items())
                or registered.get("status") not in _JOB_STATES):
            return
        version = blob.version_id
        job_id = digest(digest(entry.tenant, source, version), self.pipeline)
        job = {**binding, "id": job_id, "version": version, "etag": blob.etag.strip('"'),
               "pipeline": self.pipeline}
        # Preserve the idempotency record across inventory runs and late redeliveries.
        saved = self.store.create("jobs", {**job, "status": "queued", "ttl": -1})
        if any(saved.get(k) != v for k, v in job.items()):
            raise CatalogError("conflicting ingestion job")
        if self.process is not None:
            self.process(entry, job)

    def inventory(self):
        for entry in self.entries:
            for blob in self.container.list_blobs(name_starts_with=entry.prefix, include=["versions"]):
                if blob.is_current_version and not blob.deleted:
                    self.record(entry, blob)

    def event(self, event):
        if event.get("eventType") != "Microsoft.Storage.BlobCreated":
            return
        subject = event["subject"]
        if not subject.startswith(_SUBJECT):
            return
        data = event["data"]
        # Reconstruct the trusted location. Never dereference a delivery-supplied URL.
        parsed = urlsplit(data["url"])
        expected = urlsplit(self.container.url)
        base = expected.path.rstrip("/") + "/"
        if ((parsed.scheme, parsed.netloc) != (expected.scheme, expected.netloc)
                or parsed.query or parsed.fragment or not parsed.path.startswith(base)):
            raise ValueError("unexpected event location")
        name = unquote(parsed.path[len(base):])
        if subject[len(_SUBJECT):] not in (name, parsed.path[len(base):]):
            raise ValueError("event subject mismatch")
        entry = next((e for e in self.entries if name.startswith(e.prefix)), None)
        if entry is None:
            return
        etag = data["eTag"].strip('"')
        for blob in self.container.list_blobs(name_starts_with=name, include=["versions"]):
            if blob.name == name and blob.etag.strip('"') == etag:
                self.record(entry, blob)
                return
        # Never substitute the latest body when the delivery refers to another version.
        raise ValueError("event version unavailable")


class CosmosIngressStore:
    def __init__(self, access):
        self.access = access

    def create(self, container, row):
        url = f"{self.access.endpoint}/dbs/{access_database(self.access)}/colls/{container}/docs"
        partition = row["sourceKey"]
        headers = cosmos_headers(self.access.get_token, partition, strong=False)
        headers["Content-Type"] = "application/json"
        status, result = self.access.request("POST", url, headers, json.dumps(row).encode())
        if status == 409:
            headers = cosmos_headers(self.access.get_token, partition, strong=True)
            status, result = self.access.request("GET", url + "/" + row["id"], headers, None)
            if status != 200:
                raise CatalogError("conflicting ingestion record unavailable")
        elif status != 201:
            raise CatalogError("ingestion record creation failed")
        if not isinstance(result, dict):
            raise CatalogError("invalid ingestion record")
        return result

    def lookup_job(self, partition, job_id):
        if any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value)
               for value in (partition, job_id)):
            raise ValueError("invalid ingestion job reference")
        url = f"{self.access.endpoint}/dbs/{access_database(self.access)}/colls/jobs/docs/{job_id}"
        headers = cosmos_headers(self.access.get_token, partition, strong=True)
        status, row = self.access.request("GET", url, headers, None)
        if status == 404:
            return None
        if (status != 200 or not isinstance(row, dict) or row.get("sourceKey") != partition
                or row.get("id") != job_id):
            raise CatalogError("ingestion job unavailable")
        return row
