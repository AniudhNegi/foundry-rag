"""Private T43 manual synthetic PDF recovery, never an ordinary queue consumer.

This composes the actual PDF extraction, embedding, Search publication and
version-pinned preview adapters. All provider access is injectable for tests.
The caller owns maintenance, cutoff, cost and exact resource cleanup gates.
No command-line entrypoint or automatic live execution.
"""
from hashlib import sha256
import json
import re

from azure.core import MatchConditions

from .blob_ingress import Enrollment, CosmosIngressStore, MAX_PDF_BYTES
from .contracts import Modality, SourceVersion, digest
from .cosmos_publication import CosmosPublicationCatalog, cosmos_headers
from .cosmos_scope import database_from_settings
from .source_access import CosmosSourceAccess
from .staging_recovery import RecoveryError
from .staging_names import names_for
from .staging_job_restore import restore_job
from .search_schema import index_schema
from .azure_search import _API
from .pdf_ingestion import private_pdf_processor


def _contains(observed, expected):
    if isinstance(expected, dict):
        return isinstance(observed, dict) and all(k in observed and _contains(observed[k], v)
                                                   for k, v in expected.items())
    if isinstance(expected, list):
        return isinstance(observed, list) and len(observed) == len(expected) and all(
            _contains(a, b) for a, b in zip(observed, expected))
    return type(observed) is type(expected) and observed == expected


def _json(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":")).encode()


