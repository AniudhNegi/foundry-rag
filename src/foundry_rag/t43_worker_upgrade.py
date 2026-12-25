"""Bounded synthetic Functions worker upgrade guard (injected private transport).

No SDK, network, deployment or credential entrypoint. An accepted SCM upload is
not a running package proof. The operator must bind each transport method to
the exact disposable Functions app, package blob, queue and private test route.
"""
import ast
from io import BytesIO
from pathlib import Path
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from time import monotonic
from zipfile import ZipFile, BadZipFile

from .staging_recovery import RecoveryError, Scope
from .staging_names import names_for

SHA = re.compile(r"[a-f0-9]{64}")
COMMIT = re.compile(r"[a-f0-9]{40}")
MAX_ZIP = 32 * 1024 * 1024
ETAG = re.compile(r"0x[0-9A-Fa-f]+")


def _hash(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def canonical_etag(value):
    """Return Azure's opaque ETag without one SDK-added quote pair.

    Weak validators, whitespace, escaping and repeated quoting are rejected.
    The caller must still pass the exact raw value returned by the current
    properties read to the conditional download.
    """
    if not isinstance(value, str) or not value or value != value.strip():
        raise RecoveryError("package ETag unavailable")
    if value.startswith('"') or value.endswith('"'):
        if len(value) < 3 or not (value.startswith('"') and value.endswith('"')):
            raise RecoveryError("package ETag representation invalid")
        value = value[1:-1]
    if not ETAG.fullmatch(value):
        raise RecoveryError("package ETag representation invalid")
    return value


def verify_blob_etag(observed_raw, expected_raw, expected_canonical_sha256, expected_raw_sha256):
    """Bind a properties read to the reviewed ETag identity.

    Only the documented quoted/unquoted representation difference is accepted.
    The returned value is the untouched current SDK value for IfNotModified.
    """
    if not all(isinstance(pin,str) and SHA.fullmatch(pin) for pin in (expected_canonical_sha256,expected_raw_sha256)):
        raise RecoveryError("reviewed package ETag pin invalid")
    observed = canonical_etag(observed_raw)
    expected = canonical_etag(expected_raw)
    if (observed != expected or sha256(expected.encode("ascii")).hexdigest() != expected_canonical_sha256
            or sha256(expected_raw.encode("ascii")).hexdigest()!=expected_raw_sha256):
        raise RecoveryError("deployed package ETag changed")
    return observed_raw


def verify_active_package_link(link, *, deployment_id, blob_name, size, etag_raw,
                               etag_canonical_sha256, etag_raw_sha256):
    """Verify exact active deployed package metadata and immutable blob link."""
    if (not isinstance(link, dict) or link.get("active_verified") is not True
            or link.get("complete") is not True or link.get("deployment_status")!=4
            or link.get("deployment_event_id") != deployment_id
            or not isinstance(deployment_id,str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",deployment_id)
            or link.get("active_blob_name") != blob_name
            or blob_name!=deployment_id+".zip"
            or link.get("deployment_package_bytes") != size
            or type(size) is not int or not 0 < size <= MAX_ZIP):
        raise RecoveryError("active deployment package link differs")
    verify_blob_etag(etag_raw,link.get("active_blob_etag"),etag_canonical_sha256,etag_raw_sha256)
    return _hash(link)


def zip_content_manifest(raw,commit):
    """Hash exact unpacked regular files; allow safe leading ./ repack aliases.

    No extraction, symlinks, traversal, duplicates, encrypted/special members,
    partial file reads or unbounded decompression. Directory entries do not
    participate in the content digest, but their canonical names are fenced.
    """
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_ZIP or not COMMIT.fullmatch(commit):
        raise RecoveryError("invalid bounded ZIP")
    files={};seen=set();total=0
    try:
        with ZipFile(BytesIO(raw)) as bundle:
            names=bundle.namelist()
            if len(names)>20000 or len(names)!=len(set(names)):
                raise RecoveryError("duplicate or excessive ZIP members")
            for item in bundle.infolist():
                name=item.orig_filename
                if ("\x00" in name or name.startswith("/") or "\\" in name
                        or re.match(r"^[A-Za-z]:",name)):
                    raise RecoveryError("unsafe ZIP path")
                while name.startswith("./"): name=name[2:]
                if not name and item.is_dir() and item.filename=="./":continue
                name=name.rstrip("/")
                if (not name or re.match(r"^[A-Za-z]:",name)
                        or any(part in ("",".","..") for part in name.split("/"))
                        or name in seen):
                    raise RecoveryError("unsafe or duplicate canonical ZIP path")
                seen.add(name)
                mode=(item.external_attr>>16)&0o170000
                if item.flag_bits&1 or mode not in ((0,0o040000) if item.is_dir() else (0,0o100000)):
                    raise RecoveryError("unsafe ZIP member type")
                if item.is_dir():continue
                total+=item.file_size
                if item.file_size>64*1024*1024 or total>256*1024*1024:
                    raise RecoveryError("ZIP decompressed size bound exceeded")
                h=sha256();size=0
                with bundle.open(item) as stream:
                    for block in iter(lambda:stream.read(1024*1024),b""):
                        size+=len(block)
                        if size>item.file_size:raise RecoveryError("ZIP member size differs")
                        h.update(block)
                if size!=item.file_size:raise RecoveryError("ZIP member size differs")
                files[name]={"bytes":size,"sha256":h.hexdigest()}
    except (BadZipFile,NotImplementedError,RuntimeError) as error:
        if isinstance(error,RecoveryError):raise
        raise RecoveryError("invalid ZIP member data") from None
    marker=files.get("FOUNDRY_SOURCE_COMMIT")
    if marker!={"bytes":41,"sha256":sha256((commit+"\n").encode()).hexdigest()}:
        raise RecoveryError("ZIP source commit differs")
    # A file cannot also be an ancestor directory of another member.
    if any("/".join(name.split("/")[:i]) in files for name in seen for i in range(1,len(name.split("/")))):
        raise RecoveryError("ZIP file/directory path conflict")
    return _hash(files),len(files)


def verify_deployed_content(scope,manifest_sha256,pin,link,*,get_properties,download,observed_epoch_ms):
    """Read exact deployment ZIP via current raw IfNotModified ETag.

    The callbacks must use the approved private route and exact account/container;
    byte comparison is performed here, not trusted to a transport assertion.
    """
    scope.check(scope.resource_group)
    expected={"run":scope.run_id,"manifest_sha256":manifest_sha256,
        "worker_resource":f"/subscriptions/9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9/resourceGroups/{scope.resource_group}/providers/Microsoft.Web/sites/{scope.worker}",
        "deployment_container":f"{names_for(scope.run_id).host_storage}/function-packages"}
    if (not isinstance(link,dict) or any(link.get(k)!=v for k,v in expected.items()) or not SHA.fullmatch(pin.content_manifest_sha256 or "")
            or type(pin.file_count) is not int or pin.file_count<=0 or type(observed_epoch_ms) is not int or observed_epoch_ms<=0):
        raise RecoveryError("exact deployed package scope or scanned content pin differs")
    name=link.get("active_blob_name")
    # Validate the pinned deployment ID/name before any data-plane callback.
    verify_active_package_link(link,deployment_id=link.get("deployment_event_id"),blob_name=name,
        size=link.get("deployment_package_bytes"),etag_raw=link.get("active_blob_etag"),
        etag_canonical_sha256=link.get("etag_canonical_sha256"),etag_raw_sha256=link.get("etag_raw_sha256"))
    props=get_properties(scope,name)
    link_pin=verify_active_package_link(link,deployment_id=link.get("deployment_event_id"),blob_name=name,
        size=props["size"],etag_raw=props["etag"],etag_canonical_sha256=link.get("etag_canonical_sha256"),
        etag_raw_sha256=link.get("etag_raw_sha256"))
    # Pass the exact raw current value to the conditional transport.
    current_raw=verify_blob_etag(props["etag"],link["active_blob_etag"],link["etag_canonical_sha256"],link["etag_raw_sha256"])
    raw=download(scope,name,current_raw,props["size"])
    if not isinstance(raw,bytes) or len(raw)!=props["size"]:
        raise RecoveryError("incomplete conditional deployed ZIP read")
    after=get_properties(scope,name)
    if after["size"]!=props["size"]:
        raise RecoveryError("deployed package changed during read")
    verify_blob_etag(after["etag"],current_raw,link["etag_canonical_sha256"],sha256(current_raw.encode("ascii")).hexdigest())
    content,count=zip_content_manifest(raw,pin.commit)
    if (content,count)!=(pin.content_manifest_sha256,pin.file_count):
        raise RecoveryError("provider repackaged content differs from scanned package")
    return {"run":scope.run_id,"manifest_sha256":manifest_sha256,"active_link":link,"active_link_sha256":link_pin,
        "scanned_package_sha256":pin.sha256,"source_commit":pin.commit,"deployed_zip_sha256":sha256(raw).hexdigest(),
        "deployed_bytes":len(raw),"content_manifest_sha256":content,"file_count":count,
        "before_etag_raw_sha256":sha256(current_raw.encode("ascii")).hexdigest(),
        "after_etag_raw_sha256":sha256(after["etag"].encode("ascii")).hexdigest(),
        "before_etag_raw":current_raw,"after_etag_raw":after["etag"],
        "observed_epoch_ms":observed_epoch_ms}


@dataclass(frozen=True)
class PackagePin:
    commit: str
    sha256: str
    queue_contract: str
    host_contract: str
    content_manifest_sha256: str = ""
    file_count: int = 0


def package_pin(path, commit, checksum):
    """Read exact frozen package bytes; compare conservative queue contract.

    This does not substitute for clean release scan, Linux dependencies,
    authenticated SCM acknowledgement or deployed source/package readback.
    """
    if (not isinstance(commit,str) or not COMMIT.fullmatch(commit)
            or not isinstance(checksum,str) or not SHA.fullmatch(checksum)
            or path.is_symlink() or not path.is_file()
            or not 0 < path.stat().st_size <= MAX_ZIP):
        raise RecoveryError("invalid reviewed Functions package")
    raw=path.read_bytes()
    if len(raw)>MAX_ZIP or sha256(raw).hexdigest()!=checksum:
        raise RecoveryError("reviewed Functions package hash differs")
    content,count=zip_content_manifest(raw,commit)
    with ZipFile(BytesIO(raw)) as bundle:
        names=bundle.namelist()
        if len(names)!=len(set(names)):
            raise RecoveryError("ambiguous package members")
        def read(name,maximum):
            info=bundle.getinfo(name)
            if info.file_size>maximum or info.is_dir() or (info.external_attr>>16)&0o170000==0o120000:
                raise RecoveryError("unsafe package contract member")
            return bundle.read(info)
        if read("FOUNDRY_SOURCE_COMMIT",41)!=(commit+"\n").encode():
            raise RecoveryError("Functions source commit differs")
        host=json.loads(read("host.json",16384))
        service=host["extensions"]["serviceBus"]
        durable=host["extensions"]["durableTask"]
        if (service.get("maxConcurrentSessions")!=1 or service.get("prefetchCount")!=0
                or durable.get("overridableExistingInstanceStates")!="NonRunningStates"):
            raise RecoveryError("queue serialization or replay contract changed")
        def definitions(file, required):
            tree=ast.parse(read(file,256*1024).decode())
            nodes=[node for node in ast.walk(tree) if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))
                   and node.name in required]
            if len(nodes)!=len(required) or {node.name for node in nodes}!=set(required):
                raise RecoveryError("missing or duplicate queue contract definitions")
            return {node.name:ast.dump(node,include_attributes=False) for node in nodes}
        worker=definitions("foundry_rag/durable_pdf_worker.py", ("PdfJobRef","queue_refs","dispatch","orchestrate_publication"))
        bindings=definitions("function_app.py",("t23_queue","t23_durable_pdf","t24_replay_pdf","t24_replay_outbox","t24_dead_letter"))
        # Only these queue/envelope/dispatch and actual host contracts need be
        # identical; code outside them can change for a real distinct upgrade.
        return PackagePin(commit,checksum,_hash({"worker":worker,"bindings":bindings}),_hash(host),content,count)


