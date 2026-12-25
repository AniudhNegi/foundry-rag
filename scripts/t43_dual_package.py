"""Exact five-profile two-worker package frame; no Azure entrypoint.

Pack/unpack the approved private Relay wire as OCI bytes, old ZIP, new ZIP.
The independent manifest pin must come from the reviewed protected sender.
No blob write, SCM call or claim of deployment follows from a local frame.
"""
import argparse
from io import BytesIO
import ast
from hashlib import sha256, file_digest
import json
from pathlib import Path
import re
import tempfile
import time
import os
import sys
from zipfile import ZipFile, BadZipFile

MAX_ZIP = 32 * 1024 * 1024
MAX_WIRE = 512 * 1024 * 1024
BLOCK = 1024 * 1024
RUN = re.compile(r"c41f[a-z0-9]{4,8}")
SHA = re.compile(r"[a-f0-9]{64}")
COMMIT = re.compile(r"[a-f0-9]{40}")
ETAG = re.compile(r"0x[0-9A-Fa-f]+")
BASELINE = "a3e2f6a37e2af86e78f12e9f38f205f96bdcb6e4"
# Check actual worker adapters, not merely a different source marker or eval.
BEHAVIOR = ("foundry_rag/azure_models.py", "foundry_rag/operations.py",
            "foundry_rag/pdf_ingestion.py", "foundry_rag/publication.py",
            "foundry_rag/azure_search_publication.py")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def hash_json(value):
    return sha256(canonical(value)).hexdigest()


def digest(path):
    require(path.is_file() and not path.is_symlink(), "expected regular reviewed file")
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()


def canonical_etag(value):
    """Return Azure's opaque ETag without one SDK-added quote pair.

    Weak validators, whitespace, escaping and repeated quoting are rejected.
    The caller must still pass the exact raw value returned by the current
    properties read to the conditional download.
    """
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("package ETag unavailable")
    if value.startswith('"') or value.endswith('"'):
        if len(value) < 3 or not (value.startswith('"') and value.endswith('"')):
            raise ValueError("package ETag representation invalid")
        value = value[1:-1]
    if not ETAG.fullmatch(value):
        raise ValueError("package ETag representation invalid")
    return value


def verify_blob_etag(observed_raw, expected_raw, expected_canonical_sha256, expected_raw_sha256):
    """Bind a properties read to the reviewed ETag identity.

    Only the documented quoted/unquoted representation difference is accepted.
    The returned value is the untouched current SDK value for IfNotModified.
    """
    if not all(isinstance(pin,str) and SHA.fullmatch(pin) for pin in (expected_canonical_sha256,expected_raw_sha256)):
        raise ValueError("reviewed package ETag pin invalid")
    observed = canonical_etag(observed_raw)
    expected = canonical_etag(expected_raw)
    if (observed != expected or sha256(expected.encode("ascii")).hexdigest() != expected_canonical_sha256
            or sha256(expected_raw.encode("ascii")).hexdigest()!=expected_raw_sha256):
        raise ValueError("deployed package ETag changed")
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
        raise ValueError("active deployment package link differs")
    verify_blob_etag(etag_raw,link.get("active_blob_etag"),etag_canonical_sha256,etag_raw_sha256)
    return hash_json(link)