def recover_pdf(scope, pin, *, expected_group, fixture_sha256, approved_model_endpoint, settings, blobs,
                token_for, cosmos_request, search_request, write_gate,
                target_grant_verified, current_acl_hash,
                processor_factory=private_pdf_processor):
    """Rebuild one exact immutable synthetic PDF into fresh isolated targets.

    The source/job metadata is logically reconstructed, not Cosmos PITR. ACLs
    are never copied. Provider writes are conditional or confined to an empty
    approved recovery index. A later authenticated API rollback probe is still
    required to attest real staging recovery.
    """
    scope.check(expected_group)
    if (not scope.run_id.startswith("c41") or database_from_settings(settings) != scope.recovery_database
            or settings.get("FOUNDRY_T41_PRIVATE_BLOB_FORMATS", "pdf") != "pdf"
            or any(settings.get(k) == "1" for k in (
                "FOUNDRY_T23_DURABLE_WORKER", "FOUNDRY_T24_FAILURES", "FOUNDRY_T25_RECONCILE",
                "FOUNDRY_CHECKPOINT_PRIVATE_PDF", "FOUNDRY_T26_GITHUB", "FOUNDRY_T27_SNAPSHOTS"))
            or settings.get("FOUNDRY_PIPELINE_VERSION") != pin.pipeline
            or settings.get("FOUNDRY_EMBEDDING_DIMENSIONS") != "1536"
            or settings.get("FOUNDRY_EMBEDDING_VERSION") != "text-embedding-3-small"
            or not isinstance(approved_model_endpoint,str)
            or not re.fullmatch(r"https://[a-z0-9][a-z0-9-]+\.openai\.azure\.com",approved_model_endpoint)
            or settings.get("FOUNDRY_OPENAI_ENDPOINT","").rstrip("/") != approved_model_endpoint
            or settings.get("FOUNDRY_EMBEDDING_DEPLOYMENT") != "foundry-rag-embedding-dev"
            or settings.get("FOUNDRY_ANSWER_DEPLOYMENT") != "foundry-rag-answer-dev"
            or not re.fullmatch(r"[a-f0-9]{64}", fixture_sha256)
            or not re.fullmatch(r"synthetic-t22/[a-f0-9]{32}\.pdf", pin.name)
            or blobs.account_name != names_for(scope.run_id).storage
            or blobs.url.rstrip("/") != settings["FOUNDRY_BLOB_ENDPOINT"].rstrip("/")):
        raise RecoveryError("unapproved synthetic PDF recovery profile")
    source_id, partition, job_id = pin.identity(scope)
    source = SourceVersion(pin.tenant, source_id, pin.version, "synthetic-t22", Modality.PDF)
    original = CosmosSourceAccess(settings["FOUNDRY_COSMOS_ENDPOINT"],
                                 token_for("https://cosmos.azure.com"), request=cosmos_request)
    original_catalog = CosmosPublicationCatalog(original.endpoint, pin.tenant, source_id,
                                                original.get_token, request=cosmos_request)
    original_manifest = original_catalog.active_manifest()
    if (original_manifest is None or original_manifest[0].key != source.key
            or original_manifest[0].access_policy_id != source.access_policy_id
            or original_manifest[0].modality is not Modality.PDF
            or original_manifest[1] != settings["FOUNDRY_EMBEDDING_VERSION"]):
        raise RecoveryError("original current PDF manifest is unavailable")
    desired = {"tenant_id":pin.tenant, "source_id":source_id, "version":pin.version,
               "access_policy_id":"synthetic-t22", "modality":"pdf",
               "input_etag":pin.etag, "pipeline":pin.pipeline, "epoch":pin.epoch}
    binding = {"id":partition, "sourceKey":partition, "tenant":pin.tenant,
               "collection":"synthetic-t22", "source":source_id, "policy":"synthetic-t22",
               "account":blobs.account_name, "container":"inputs", "name":pin.name,
               "reconciled":True, "reconcile_epoch":pin.epoch,
               "current_version":pin.version, "current_etag":pin.etag}
    acl = current_acl_hash()
    if not isinstance(acl, str) or not re.fullmatch(r"[a-f0-9]{64}", acl):
        raise RecoveryError("current ACL evidence missing")

    def check_current():
        current = original.source_binding(pin.tenant, "synthetic-t22", source_id)
        if (not current or any(current.get(k) != v for k,v in binding.items())
                or current.get("status") not in ("ready", "queued")
                or original_catalog.desired() != desired
                or original_catalog.active_manifest() != original_manifest
                or current_acl_hash() != acl):
            raise RecoveryError("current source version, ACL or original publication changed")

    def gate():
        if write_gate(scope) is not True:
            raise RecoveryError("recovery maintenance or cutoff gate failed")
        check_current()

    gate()
    # Exact Blob version and fixture digest before any recovery write. The
    # existing publisher subsequently reads the same immutable version and ETag.
    blob = blobs.get_blob_client("inputs", pin.name, version_id=pin.version)
    props = blob.get_blob_properties()
    if (props.version_id != pin.version or props.etag != '"' + pin.etag + '"'
            or not 1 <= props.size <= MAX_PDF_BYTES):
        raise RecoveryError("immutable source version/size mismatch")
    raw = blob.download_blob(etag=props.etag, match_condition=MatchConditions.IfNotModified,
                             length=props.size, offset=0, max_concurrency=1).readall()
    if len(raw) != props.size or sha256(raw).hexdigest() != fixture_sha256:
        raise RecoveryError("synthetic fixture bytes differ from exact pin")

    host = original.endpoint
    destination = host + "/dbs/" + scope.recovery_database + "/colls/"
    for name in ("sources", "jobs", "publication"):
        if target_grant_verified(scope, destination + name + "/docs") is not True:
            raise RecoveryError("missing exact isolated Cosmos grant")

    def guarded_cosmos(method, url, headers, data):
        if not url.startswith(destination):
            raise RecoveryError("recovery processor attempted nonisolated Cosmos access")
        if method != "GET":
            gate()
        return cosmos_request(method, url, headers, data)

    def guarded_token(resource):
        supplier = token_for(resource)
        def get():
            gate()
            return supplier()
        return get

    access = CosmosSourceAccess(host, guarded_token("https://cosmos.azure.com"),
                                request=guarded_cosmos, database=scope.recovery_database)
    catalog = CosmosPublicationCatalog(host,pin.tenant,source_id,access.get_token,
                                      request=guarded_cosmos,database=scope.recovery_database)

    # Both schemas must match the checked-in vector contract; never rewrite the
    # original index to make a recovery test pass.
    index_base = settings["FOUNDRY_SEARCH_ENDPOINT"].rstrip("/")
    search_token = token_for("https://search.azure.com")
    def search_headers():
        return {"Authorization": "Bearer " + search_token(), "Content-Type":"application/json"}
    old_url = f"{index_base}/indexes/{scope.original_index}?api-version={_API}"
    new_url = f"{index_base}/indexes/{scope.rebuilt_index}?api-version={_API}"
    status, old_schema = search_request("GET",old_url,search_headers(),None)
    expected_old = index_schema(scope.original_index,1536)
    expected_new = index_schema(scope.rebuilt_index,1536)
    if status != 200 or not _contains(old_schema,expected_old):
        raise RecoveryError("original index schema incompatible")
    status, _ = search_request("GET",new_url,search_headers(),None)
    if status != 404:
        raise RecoveryError("recovery Search index already exists or unavailable")

    # Create-only source/publication target. The publication control record
    # preserves the logical fence epoch but starts with no active/staged state.
    def create(container,row,partition_key):
        item = destination + container + "/docs/" + row["id"]
        hdr = lambda: cosmos_headers(access.get_token,partition_key,strong=True)
        status, _ = guarded_cosmos("GET",item,hdr(),None)
        if status != 404:
            raise RecoveryError("recovery control target is not empty")
        headers = cosmos_headers(access.get_token,partition_key,strong=False)
        headers.update({"Content-Type":"application/json","If-None-Match":"*",
                        "x-ms-documentdb-is-upsert":"false"})
        status, _ = guarded_cosmos("POST",destination+container+"/docs",headers,_json(row))
        if status != 201:
            raise RecoveryError("conditional control restore not confirmed")
        status, observed = guarded_cosmos("GET",item,hdr(),None)
        if status != 200 or not _contains(observed,row):
            raise RecoveryError("restored control readback differs")

    gate()
    status, _ = search_request("PUT",new_url,{**search_headers(),"If-None-Match":"*"},_json(expected_new))
    if status != 201:
        raise RecoveryError("conditional recovery index creation not confirmed")
    status, rebuilt_schema = search_request("GET",new_url,search_headers(),None)
    if status != 200 or not _contains(rebuilt_schema,expected_new):
        raise RecoveryError("recovery Search schema readback differs")
    snapshot = restore_job(scope,pin,expected_group=expected_group,
                           get_token=token_for("https://cosmos.azure.com"),
                           request=cosmos_request,write_gate=lambda _: (gate() is None),
                           target_grant_verified=target_grant_verified,current_acl_hash=current_acl_hash)
    create("sources",{**binding,"status":"queued"},partition)
    key = digest(pin.tenant,source_id)
    create("publication",{"id":key,"sourceKey":key,"revoked":False,
           "active":None,"staged":None,"epoch":pin.epoch,"desired":desired},key)
    job = CosmosIngressStore(access).lookup_job(partition,job_id)
    if job is None or not catalog.permits(source,pin.epoch):
        raise RecoveryError("recovered runtime job or fence is unavailable")
    processor = processor_factory(settings,blobs,access,token_for=guarded_token)
    if processor(Enrollment(pin.tenant,"synthetic-t22","synthetic-t22/","synthetic-t22"),job) != "published":
        raise RecoveryError("isolated PDF publication not newly completed")
    gate()
    active = catalog.active_manifest()
    if active != original_manifest:
        raise RecoveryError("rebuilt evidence manifest does not match original immutable source")
    # Verify the actual persisted preview locations are isolated, not stale original ones.
    _source, row = catalog._active()
    previews = row.get("previews")
    if not previews or any(v.get("container") != "derived-t43" for v in previews.values()):
        raise RecoveryError("recovery previews are not isolated")
    gate()
    return {"run":scope.run_id,"source_manifest_hash":sha256(_json(sorted(active[2]))).hexdigest(),
            "job_manifest_hash":snapshot["job_manifest_hash"],"acl_hash":acl,
            "job_count":1,"chunk_count":len(active[2]),"preview_count":len(previews),
            "index":scope.rebuilt_index,"logical_restore_proved_by_transport":True,
            "recovered_runtime_proved_by_transport":True,"pitr_proved":False,
            "staging_validated":False,"requires_authenticated_rollback_probe":True}
