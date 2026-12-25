"""One-shot authenticated T41 private probes from an exact reviewed plan.

No delegated token or response body is persisted. A failed or uncertain request
is never retried; immutable per-check receipts survive later failures.
"""
from hashlib import sha256
import http.client
import json
import math
import os
from pathlib import Path
import re
import ssl
from stat import S_IMODE
import time
from datetime import datetime

import jwt

from .entra_api import EntraAccessTokens, guid
from .t40_smoke import check_target
from .staging_names import names_for

_COLLECTION = "/v1/collections/synthetic-t22"
_SHA = re.compile(r"[a-f0-9]{64}")
_TRACE = re.compile(r"[a-f0-9]{32}")
_RUN = re.compile(r"c41f[a-z0-9]{4,8}")
_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_OPERATIONS = {"answer", "preview", "media", "status", "failure", "replay"}
_ACL_STATES = {"outside", "revoked", "operator"}
_MAX_RESPONSE = 2 * 1024 * 1024
_MAX_REQUEST_SECONDS = 25


def _trace(value):
    return isinstance(value, str) and _TRACE.fullmatch(value) is not None and int(value, 16) != 0


def _sha(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip())


def _check(entry):
    required = {"id", "operation", "source", "acl", "expected_status", "trace"}
    optional = {"citation", "job", "generation", "expected_state", "question",
                "expected_marker", "expected_version", "expected_trace_id"}
    if (not isinstance(entry, dict) or not required <= set(entry)
            or set(entry) - required - optional or entry["operation"] not in _OPERATIONS
            or not isinstance(entry["id"], str) or not _ID.fullmatch(entry["id"])
            or not _sha(entry["source"]) or entry["acl"] not in _ACL_STATES
            or type(entry["expected_status"]) is not int
            or entry["expected_status"] not in {200, 202, 403, 404, 409}
            or entry["trace"] not in {"required", "absent", "optional"}):
        raise ValueError("invalid reviewed T41 batch check")
    op, status, acl = entry["operation"], entry["expected_status"], entry["acl"]
    ok = status in {200, 202}
    if acl in {"outside", "revoked"}:
        if status != 404 or entry["trace"] != "absent" or op == "replay":
            raise ValueError("denied ACL probes must expect 404 and no query trace")
    elif not ok and entry["trace"] != "absent":
        raise ValueError("denied operator probe must have no query trace")
    if status == 202 and op != "replay" or status == 200 and op in {"media", "replay"}:
        raise ValueError("wrong successful operation status")

    allowed = set(required)
    if op == "answer":
        allowed.add("question")
        if not _text(entry.get("question"), 2048):
            raise ValueError("answer requires exact reviewed question")
        if ok:
            allowed.update({"citation", "expected_marker", "expected_version"})
            if (not _sha(entry.get("citation")) or not _text(entry.get("expected_marker"), 256)
                    or not _text(entry.get("expected_version"), 256) or entry["trace"] != "required"):
                raise ValueError("positive answer requires pinned marker, version, citation and trace")
    elif op in {"preview", "media"}:
        allowed.add("citation")
        if not _sha(entry.get("citation")):
            raise ValueError("preview/media requires exact citation")
        if ok:
            allowed.update({"expected_version", "expected_marker"})
            if not _text(entry.get("expected_version"), 256):
                raise ValueError("positive preview requires exact version")
            if "expected_marker" in entry and not _text(entry["expected_marker"], 256):
                raise ValueError("invalid reviewed marker")
    elif op in {"failure", "replay"}:
        allowed.add("job")
        if not _sha(entry.get("job")):
            raise ValueError("failure operation requires exact job")
        if op == "replay" or ok:
            allowed.add("generation")
            if type(entry.get("generation")) is not int or not 0 <= entry["generation"] < 3:
                raise ValueError("failure/replay requires exact generation")
        if ok:
            allowed.update({"expected_state", "expected_trace_id"})
            if entry.get("expected_state") not in {"failed", "pending", "dispatched", "ready"} or not _trace(entry.get("expected_trace_id")):
                raise ValueError("failure/replay requires exact state and journal trace")
            if op == "replay" and entry["expected_state"] == "failed":
                raise ValueError("replay success cannot be failed")
    elif op == "status" and ok:
        allowed.add("expected_state")
        if entry.get("expected_state") not in {"ready", "failed", "revoked", "queued"}:
            raise ValueError("status requires exact expected state")

    if set(entry) - allowed:
        raise ValueError("unreviewed fields for T41 operation")
    if op != "answer" and entry["trace"] == "required":
        raise ValueError("only answer carries query trace header")
    return dict(entry)