def zip_content_manifest(raw,commit):
    """Hash exact unpacked regular files; allow safe leading ./ repack aliases.

    No extraction, symlinks, traversal, duplicates, encrypted/special members,
    partial file reads or unbounded decompression. Directory entries do not
    participate in the content digest, but their canonical names are fenced.
    """
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_ZIP or not COMMIT.fullmatch(commit):
        raise ValueError("invalid bounded ZIP")
    files={};seen=set();total=0
    try:
        with ZipFile(BytesIO(raw)) as bundle:
            names=bundle.namelist()
            if len(names)>20000 or len(names)!=len(set(names)):
                raise ValueError("duplicate or excessive ZIP members")
            for item in bundle.infolist():
                name=item.orig_filename
                if ("\x00" in name or name.startswith("/") or "\\" in name
                        or re.match(r"^[A-Za-z]:",name)):
                    raise ValueError("unsafe ZIP path")
                while name.startswith("./"): name=name[2:]
                if not name and item.is_dir() and item.filename=="./":continue
                name=name.rstrip("/")
                if (not name or re.match(r"^[A-Za-z]:",name)
                        or any(part in ("",".","..") for part in name.split("/"))
                        or name in seen):
                    raise ValueError("unsafe or duplicate canonical ZIP path")
                seen.add(name)
                mode=(item.external_attr>>16)&0o170000
                if item.flag_bits&1 or mode not in ((0,0o040000) if item.is_dir() else (0,0o100000)):
                    raise ValueError("unsafe ZIP member type")
                if item.is_dir():continue
                total+=item.file_size
                if item.file_size>64*1024*1024 or total>256*1024*1024:
                    raise ValueError("ZIP decompressed size bound exceeded")
                h=sha256();size=0
                with bundle.open(item) as stream:
                    for block in iter(lambda:stream.read(1024*1024),b""):
                        size+=len(block)
                        if size>item.file_size:raise ValueError("ZIP member size differs")
                        h.update(block)
                if size!=item.file_size:raise ValueError("ZIP member size differs")
                files[name]={"bytes":size,"sha256":h.hexdigest()}
    except (BadZipFile,NotImplementedError,RuntimeError) as error:
        raise ValueError("invalid ZIP member data") from None
    marker=files.get("FOUNDRY_SOURCE_COMMIT")
    if marker!={"bytes":41,"sha256":sha256((commit+"\n").encode()).hexdigest()}:
        raise ValueError("ZIP source commit differs")
    # A file cannot also be an ancestor directory of another member.
    if any("/".join(name.split("/")[:i]) in files for name in seen for i in range(1,len(name.split("/")))):
        raise ValueError("ZIP file/directory path conflict")
    return hash_json(files),len(files)


def inspected_package(path,commit,scan_sha,*,content=True):
    require(isinstance(commit,str) and COMMIT.fullmatch(commit)
            and isinstance(scan_sha,str) and SHA.fullmatch(scan_sha),"invalid package source/scan pin")
    require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=MAX_ZIP,
            "invalid reviewed worker package size")
    checksum=digest(path); length=path.stat().st_size
    raw=path.read_bytes();require(len(raw)==length and sha256(raw).hexdigest()==checksum,"ZIP changed while reading")
    content_hash,count=zip_content_manifest(raw,commit) if content else ("",0)
    with ZipFile(path) as bundle:
        names=bundle.namelist()
        require(len(names)==len(set(names)),"duplicate ZIP member")
        def read(name,maximum):
            info=bundle.getinfo(name)
            require(not info.is_dir() and info.file_size<=maximum
                    and ((info.external_attr>>16)&0o170000)!=0o120000,"unsafe ZIP member")
            return bundle.read(info)
        require(read("FOUNDRY_SOURCE_COMMIT",41)==(commit+"\n").encode(),"ZIP source marker mismatch")
        host=json.loads(read("host.json",16384))
        sb=host["extensions"]["serviceBus"]; durable=host["extensions"]["durableTask"]
        require(sb.get("maxConcurrentSessions")==1 and sb.get("prefetchCount")==0
                and durable.get("overridableExistingInstanceStates")=="NonRunningStates","queue/replay host contract changed")
        def definitions(file,required):
            tree=ast.parse(read(file,256*1024).decode())
            nodes=[n for n in ast.walk(tree) if isinstance(n,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)) and n.name in required]
            require(len(nodes)==len(required) and {n.name for n in nodes}==set(required),"missing/duplicate queue contract")
            return {n.name:ast.dump(n,include_attributes=False) for n in nodes}
        worker=definitions("foundry_rag/durable_pdf_worker.py",("PdfJobRef","queue_refs","dispatch","orchestrate_publication"))
        bindings=definitions("function_app.py",("t23_queue","t23_durable_pdf","t24_replay_pdf","t24_replay_outbox","t24_dead_letter"))
        behavior={name:sha256(read(name,256*1024)).hexdigest() for name in BEHAVIOR}
    require(digest(path)==checksum and path.stat().st_size==length,"ZIP changed while inspected")
    result={"commit":commit,"bytes":length,"sha256":checksum,"scan_sha256":scan_sha,
            "queue_contract":hash_json({"worker":worker,"bindings":bindings}),
            "host_contract":hash_json(host),"worker_behavior":behavior}
    if content:result.update(content_manifest_sha256=content_hash,file_count=count)
    return result


