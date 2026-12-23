"""Distinct signed-in outside-user private synthetic source denial probe.

No token acquisition or external calls. The injected transport must bind the
exact private endpoint and use verified HTTPS without redirects or retry.
A 401, fabricated subject, or anonymous request is not outside-user evidence.
"""
from hashlib import sha256
import json
import re
from time import monotonic

from .entra_api import EntraAccessTokens
from .recovery.staging_recovery import RecoveryError, Scope


def run_outside_probe(scope:Scope,*,expected_group,manifest_sha256,source_id,citation_id,
                      source_version,preview_sha256,question,authenticator,
                      owner_bearer,outside_bearer,owner_subject,outside_subject,
                      request,gate,grant_readback,deadline,clock=monotonic):
    scope.check(expected_group)
    if (not scope.run_id.startswith("c41") or not all(isinstance(i,str) and re.fullmatch(r"[a-f0-9]{64}",i)
            for i in (manifest_sha256,source_id,citation_id,preview_sha256))
            or not isinstance(source_version,str) or not 1<=len(source_version)<=128
            or not isinstance(question,str) or not 1<=len(question)<=256
            or not isinstance(authenticator,EntraAccessTokens)):
        raise RecoveryError("exact outside fixture/authenticator pins required")
    start=clock()
    def bound():
        remaining=deadline-clock()
        if remaining<=0:
            raise RecoveryError("outside probe cutoff reached")
        return min(10,remaining)
    def check_grants():
        bound()
        ev=gate(scope,manifest_sha256)
        if (ev.get("run")!=scope.run_id or ev.get("manifest_sha256")!=manifest_sha256
                or ev.get("private_target_verified") is not True or ev.get("cleanup_armed") is not True
                or ev.get("fixture_only_approved") is not True):
            raise RecoveryError("outside proof is not bound to private approved target")
        row=grant_readback(scope,source_id,owner_subject,outside_subject)
        if (row.get("owner_currently_authorized") is not True or row.get("outside_grant_absent") is not True
                or not isinstance(row.get("acl_sha256"),str)
                or not re.fullmatch(r"[a-f0-9]{64}",row["acl_sha256"])):
            raise RecoveryError("current fixture grant evidence missing")
        return row["acl_sha256"]
    bound()
    owner=authenticator.authenticate(owner_bearer)
    outside=authenticator.authenticate(outside_bearer)
    if (owner.tenant_id!=outside.tenant_id or owner.object_id!=owner_subject
            or outside.object_id!=outside_subject or owner.object_id==outside.object_id):
        raise RecoveryError("distinct authenticated outside principal required")
    acl=check_grants()
    base=f"/v1/collections/synthetic-t22/sources/{source_id}"
    preview=f"{base}/citations/{citation_id}"
    calls=[]
    def call(method,path,bearer,body=None):
        if check_grants()!=acl:
            raise RecoveryError("fixture grants changed during probe")
        timeout=bound()
        headers={"Authorization":bearer}
        if body is not None:
            headers["Content-Type"]="application/json"
        code,received,raw=request(scope,method,path,headers,body,timeout)
        calls.append((method,path,code))
        # Never emit returned bodies. Reject unexpected large/malformed
        # responses and any transport that reports a redirect.
        if type(code) is not int or not isinstance(raw,bytes) or len(raw)>65536:
            raise RecoveryError("invalid or oversized API response")
        try:
            row=json.loads(raw)
        except (ValueError,UnicodeError):
            raise RecoveryError("malformed API response") from None
        hdr={k.lower():v for k,v in received.items()}
        if not isinstance(row,dict) or hdr.get("location"):
            raise RecoveryError("unexpected redirected API response")
        return code,row,hdr
    # Owner control uses only existing Ready status and pinned preview; no
    # extra owner generation. It establishes the resource exists in this run.
    code,payload,_=call("GET",base+"/status",owner_bearer)
    if code!=200 or payload!={"source":source_id,"status":"ready"}:
        raise RecoveryError("authenticated owner status control failed")
    code,payload,_=call("GET",preview,owner_bearer)
    if (code!=200 or payload.get("version")!=source_version
            or not isinstance(payload.get("text"),str)
            or sha256(payload["text"].encode()).hexdigest()!=preview_sha256):
        raise RecoveryError("authenticated owner pinned preview control failed")
    for method,path,body in (("GET",base+"/status",None),
                             ("POST",base+"/answer",json.dumps({"question":question}).encode()),
                             ("GET",preview,None)):
        code,payload,hdr=call(method,path,outside_bearer,body)
        if (code!=404 or payload!={"error":"source_not_found"}
                or "x-foundry-query-trace" in hdr or "www-authenticate" in hdr):
            raise RecoveryError("distinct signed-in outside user was not denied before query")
    if check_grants()!=acl:
        raise RecoveryError("current grants changed after outside probe")
    bound()
    return {"run":scope.run_id,"manifest_sha256":manifest_sha256,
            "owner_subject_sha256":sha256(owner.object_id.encode()).hexdigest(),
            "outside_subject_sha256":sha256(outside.object_id.encode()).hexdigest(),
            "owner_status_http":200,"owner_preview_http":200,
            "outside_status_http":404,"outside_answer_http":404,"outside_preview_http":404,
            "distinct_authenticated_subject":True,"outside_query_trace_absent":True,
            "acl_sha256":acl,"elapsed_ms":int((clock()-start)*1000),
            "staging_validated":False,"requires_live_transport_and_telemetry":True}
