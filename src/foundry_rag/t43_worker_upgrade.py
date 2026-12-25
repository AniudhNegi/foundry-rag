"""Bounded synthetic Functions worker upgrade guard (injected private transport).

No SDK, network, deployment or credential entrypoint. An accepted SCM upload is
not a running package proof. The operator must bind each transport method to
the exact disposable Functions app, package blob, queue and private test route.
"""
import ast
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from time import monotonic
from zipfile import ZipFile

from .staging_recovery import RecoveryError, Scope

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
    return value.upper()


def verify_blob_etag(observed_raw, expected_raw, expected_canonical_sha256):
    """Bind a properties read to the reviewed ETag identity.

    Only the documented quoted/unquoted representation difference is accepted.
    The returned value is the untouched current SDK value for IfNotModified.
    """
    if not isinstance(expected_canonical_sha256, str) or not SHA.fullmatch(expected_canonical_sha256):
        raise RecoveryError("reviewed package ETag pin invalid")
    observed = canonical_etag(observed_raw)
    expected = canonical_etag(expected_raw)
    if observed != expected or sha256(expected.encode("ascii")).hexdigest() != expected_canonical_sha256:
        raise RecoveryError("deployed package ETag changed")
    return observed_raw


def verify_active_package_link(link, *, deployment_id, blob_name, size, etag_raw,
                               etag_canonical_sha256):
    """Verify immutable deployment-to-blob linkage without reading ZIP bytes."""
    if (not isinstance(link, dict) or link.get("active_verified") is not True
            or link.get("deployment_event_id") != deployment_id
            or link.get("active_blob_name") != blob_name
            or link.get("deployment_package_bytes") != size
            or type(size) is not int or not 0 < size <= MAX_ZIP):
        raise RecoveryError("active deployment package link differs")
    verify_blob_etag(link.get("active_blob_etag"), etag_raw, etag_canonical_sha256)
    return _hash(link)


@dataclass(frozen=True)
class PackagePin:
    commit: str
    sha256: str
    queue_contract: str
    host_contract: str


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
    from io import BytesIO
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
        return PackagePin(commit,checksum,_hash({"worker":worker,"bindings":bindings}),_hash(host))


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

    def drained(self):
        vals=(self.active,self.scheduled,self.transfer,self.dead_letter,self.transfer_dead_letter,self.durable_inflight)
        return (all(type(v) is int and v>=0 for v in vals)
                and self.active==self.scheduled==self.transfer==self.transfer_dead_letter==self.durable_inflight==0)

    def after_fence(self, fence_sha256, fence_epoch_ms):
        return (self.drained() and SHA.fullmatch(fence_sha256 or "") is not None
                and self.maintenance_fence_sha256 == fence_sha256
                and type(fence_epoch_ms) is int and fence_epoch_ms > 0
                and type(self.observed_epoch_ms) is int and self.observed_epoch_ms >= fence_epoch_ms)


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
                expected_host_scope_hash,fixture_source))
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
        fence=evidence.get("maintenance_fence_sha256")
        epoch=evidence.get("fence_epoch_ms")
        if not isinstance(fence,str) or not SHA.fullmatch(fence) or type(epoch) is not int or epoch<=0:
            raise RecoveryError("maintenance producer/replay fence missing")
        return fence,epoch
    def current(pin,state,ready):
        bound()
        row=transport.worker_readback(scope)
        if (row.resource_id!=resource or row.state!=state
                or row.package_commit!=pin.commit or row.package_sha256!=pin.sha256
                or row.host_scope_hash!=expected_host_scope_hash
                or type(row.old_instances) is not int or row.old_instances!=0
                or row.trigger_ready is not ready):
            raise RecoveryError("exact deployed worker/host/trigger evidence differs")
    fence,fence_epoch=gate()
    current(old,"Running",True)
    baseline=transport.drain_evidence(scope)
    if not baseline.after_fence(fence,fence_epoch):
        raise RecoveryError("post-fence queue or durable drain not verified")
    if gate()!=(fence,fence_epoch):
        raise RecoveryError("maintenance fence changed")
    transport.stop_worker(scope)
    current(old,"Stopped",False)
    stopped=transport.drain_evidence(scope)
    if (not stopped.after_fence(fence,fence_epoch)
            or stopped.dead_letter != baseline.dead_letter):
        raise RecoveryError("drain changed after stopping old worker")
    if gate()!=(fence,fence_epoch):
        raise RecoveryError("maintenance fence changed")
    # Exactly one ambiguous-sensitive submission. No retry on any exception.
    if transport.submit_package_once(scope,candidate)!=202:
        raise RecoveryError("private SCM package submission not acknowledged")
    bound()
    transport.wait_for_deployed_worker(scope,candidate,deadline)
    current(candidate,"Running",True)
    before_probe=transport.drain_evidence(scope)
    if (not before_probe.after_fence(fence,fence_epoch)
            or before_probe.dead_letter != baseline.dead_letter):
        raise RecoveryError("drain changed before candidate probe")
    if gate()!=(fence,fence_epoch):
        raise RecoveryError("maintenance fence changed")
    result=transport.probe_one_fixture(scope,fixture_source,fixture_version,candidate,deadline)
    if (result.source_id!=fixture_source or result.version!=fixture_version
            or not SHA.fullmatch(result.job_id) or type(result.job_count) is not int or result.job_count!=1
            or type(result.publication_count) is not int or result.publication_count!=1
            or type(result.duplicate_deliveries) is not int or result.duplicate_deliveries<1
            or result.candidate_commit!=candidate.commit or result.candidate_package_sha256!=candidate.sha256
            or any(v is not True for v in (result.ready,result.same_version_citation,result.current_acl_enforced))):
        raise RecoveryError("candidate fixture publication/authorization not demonstrated exactly once")
    if gate()!=(fence,fence_epoch):
        raise RecoveryError("maintenance fence changed")
    after_probe=transport.drain_evidence(scope)
    if (not after_probe.after_fence(fence,fence_epoch)
            or after_probe.dead_letter != baseline.dead_letter):
        raise RecoveryError("candidate worker did not return to exact drained state")
    current(candidate,"Running",True)
    bound()
    return {"run":scope.run_id,"manifest_sha256":manifest_sha256,"old_commit":old.commit,
            "candidate_commit":candidate.commit,"old_package_sha256":old.sha256,
            "candidate_package_sha256":candidate.sha256,"queue_contract":old.queue_contract,
            "host_contract":old.host_contract,"dead_letter_count":baseline.dead_letter,
            "one_probe_publication":True,"one_scm_submission":True,
            "elapsed_ms":int((clock()-start)*1000),"producers_remain_quiesced":True,
            "staging_validated":False}