def checked_manifest(manifest,pin,run,source):
    require(isinstance(pin,str) and SHA.fullmatch(pin) and hash_json(manifest)==pin,
            "reviewed dual-package manifest pin mismatch")
    require(isinstance(run,str) and RUN.fullmatch(run) and COMMIT.fullmatch(source)
            and set(manifest)=={"schema","run","source","images","baseline","candidate"}
            and manifest["schema"] in ("t43-dual-worker-v1","t43-dual-worker-v2") and manifest["run"]==run
            and manifest["source"]==source,"wrong five-profile manifest")
    images=manifest["images"]
    require(set(images)=={"bytes","sha256"} and type(images["bytes"]) is int
            and images["bytes"]>0 and SHA.fullmatch(images["sha256"]),"invalid image wire pin")
    old,new=manifest["baseline"],manifest["candidate"]
    fields={"commit","bytes","sha256","scan_sha256","queue_contract","host_contract","worker_behavior"}
    v2=manifest["schema"]=="t43-dual-worker-v2"
    if v2:fields|={"content_manifest_sha256","file_count"}
    for item in (old,new):
        require(set(item)==fields
                and COMMIT.fullmatch(item["commit"]) and type(item["bytes"]) is int and 0<item["bytes"]<=MAX_ZIP
                and all(SHA.fullmatch(item[k]) for k in ("sha256","scan_sha256","queue_contract","host_contract"))
                and set(item["worker_behavior"])==set(BEHAVIOR)
                and all(SHA.fullmatch(v) for v in item["worker_behavior"].values())
                and (not v2 or (SHA.fullmatch(item["content_manifest_sha256"]) and type(item["file_count"]) is int
                                and 0<item["file_count"]<=20000)),"invalid exact worker package pin")
    require(old["commit"]==BASELINE and new["commit"]==source and old["commit"]!=new["commit"]
            and old["sha256"]!=new["sha256"] and old["queue_contract"]==new["queue_contract"]
            and old["host_contract"]==new["host_contract"] and old["worker_behavior"]!=new["worker_behavior"],
            "worker packages must be distinct materially compatible releases")
    require(images["bytes"]+old["bytes"]+new["bytes"]<=MAX_WIRE,"combined Relay frame exceeds limit")
    return old,new


def packing(run,source,images,baseline,candidate,old_scan_sha,new_scan_sha,output,receipt):
    require(isinstance(run,str) and RUN.fullmatch(run),"dual mode only permitted for exact c41f profile")
    require(COMMIT.fullmatch(source) and source!=BASELINE,"candidate must be distinct exact main commit")
    require(not images.is_symlink() and images.is_file() and 0<images.stat().st_size<=MAX_WIRE,"invalid image wire")
    manifest={"schema":"t43-dual-worker-v2","run":run,"source":source,
              "images":{"bytes":images.stat().st_size,"sha256":digest(images)},
              "baseline":inspected_package(baseline,BASELINE,old_scan_sha),
              "candidate":inspected_package(candidate,source,new_scan_sha)}
    pin=hash_json(manifest)
    checked_manifest(manifest,pin,run,source)
    require(output.parent==receipt.parent and output!=receipt and not output.exists() and not receipt.exists()
            and not output.is_symlink() and not receipt.is_symlink(),"fresh private frame outputs required")
    with tempfile.TemporaryDirectory(dir=output.parent,prefix=".t43-frame-") as scratch:
        tmp=Path(scratch)/"wire"; rec=Path(scratch)/"receipt"
        with tmp.open("xb") as out:
            for path,item in ((images,manifest["images"]),(baseline,manifest["baseline"]),(candidate,manifest["candidate"])):
                with path.open("rb") as stream:
                    h=sha256();remaining=item["bytes"]
                    while remaining:
                        data=stream.read(min(BLOCK,remaining));require(bool(data),"truncated input")
                        out.write(data);h.update(data);remaining-=len(data)
                    require(not stream.read(1) and h.hexdigest()==item["sha256"],"input changed")
        rec.write_bytes(canonical(manifest))
        tmp.rename(output);rec.rename(receipt)
    return manifest