def validate_plan(plan):
    if (not isinstance(plan, dict) or set(plan) != {"run", "host", "target", "commit",
                                                   "cutoff_ms", "identity", "checks"}
            or not isinstance(plan["run"], str) or not _RUN.fullmatch(plan["run"])
            or not isinstance(plan["commit"], str) or not re.fullmatch(r"[a-f0-9]{40}", plan["commit"])
            or type(plan["cutoff_ms"]) is not int or plan["cutoff_ms"] <= 0
            or not isinstance(plan["checks"], list) or not 1 <= len(plan["checks"]) <= 32):
        raise ValueError("invalid reviewed T41 batch plan")
    identity = plan["identity"]
    if (not isinstance(identity, dict) or set(identity) != {"tenant", "audience", "client", "oid", "acl"}
            or identity["acl"] not in _ACL_STATES):
        raise ValueError("exact reviewed batch identity required")
    for field in ("tenant", "audience", "client", "oid"):
        guid(identity[field])
    names = names_for(plan["run"])
    name, group = names.app("api"), names.resource_group
    host = plan["host"]
    if (not isinstance(host, str) or not re.fullmatch(
            re.escape(name) + r"\.internal\.[a-z0-9.-]+\.uksouth\.azurecontainerapps\.io", host)):
        raise ValueError("expected exact private staging API")
    check_target(plan["target"], group=group, name=name, host=host, run=plan["run"])
    target_expiry = datetime.fromisoformat(plan["target"]["tags"]["expiresUtc"])
    if plan["cutoff_ms"] > int(target_expiry.timestamp() * 1000):
        raise ValueError("batch cutoff exceeds exact target expiry")
    checks = [_check(row) for row in plan["checks"]]
    if any(row["acl"] != identity["acl"] for row in checks):
        raise ValueError("one exact ACL identity per batch")
    if len({row["id"] for row in checks}) != len(checks):
        raise ValueError("duplicate T41 batch check")
    if len({(row["operation"], row["source"], row.get("citation"), row.get("job"),
             row.get("generation")) for row in checks}) != len(checks):
        raise ValueError("ambiguous duplicate T41 check")
    return {**plan, "identity": dict(identity), "checks": checks}


def load_plan(path, pin):
    path = Path(path)
    if (not _sha(pin) or path.is_symlink() or not path.is_file()
            or not 0 < path.stat().st_size <= 64 * 1024):
        raise ValueError("exact pinned private plan required")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError("private plan differs from reviewed pin")
    return validate_plan(json.loads(raw))


def _request(row):
    root = f"{_COLLECTION}/sources/{row['source']}"
    operation = row["operation"]
    if operation == "answer":
        return "POST", root + "/answer", json.dumps({"question": row["question"]}, separators=(",", ":")).encode()
    if operation in {"preview", "media"}:
        return "GET", root + "/citations/" + row["citation"] + ("/media" if operation == "media" else ""), None
    if operation == "status":
        return "GET", root + "/status", None
    if operation == "failure":
        return "GET", root + "/failures", None
    return "POST", root + "/failures/" + row["job"] + "/replay", json.dumps(
        {"generation": row["generation"]}, separators=(",", ":")).encode()