@dataclass(frozen=True)
class DrainEvidence:
    active: int
    scheduled: int
    transfer: int
    dead_letter: int
    transfer_dead_letter: int
    durable_inflight: int
    observed_epoch_ms: int = 0
    maintenance_fence_sha256: str = ""
    durable_queue_count: int | None = None
    replay_outbox: int | None = None
    nonterminal_ingestion: int | None = None

    def drained(self):
        vals=(self.active,self.scheduled,self.transfer,self.dead_letter,self.transfer_dead_letter,self.durable_inflight)
        return (all(type(v) is int and v>=0 for v in vals)
                and self.active==self.scheduled==self.transfer==self.transfer_dead_letter==self.durable_inflight==0
                and all(type(v) is int and v==0 for v in (self.durable_queue_count,self.replay_outbox,self.nonterminal_ingestion)))

    def after_fence(self, fence_sha256, fence_epoch_ms, now_epoch_ms):
        return (self.drained() and SHA.fullmatch(fence_sha256 or "") is not None
                and self.maintenance_fence_sha256 == fence_sha256
                and type(fence_epoch_ms) is int and fence_epoch_ms > 0
                and type(self.observed_epoch_ms) is int and type(now_epoch_ms) is int
                and fence_epoch_ms <= self.observed_epoch_ms <= now_epoch_ms
                and now_epoch_ms-self.observed_epoch_ms<=300000)