def unpacking(wire,wire_sha,manifest,pin,run,source,images,baseline,candidate):
    old,new=checked_manifest(manifest,pin,run,source)
    total=sum(item["bytes"] for item in (manifest["images"],old,new))
    require(SHA.fullmatch(wire_sha) and wire.is_file() and not wire.is_symlink()
            and wire.stat().st_size==total,"wrong exact Relay frame")
    targets=(images,baseline,candidate)
    require(len(set(targets))==3 and len({p.parent for p in targets})==1
            and all(not p.exists() and not p.is_symlink() for p in targets),"fresh distinct private outputs required")
    with tempfile.TemporaryDirectory(dir=images.parent,prefix=".t43-split-") as scratch:
        paths=tuple(Path(scratch)/name for name in ("images","old","new"))
        with wire.open("rb") as stream:
            whole=sha256()
            for path,item in zip(paths,(manifest["images"],old,new)):
                h=sha256();remaining=item["bytes"]
                with path.open("xb") as output:
                    while remaining:
                        data=stream.read(min(BLOCK,remaining));require(bool(data),"truncated Relay frame")
                        output.write(data);h.update(data);whole.update(data);remaining-=len(data)
                require(h.hexdigest()==item["sha256"],"Relay member digest differs")
            require(not stream.read(1) and whole.hexdigest()==wire_sha,"wrong or trailing Relay bytes")
        require(inspected_package(paths[1],old["commit"],old["scan_sha256"],content=manifest["schema"]=="t43-dual-worker-v2")==old
                and inspected_package(paths[2],new["commit"],new["scan_sha256"],content=manifest["schema"]=="t43-dual-worker-v2")==new,
                "worker ZIP/source/contract readback differs")
        # Expose outputs only after every exact pin and compatibility check.
        for path,target in zip(paths,targets):
            path.rename(target)


def verify_package(path,manifest,pin,run,source,role):
    old,new=checked_manifest(manifest,pin,run,source)
    require(role in ("baseline","candidate"),"unknown package role")
    expected=old if role=="baseline" else new
    require(inspected_package(path,expected["commit"],expected["scan_sha256"],content=manifest["schema"]=="t43-dual-worker-v2")==expected,
            "private package readback differs from reviewed pin")
    return expected


def package_blob_name(item):
    require(SHA.fullmatch(item["sha256"]),"invalid package blob pin")
    return "upgrade-"+item["sha256"]+".zip"


def _staging_names(run):
    # The protected publisher downloads the exact independently pinned
    # standalone resolver. Source-tree callers resolve the same module.
    if Path(__file__).with_name("staging_names.py").is_file():
        from staging_names import names_for
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from foundry_rag.staging_names import names_for
    return names_for(run)