def _verify_body(row, raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("invalid private response envelope")
    op, status = row["operation"], row["expected_status"]
    if status not in {200, 202}:
        if status == 404:
            allowed = {"not_available"} if op in {"failure", "replay"} else {"source_not_found"}
        elif status == 403 and op == "replay":
            allowed = {"operator_required"}
        elif status == 409 and op == "replay":
            allowed = {"source_changed_or_revoked", "replay_conflict"}
        else:
            allowed = set()
        if set(data) != {"error"} or not isinstance(data["error"], str) or data["error"] not in allowed:
            raise ValueError("unexpected denial envelope")
        return None
    root = f"{_COLLECTION}/sources/{row['source']}"
    if op == "answer":
        expected_url = root + "/citations/" + row["citation"]
        claims = data.get("claims")
        if (set(data) != {"abstained", "claims"} or data["abstained"] is not False
                or not isinstance(claims, list) or not 1 <= len(claims) <= 4
                or not all(isinstance(c, dict) and c.get("citation_url") == expected_url
                           and c.get("version") == row["expected_version"]
                           and isinstance(c.get("quote"), str) and isinstance(c.get("locator"), dict)
                           for c in claims)
                or not any(row["expected_marker"].casefold() in c["quote"].casefold() for c in claims)):
            raise ValueError("answer differs from pinned marker/version/citation")
    elif op == "preview":
        if data.get("version") != row["expected_version"] or not isinstance(data.get("locator"), dict):
            raise ValueError("preview differs from pinned version")
        if "expected_marker" in row:
            if not isinstance(data.get("text"), str) or row["expected_marker"].casefold() not in data["text"].casefold():
                raise ValueError("preview differs from pinned marker")
        elif data.get("media_url") != root + "/citations/" + row["citation"] + "/media":
            raise ValueError("preview requires marker or exact media URL")
    elif op == "status":
        if data != {"source": row["source"], "status": row["expected_state"]}:
            raise ValueError("T41 status differs from reviewed expectation")
    elif op == "failure":
        values = data.get("failures")
        if not isinstance(values, list) or data.get("can_replay") is not True:
            raise ValueError("unexpected failure inspection response")
        matches = [v for v in values if isinstance(v, dict) and v.get("job_id") == row["job"]]
        if (len(matches) != 1 or matches[0].get("generation") != row["generation"]
                or matches[0].get("phase") != row["expected_state"]
                or matches[0].get("trace_id") != row["expected_trace_id"]):
            raise ValueError("failure row differs from pinned job/generation/trace")
        return row["expected_trace_id"]
    elif op == "replay":
        if data != {"job_id": row["job"], "generation": row["generation"] + 1,
                    "state": row["expected_state"], "trace_id": row["expected_trace_id"]}:
            raise ValueError("replay differs from pinned job/generation/trace")
        return row["expected_trace_id"]
    return None


def _write_once(path, value):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream, separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())


def _wall_ms():
    return time.time_ns() // 1_000_000