@dataclass(frozen=True)
class WorkerReadback:
    resource_id: str
    state: str
    package_commit: str
    package_sha256: str
    host_scope_hash: str
    old_instances: int
    trigger_ready: bool


@dataclass(frozen=True)
class PostUpgradeEvidence:
    source_id: str
    version: str
    job_id: str
    job_count: int
    publication_count: int
    duplicate_deliveries: int
    candidate_commit: str
    candidate_package_sha256: str
    ready: bool
    same_version_citation: bool
    current_acl_enforced: bool


def verify_maintenance_fence(scope,manifest_sha256,resource,evidence):
    """Require specific readbacks, not optimistic producer/replay booleans."""
    row=evidence.get("maintenance_fence")
    if not isinstance(row,dict):raise RecoveryError("maintenance fence receipt missing")
    fence=evidence.get("maintenance_fence_sha256"); epoch=evidence.get("fence_epoch_ms")
    app=resource.split("/providers/")[0]+"/providers/Microsoft.App/containerApps/"+scope.app
    expected={"run":scope.run_id,"manifest_sha256":manifest_sha256,"worker_resource":resource,
        "api_resource":app,"api_state":"Stopped","api_replicas":0,"git_active_executions":0,
        "replay_timer_disabled":True,"reconcile_timer_disabled":True,
        "private_uploads_unavailable":True,"no_other_input_writer":True,"git_webhook_disabled":True}
    if (any(row.get(k)!=v for k,v in expected.items()) or type(row.get("api_replicas")) is not int
            or type(row.get("git_active_executions")) is not int or type(epoch) is not int or epoch<=0
            or row.get("observed_epoch_ms")!=epoch or _hash(row)!=fence
            or not all(SHA.fullmatch(row.get(k,"")) for k in ("api_readback_sha256","worker_settings_readback_sha256",
                     "git_execution_readback_sha256","input_writer_readback_sha256"))
            or not re.fullmatch(r"Sentinel_[a-f0-9]{32}",row.get("owner_approval_id",""))):
        raise RecoveryError("maintenance producer/replay fence missing or changed")
    return fence,epoch