def checked_upgrade_evidence(authority,old,expected,observed):
    """Protected remote candidate submission requires actual pinned readback chain.

    Owner authority binds independent active package, maintenance and post-stop
    drain receipts; no data/credential retrieval or live attestation is implied.
    """
    fence=authority.get("maintenance_fence"); drain=authority.get("post_fence_drain")
    baseline=authority.get("baseline_package_readback")
    require(all(isinstance(r,dict) for r in (fence,drain,baseline)), "concrete maintenance/readback receipts missing")
    for name,row in (("maintenance_fence",fence),("post_fence_drain",drain),("baseline_package_readback",baseline)):
        require(hash_json(row)==authority.get(name+"_sha256"),"concrete evidence pin mismatch")
    run=expected["run"];resource=expected["worker_resource"]; inventory=authority.get("inventory_manifest_sha256","")
    require(SHA.fullmatch(inventory),"exact staging inventory pin missing")
    names=_staging_names(run)
    group=f"/subscriptions/9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9/resourceGroups/{names.resource_group}"
    require(resource==group+"/providers/Microsoft.Web/sites/"+names.function_app,
            "maintenance worker target differs from exact staging name")
    app=group+"/providers/Microsoft.App/containerApps/"+names.app("api")
    common={"run":run,"manifest_sha256":inventory,"worker_resource":resource}
    for row in (fence,drain):
        require(all(row.get(k)==v for k,v in common.items()),"maintenance evidence target differs")
    require(fence.get("api_resource")==app and fence.get("api_state")=="Stopped"
            and type(fence.get("api_replicas")) is int and fence["api_replicas"]==0
            and type(fence.get("git_active_executions")) is int and fence["git_active_executions"]==0
            and all(fence.get(k) is True for k in ("replay_timer_disabled","reconcile_timer_disabled",
                "private_uploads_unavailable","no_other_input_writer","git_webhook_disabled"))
            and all(SHA.fullmatch(fence.get(k,"")) for k in ("api_readback_sha256","worker_settings_readback_sha256",
                "git_execution_readback_sha256","input_writer_readback_sha256"))
            and re.fullmatch(r"Sentinel_[a-f0-9]{32}",fence.get("owner_approval_id","")),
            "actual producer/replay maintenance fence missing")
    require(drain.get("maintenance_fence_sha256")==authority["maintenance_fence_sha256"]
            and drain.get("worker_state")=="Stopped"
            and all(type(drain.get(k)) is int and drain[k]==0 for k in ("active","scheduled","transfer",
                "transfer_dead_letter","durable_inflight","durable_queue_count","replay_outbox","nonterminal_ingestion"))
            and type(drain.get("dead_letter")) is int and drain["dead_letter"]>=0
            and type(drain.get("baseline_dead_letter")) is int and drain["dead_letter"]==drain["baseline_dead_letter"]
            and all(SHA.fullmatch(drain.get(k,"")) for k in ("worker_state_readback_sha256","broker_readback_sha256",
                "durable_readback_sha256","outbox_readback_sha256"))
            and all(type(r.get("observed_epoch_ms")) is int for r in (fence,drain,baseline))
            and 0<fence["observed_epoch_ms"]<=drain["observed_epoch_ms"]<=observed*1000
            and fence["observed_epoch_ms"]<=baseline["observed_epoch_ms"]<=observed*1000
            and observed*1000-min(drain["observed_epoch_ms"],baseline["observed_epoch_ms"])<=300000,
            "actual post-fence drain/stopped readback missing or expired")
    link=baseline.get("active_link")
    require(isinstance(link,dict) and all(link.get(k)==v for k,v in common.items())
            and link.get("deployment_container")==names.host_storage+"/function-packages"
            and baseline.get("run")==run and baseline.get("manifest_sha256")==inventory
            and baseline.get("source_commit")==old["commit"] and baseline.get("scanned_package_sha256")==old["sha256"]
            and SHA.fullmatch(baseline.get("deployed_zip_sha256",""))
            and baseline.get("content_manifest_sha256")==old["content_manifest_sha256"]
            and type(baseline.get("file_count")) is int and baseline["file_count"]==old["file_count"],
            "actual baseline unpacked deployment proof differs")
    before=baseline.get("before_etag_raw");after=baseline.get("after_etag_raw")
    require(verify_active_package_link(link,deployment_id=link.get("deployment_event_id"),
        blob_name=link.get("active_blob_name"),size=baseline.get("deployed_bytes"),etag_raw=before,
        etag_canonical_sha256=link.get("etag_canonical_sha256"),etag_raw_sha256=link.get("etag_raw_sha256"))
        ==baseline.get("active_link_sha256"),"baseline active deployment link pin differs")
    verify_blob_etag(after,before,link["etag_canonical_sha256"],baseline.get("before_etag_raw_sha256"))
    require(sha256(after.encode("ascii")).hexdigest()==baseline.get("after_etag_raw_sha256"),
            "baseline post-read raw ETag pin differs")
    return True


