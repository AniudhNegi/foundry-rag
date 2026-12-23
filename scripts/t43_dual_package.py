"""Exact five-profile two-worker package frame; no Azure entrypoint.

Pack/unpack the approved private Relay wire as OCI bytes, old ZIP, new ZIP.
The independent manifest pin must come from the reviewed protected sender.
No blob write, SCM call or claim of deployment follows from a local frame.
"""
import argparse
import ast
from hashlib import sha256, file_digest
import json
from pathlib import Path
import re
import tempfile
import time
import os
from zipfile import ZipFile

MAX_ZIP = 32 * 1024 * 1024
MAX_WIRE = 512 * 1024 * 1024
BLOCK = 1024 * 1024
RUN = re.compile(r"c41f[a-z0-9]{4,8}")
SHA = re.compile(r"[a-f0-9]{64}")
COMMIT = re.compile(r"[a-f0-9]{40}")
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


def inspected_package(path,commit,scan_sha):
    require(isinstance(commit,str) and COMMIT.fullmatch(commit)
            and isinstance(scan_sha,str) and SHA.fullmatch(scan_sha),"invalid package source/scan pin")
    require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=MAX_ZIP,
            "invalid reviewed worker package size")
    checksum=digest(path); length=path.stat().st_size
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
    return {"commit":commit,"bytes":length,"sha256":checksum,"scan_sha256":scan_sha,
            "queue_contract":hash_json({"worker":worker,"bindings":bindings}),
            "host_contract":hash_json(host),"worker_behavior":behavior}


def checked_manifest(manifest,pin,run,source):
    require(isinstance(pin,str) and SHA.fullmatch(pin) and hash_json(manifest)==pin,
            "reviewed dual-package manifest pin mismatch")
    require(isinstance(run,str) and RUN.fullmatch(run) and COMMIT.fullmatch(source)
            and set(manifest)=={"schema","run","source","images","baseline","candidate"}
            and manifest["schema"]=="t43-dual-worker-v1" and manifest["run"]==run
            and manifest["source"]==source,"wrong five-profile manifest")
    images=manifest["images"]
    require(set(images)=={"bytes","sha256"} and type(images["bytes"]) is int
            and images["bytes"]>0 and SHA.fullmatch(images["sha256"]),"invalid image wire pin")
    old,new=manifest["baseline"],manifest["candidate"]
    for item in (old,new):
        require(set(item)=={"commit","bytes","sha256","scan_sha256","queue_contract","host_contract","worker_behavior"}
                and COMMIT.fullmatch(item["commit"]) and type(item["bytes"]) is int and 0<item["bytes"]<=MAX_ZIP
                and all(SHA.fullmatch(item[k]) for k in ("sha256","scan_sha256","queue_contract","host_contract"))
                and set(item["worker_behavior"])==set(BEHAVIOR)
                and all(SHA.fullmatch(v) for v in item["worker_behavior"].values()),"invalid exact worker package pin")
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
    manifest={"schema":"t43-dual-worker-v1","run":run,"source":source,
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
        require(inspected_package(paths[1],old["commit"],old["scan_sha256"])==old
                and inspected_package(paths[2],new["commit"],new["scan_sha256"])==new,
                "worker ZIP/source/contract readback differs")
        # Expose outputs only after every exact pin and compatibility check.
        for path,target in zip(paths,targets):
            path.rename(target)


def verify_package(path,manifest,pin,run,source,role):
    old,new=checked_manifest(manifest,pin,run,source)
    require(role in ("baseline","candidate"),"unknown package role")
    expected=old if role=="baseline" else new
    require(inspected_package(path,expected["commit"],expected["scan_sha256"])==expected,
            "private package readback differs from reviewed pin")
    return expected


def package_blob_name(item):
    require(SHA.fullmatch(item["sha256"]),"invalid package blob pin")
    return "upgrade-"+item["sha256"]+".zip"


def submit_candidate_once(path,manifest,pin,run,source,authority,authority_pin,receipt,
                          *,submit,token_provider,clock=time.time):
    """One execution-local SCM submission after an independently reviewed gate.

    Caller must also arm independent one-execution protection; a fresh job's
    local receipt is not proof that no previous execution was accepted.
    """
    old,new=checked_manifest(manifest,pin,run,source)
    require(hash_json(authority)==authority_pin and SHA.fullmatch(authority_pin),
            "upgrade authority pin mismatch")
    expected={"run":run,"source":source,"dual_manifest_sha256":pin,
              "old_package_sha256":old["sha256"],"candidate_package_sha256":new["sha256"],
              "worker_resource":f"/subscriptions/9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9/resourceGroups/fdrt40-{run}-proof/providers/Microsoft.Web/sites/fdrt40-{run}-fn"}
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