def execute(plan, token, *, directory, clock_ms=_wall_ms, monotonic=time.monotonic,
            connection=http.client.HTTPSConnection, select_key=None):
    """Execute each reviewed probe once; stop on any uncertain result or deadline."""
    plan = validate_plan(plan)
    first_wall, first_mono = clock_ms(), monotonic()
    if type(first_wall) is not int or first_wall >= plan["cutoff_ms"]:
        raise ValueError("current reviewed window required")
    absolute_deadline = first_mono + (plan["cutoff_ms"] - first_wall) / 1000

    def require_time(deadline=absolute_deadline):
        now = clock_ms()
        seconds = min((plan["cutoff_ms"] - now) / 1000, deadline - monotonic())
        if seconds <= 0:
            raise TimeoutError("T41 batch cutoff passed")
        return min(_MAX_REQUEST_SECONDS, seconds)

    identity = plan["identity"]
    reader = EntraAccessTokens(identity["tenant"], identity["audience"], [identity["client"]], select_key=select_key)
    if not isinstance(token, str):
        raise ValueError("delegated token required")
    header = "Bearer " + token
    person = reader.authenticate(header)
    if (person.tenant_id, person.object_id) != (identity["tenant"], identity["oid"]):
        raise ValueError("wrong reviewed ACL identity")
    if any(row["operation"] == "replay" for row in plan["checks"]):
        writer = EntraAccessTokens(identity["tenant"], identity["audience"], [identity["client"]],
                                   scope="Sources.Write", select_key=reader.select_key)
        if writer.authenticate(header) != person:
            raise ValueError("wrong reviewed replay identity")
    # Read exp only after the exact same token has passed signature and claim validation.
    expires_ms = jwt.decode(token, options={"verify_signature": False})["exp"] * 1000
    if type(expires_ms) not in {int, float} or not math.isfinite(expires_ms):
        raise ValueError("invalid delegated expiry")

    def remaining(deadline=absolute_deadline):
        seconds = min(require_time(deadline), (expires_ms - clock_ms()) / 1000)
        if seconds <= 0:
            raise TimeoutError("delegated token expired")
        return seconds

    remaining()
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir() or S_IMODE(directory.stat().st_mode) & 0o077:
        raise ValueError("owner-only receipt directory required")
    prefix = plan["run"] + ".t41-batch"
    plan_digest = sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    _write_once(directory / (prefix + ".attempted"), {"commit": plan["commit"], "plan_sha256": plan_digest,
                "acl": identity["acl"], "check_count": len(plan["checks"])})
    observations = []
    complete = False
    try:
        for row in plan["checks"]:
            remaining()
            method, path, payload = _request(row)
            deadline = min(absolute_deadline, monotonic() + _MAX_REQUEST_SECONDS)
            start = clock_ms()
            obs = {"id": row["id"], "operation": row["operation"], "source": row["source"],
                   "acl": row["acl"], "status": None, "trace_id": None, "journal_trace_id": None,
                   "start_utc_ms": start, "end_utc_ms": None, "verified": False}
            _write_once(directory / (prefix + "." + row["id"] + ".attempted"), {**obs, "method": method, "path": path})
            conn = None
            try:
                headers = {"Authorization": header, "Accept": "application/json"}
                if payload is not None:
                    headers["Content-Type"] = "application/json"
                conn = connection(plan["host"], timeout=remaining(deadline), context=ssl.create_default_context())

                def refresh_timeout(response=None):
                    left = remaining(deadline)
                    sock = getattr(conn, "sock", None)
                    if sock is None and response is not None:
                        sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
                    if sock is not None:
                        sock.settimeout(left)
                    return left

                refresh_timeout()
                conn.request(method, path, body=payload, headers=headers)
                refresh_timeout()
                response = conn.getresponse()
                if type(response.status) is not int or not 100 <= response.status <= 599:
                    raise ValueError("invalid private response status")
                obs["status"] = response.status
                traces = [value for name, value in response.getheaders()
                          if name.casefold() == "x-foundry-query-trace"]
                if len(traces) > 1 or (traces and not _trace(traces[0])):
                    raise ValueError("invalid T41 query trace")
                obs["trace_id"] = traces[0] if traces else None
                if response.status != row["expected_status"]:
                    raise ValueError("T41 batch response differs from reviewed status")
                if row["trace"] == "required" and obs["trace_id"] is None:
                    raise ValueError("required T41 query trace missing")
                if row["trace"] == "absent" and obs["trace_id"] is not None:
                    raise ValueError("denied T41 probe unexpectedly created a query trace")
                # Read bounded chunks, with fresh absolute remaining time for every socket read.
                raw = bytearray()
                read = getattr(response, "read1", response.read)
                while True:
                    refresh_timeout(response)
                    part = read(min(65536, _MAX_RESPONSE + 1 - len(raw)))
                    raw += part
                    if len(raw) > _MAX_RESPONSE:
                        raise ValueError("oversized T41 response")
                    if not part:
                        break
                remaining(deadline)
                obs["journal_trace_id"] = _verify_body(row, raw)
                remaining(deadline)
                obs["verified"] = True
            finally:
                # Preserve the observed check even if a transport close itself fails.
                try:
                    if conn is not None:
                        conn.close()
                finally:
                    obs["end_utc_ms"] = clock_ms()
                    observations.append(obs)
                    _write_once(directory / (prefix + "." + row["id"] + ".json"), obs)
        complete = True
    finally:
        receipt = {"kind": "t41-private-batch-observations", "run": plan["run"], "commit": plan["commit"],
                   "plan_sha256": plan_digest, "acl": identity["acl"], "complete": complete,
                   "checks": observations}
        _write_once(directory / (prefix + ".json"), receipt)
    return receipt


def main():
    import argparse
    import getpass
    import sys
    import warnings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--plan-pin", required=True)
    parser.add_argument("--receipt-dir", type=Path, required=True)
    parser.add_argument("--execute-reviewed", action="store_true")
    args = parser.parse_args()
    if not args.execute_reviewed or not sys.stdin.isatty():
        parser.error("reviewed execution and secure interactive terminal required")
    plan = load_plan(args.plan, args.plan_pin)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        token = getpass.getpass("Delegated synthetic probe token (not saved): ")
    receipt = execute(plan, token, directory=args.receipt_dir)
    print(json.dumps({"kind": receipt["kind"], "checks": len(receipt["checks"])}))


if __name__ == "__main__":
    main()