def submit_candidate_once(path,manifest,pin,run,source,authority,authority_pin,receipt,
                          *,submit,token_provider,clock=time.time):
    """One execution-local SCM submission after an independently reviewed gate.

    Caller must also arm independent one-execution protection; a fresh job's
    local receipt is not proof that no previous execution was accepted.
    """
    old,new=checked_manifest(manifest,pin,run,source)
    require(manifest["schema"]=="t43-dual-worker-v2","candidate submission requires protected scanned content manifest v2")
    require(hash_json(authority)==authority_pin and SHA.fullmatch(authority_pin),
            "upgrade authority pin mismatch")
    names=_staging_names(run)
    expected={"run":run,"source":source,"dual_manifest_sha256":pin,
              "old_package_sha256":old["sha256"],"candidate_package_sha256":new["sha256"],
              "worker_resource":f"/subscriptions/9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9/resourceGroups/{names.resource_group}/providers/Microsoft.Web/sites/{names.function_app}"}
    require(all(authority.get(k)==v for k,v in expected.items())
            and all(authority.get(k) is True for k in ("one_execution_approved","old_worker_stopped",
                "queue_drained","durable_drained","private_scm_verified","producer_writes_blocked",
                "replay_dispatch_blocked","independent_cleanup_armed","budget_verified")),
            "exact candidate submission gate not independently verified")
    observed=authority.get("observed_epoch");cutoff=authority.get("cutoff_epoch");cleanup=authority.get("cleanup_epoch")
    def bounded():
        now=clock()
        require(all(type(v) is int for v in (observed,cutoff,cleanup))
                and observed<=now<cutoff-90 and cutoff<=observed+300 and cutoff<=cleanup-120,
                "candidate SCM cutoff or maintenance receipt expired")
    bounded()
    checked_upgrade_evidence(authority,old,expected,observed)
    verify_package(path,manifest,pin,run,source,"candidate")
    bounded()
    require(not receipt.exists() and not receipt.is_symlink() and receipt.parent==path.parent,
            "candidate submission already attempted or receipt path unsafe")
    fd=os.open(receipt,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"w") as out:
        json.dump({"run":run,"candidate_sha256":new["sha256"],"authority_pin":authority_pin,"attempted":True},out)
        out.flush();os.fsync(out.fileno())
    bounded()
    # This helper returns only after its one exact private SCM HTTP 202. No
    # retry, even if response is ambiguous; runtime proof remains independent.
    submit(path,new["sha256"],run,cutoff,token_provider)
    return {"run":run,"candidate_package_sha256":new["sha256"],"scm_accepted":True,
            "runtime_verified":False,"attempted_once":True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_subparsers(dest="mode",required=True)
    pack=modes.add_parser("pack")
    for name in ("run","source"):pack.add_argument(name)
    for name in ("images","baseline","candidate"):pack.add_argument(name,type=Path)
    for name in ("old_scan_sha","new_scan_sha"):pack.add_argument(name)
    for name in ("output","receipt"):pack.add_argument(name,type=Path)
    split=modes.add_parser("split")
    for name in ("wire","manifest"):split.add_argument(name,type=Path)
    for name in ("wire_sha","manifest_pin","run","source"):split.add_argument(name)
    for name in ("images","baseline","candidate"):split.add_argument(name,type=Path)
    verify=modes.add_parser("verify-package")
    for name in ("package","manifest"):verify.add_argument(name,type=Path)
    for name in ("manifest_pin","run","source"):verify.add_argument(name)
    verify.add_argument("role",choices=("baseline","candidate"))
    deploy=modes.add_parser("submit-candidate-once")
    for name in ("package","manifest","authority","receipt"):deploy.add_argument(name,type=Path)
    for name in ("manifest_pin","authority_pin","run","source"):deploy.add_argument(name)
    a=parser.parse_args()
    if a.mode=="pack":
        manifest=packing(a.run,a.source,a.images,a.baseline,a.candidate,a.old_scan_sha,a.new_scan_sha,a.output,a.receipt)
        print("dual-manifest-sha256="+hash_json(manifest))
    elif a.mode=="split":
        unpacking(a.wire,a.wire_sha,json.loads(a.manifest.read_bytes()),a.manifest_pin,a.run,a.source,a.images,a.baseline,a.candidate)
        print("t43-dual-frame-verified")
    elif a.mode=="verify-package":
        item=verify_package(a.package,json.loads(a.manifest.read_bytes()),a.manifest_pin,a.run,a.source,a.role)
        print("t43-package-verified "+package_blob_name(item))
    else:
        from t40_function_package import submit_private_push,managed_identity_token
        result=submit_candidate_once(a.package,json.loads(a.manifest.read_bytes()),a.manifest_pin,
                   a.run,a.source,json.loads(a.authority.read_bytes()),a.authority_pin,a.receipt,
                   submit=submit_private_push,token_provider=managed_identity_token)
        print(json.dumps(result))


if __name__=="__main__":
    main()