def run_upgrade(scope:Scope,*,expected_group,subscription,manifest_sha256,old,candidate,
                expected_host_scope_hash,fixture_source,fixture_version,transport,deadline,
                clock=monotonic):
    """Guard exact quiesce→drain→stop→one SCM submit→readback→probe→drain.

    Transport operations must be authenticated and scoped; failures leave
    producers quiesced for independent cleanup rather than triggering retries.
    Test fixtures must be approved, generated-only and version-pinned.
    """
    scope.check(expected_group)
    if (not scope.run_id.startswith("c41")
            or subscription!="9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9"
            or not SHA.fullmatch(manifest_sha256)
            or not COMMIT.fullmatch(old.commit) or not COMMIT.fullmatch(candidate.commit)
            or not all(SHA.fullmatch(x) for x in (old.sha256,candidate.sha256,
                old.queue_contract,candidate.queue_contract,old.host_contract,candidate.host_contract,
                old.content_manifest_sha256,candidate.content_manifest_sha256,expected_host_scope_hash,fixture_source))
            or any(type(p.file_count) is not int or p.file_count<=0 for p in (old,candidate))
            or old.commit==candidate.commit or old.sha256==candidate.sha256
            or old.queue_contract!=candidate.queue_contract or old.host_contract!=candidate.host_contract
            or not isinstance(fixture_version,str) or not 1<=len(fixture_version)<=128):
        raise RecoveryError("distinct approved compatible worker package pins required")
    resource=f"/subscriptions/{subscription}/resourceGroups/{scope.resource_group}/providers/Microsoft.Web/sites/{scope.worker}"
    start=clock()
    def bound():
        if clock()>=deadline:
            raise RecoveryError("worker upgrade cutoff reached")
    def gate():
        bound()
        evidence=transport.gate(scope,manifest_sha256,old,candidate,fixture_source,fixture_version)
        expected={"run":scope.run_id,"manifest_sha256":manifest_sha256,
                  "old_sha256":old.sha256,"candidate_sha256":candidate.sha256,
                  "worker_resource":resource,"fixture_source":fixture_source,"fixture_version":fixture_version}
        if (any(evidence.get(k)!=v for k,v in expected.items())
                or any(evidence.get(k) is not True for k in ("cleanup_armed","cost_approved",
                      "protected_package_pins_verified","private_scm_verified",
                      "producer_writes_blocked","replay_dispatch_blocked","one_run_approved"))):
            raise RecoveryError("maintenance, release, exact scope or budget gate not verified")
        result=verify_maintenance_fence(scope,manifest_sha256,resource,evidence)
        now=transport.observed_epoch_ms()
        verified=evidence.get("maintenance_verified_epoch_ms")
        recheck=evidence.get("maintenance_recheck_sha256","")
        if (type(now) is not int or type(verified) is not int
                or not result[1]<=verified<=now or now-verified>300000
                or not isinstance(recheck,str) or not SHA.fullmatch(recheck)):
            raise RecoveryError("maintenance fence observation expired")
        return result
    def current(pin,state,ready):
        bound()
        row=transport.worker_readback(scope)
        if (row.resource_id!=resource or row.state!=state
                or row.package_commit!=pin.commit or not SHA.fullmatch(row.package_sha256 or "")
                or row.host_scope_hash!=expected_host_scope_hash
                or type(row.old_instances) is not int or row.old_instances!=0
                or row.trigger_ready is not ready):
            raise RecoveryError("exact deployed worker/host/trigger evidence differs")
        link=transport.active_package_link(scope)
        proof=verify_deployed_content(scope,manifest_sha256,pin,link,
            get_properties=transport.package_blob_properties,download=transport.read_package_blob,
            observed_epoch_ms=transport.observed_epoch_ms())
        if proof["deployed_zip_sha256"]!=row.package_sha256:
            raise RecoveryError("exact deployed worker byte readback differs")
        bound()
        return proof
    fence,fence_epoch=gate()
    old_proof=current(old,"Running",True)
    baseline=transport.drain_evidence(scope)
    if not baseline.after_fence(fence,fence_epoch,transport.observed_epoch_ms()):
        raise RecoveryError("post-fence queue or durable drain not verified")
    if gate()!=(fence,fence_epoch):
        raise RecoveryError("maintenance fence changed")
    transport.stop_worker(scope)
    stopped_proof=current(old,"Stopped",False)
    if stopped_proof["active_link_sha256"]!=old_proof["active_link_sha256"]:
        raise RecoveryError("old active deployment changed while fencing")
    stopped=transport.drain_evidence(scope)
    if (not stopped.after_fence(fence,fence_epoch,transport.observed_epoch_ms())
            or stopped.dead_letter != baseline.dead_letter):
        raise RecoveryError("drain changed after stopping old worker")
    if gate()!=(fence,fence_epoch):
        raise RecoveryError("maintenance fence changed")
    # Exactly one ambiguous-sensitive submission. No retry on any exception.
    if transport.submit_package_once(scope,candidate)!=202:
        raise RecoveryError("private SCM package submission not acknowledged")
    bound()
    transport.wait_for_deployed_worker(scope,candidate,deadline)
    candidate_proof=current(candidate,"Running",True)
    if candidate_proof["active_link"].get("deployment_event_id")==old_proof["active_link"].get("deployment_event_id"):
        raise RecoveryError("candidate deployment identity did not change")
    before_probe=transport.drain_evidence(scope)
    if (not before_probe.after_fence(fence,fence_epoch,transport.observed_epoch_ms())
            or before_probe.dead_letter != baseline.dead_letter):
        raise RecoveryError("drain changed before candidate probe")
    if gate()!=(fence,fence_epoch):
        raise RecoveryError("maintenance fence changed")
    result=transport.probe_one_fixture(scope,fixture_source,fixture_version,candidate,deadline)
    if (result.source_id!=fixture_source or result.version!=fixture_version
            or not SHA.fullmatch(result.job_id) or type(result.job_count) is not int or result.job_count!=1
            or type(result.publication_count) is not int or result.publication_count!=1
            or type(result.duplicate_deliveries) is not int or result.duplicate_deliveries<1
            or result.candidate_commit!=candidate.commit or result.candidate_package_sha256!=candidate_proof["deployed_zip_sha256"]
            or any(v is not True for v in (result.ready,result.same_version_citation,result.current_acl_enforced))):
        raise RecoveryError("candidate fixture publication/authorization not demonstrated exactly once")
    if gate()!=(fence,fence_epoch):
        raise RecoveryError("maintenance fence changed")
    after_probe=transport.drain_evidence(scope)
    if (not after_probe.after_fence(fence,fence_epoch,transport.observed_epoch_ms())
            or after_probe.dead_letter != baseline.dead_letter):
        raise RecoveryError("candidate worker did not return to exact drained state")
    final_proof=current(candidate,"Running",True)
    if final_proof["active_link_sha256"]!=candidate_proof["active_link_sha256"]:
        raise RecoveryError("candidate active deployment changed during probe")
    bound()
    return {"run":scope.run_id,"manifest_sha256":manifest_sha256,"old_commit":old.commit,
            "candidate_commit":candidate.commit,"old_package_sha256":old.sha256,
            "candidate_package_sha256":candidate.sha256,"queue_contract":old.queue_contract,
            "host_contract":old.host_contract,"dead_letter_count":baseline.dead_letter,
            "old_deployed_zip_sha256":old_proof["deployed_zip_sha256"],
            "candidate_deployed_zip_sha256":candidate_proof["deployed_zip_sha256"],
            "old_content_manifest_sha256":old.content_manifest_sha256,
            "candidate_content_manifest_sha256":candidate.content_manifest_sha256,
            "one_probe_publication":True,"one_scm_submission":True,
            "elapsed_ms":int((clock()-start)*1000),"producers_remain_quiesced":True,
            "staging_validated":False}
