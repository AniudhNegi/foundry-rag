"""One-shot private T41 access and recovery probes from a pinned plan.

The runner accepts one delegated token through getpass, keeps it in memory,
derives every route from reviewed source/job identifiers, and never retries a
request. Receipts contain statuses and correlation IDs, never tokens or bodies.
"""
from hashlib import sha256
import http.client
import json
from pathlib import Path
import re
import ssl

from .t40_smoke import check_target

_COLLECTION = "/v1/collections/synthetic-t22"
_SHA = re.compile(r"[a-f0-9]{64}")
_TRACE = re.compile(r"[a-f0-9]{32}")
_RUN = re.compile(r"c41f[a-z0-9]{4,8}")
_OPERATIONS = {"answer", "preview", "status", "failure", "replay"}
_ACL_STATES = {"outside", "revoked", "operator"}


def _check(entry):
    required = {"id", "operation", "source", "acl", "expected_status", "trace"}
    optional = {"citation", "job", "generation", "expected_state"}
    if (not isinstance(entry, dict) or not required <= set(entry)
            or set(entry) - required - optional or entry["operation"] not in _OPERATIONS
            or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", entry["id"])
            or not _SHA.fullmatch(entry["source"]) or entry["acl"] not in _ACL_STATES
            or type(entry["expected_status"]) is not int
            or entry["expected_status"] not in {200, 202, 403, 404, 409}
            or entry["trace"] not in {"required", "absent", "optional"}):
        raise ValueError("invalid reviewed T41 batch check")
    operation = entry["operation"]
    if operation == "preview":
        if not _SHA.fullmatch(entry.get("citation", "")):
            raise ValueError("preview requires exact citation")
    elif "citation" in entry:
        raise ValueError("citation only belongs to preview")
    if operation in {"failure", "replay"}:
        if not _SHA.fullmatch(entry.get("job", "")):
            raise ValueError("failure operation requires exact job")
    elif "job" in entry:
        raise ValueError("job only belongs to failure operations")
    if operation == "replay":
        if type(entry.get("generation")) is not int or not 0 <= entry["generation"] < 3:
            raise ValueError("replay requires exact generation")
    elif "generation" in entry:
        raise ValueError("generation only belongs to replay")
    state = entry.get("expected_state")
    if state is not None and (operation not in {"status", "failure"}
                              or state not in {"ready", "failed", "revoked", "queued"}):
        raise ValueError("invalid expected state")
    if entry["acl"] in {"outside", "revoked"} and entry["expected_status"] != 404:
        raise ValueError("denied ACL probes must expect 404")
    return dict(entry)


def validate_plan(plan):
    if (not isinstance(plan, dict) or set(plan) != {"run", "host", "target", "commit",
                                                  "cutoff_ms", "checks"}
            or not _RUN.fullmatch(plan["run"]) or not re.fullmatch(r"[a-f0-9]{40}", plan["commit"])
            or type(plan["cutoff_ms"]) is not int or plan["cutoff_ms"] <= 0
            or not isinstance(plan["checks"], list) or not 1 <= len(plan["checks"]) <= 32):
        raise ValueError("invalid reviewed T41 batch plan")
    name, group = f"fdrt40-{plan['run']}-api", f"fdrt40-{plan['run']}-proof"
    host = plan["host"]
    if (not isinstance(host, str) or not re.fullmatch(
            re.escape(name) + r"\.internal\.[a-z0-9.-]+\.uksouth\.azurecontainerapps\.io", host)):
        raise ValueError("expected exact private staging API")
    check_target(plan["target"], group=group, name=name, host=host, run=plan["run"])
    checks = [_check(row) for row in plan["checks"]]
    if len({row["id"] for row in checks}) != len(checks):
        raise ValueError("duplicate T41 batch check")
    return {**plan, "checks": checks}


def load_plan(path, pin):
    path = Path(path)
    if (not isinstance(pin, str) or not _SHA.fullmatch(pin) or path.is_symlink()
            or not path.is_file() or not 0 < path.stat().st_size <= 64 * 1024):
        raise ValueError("exact pinned private plan required")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError("private plan differs from reviewed pin")
    return validate_plan(json.loads(raw))


def _request(row):
    root = f"{_COLLECTION}/sources/{row['source']}"
    operation = row["operation"]
    if operation == "answer":
        return "POST", root + "/answer", b'{"question":"Return the cited synthetic marker."}'
    if operation == "preview":
        return "GET", root + "/citations/" + row["citation"], None
    if operation == "status":
        return "GET", root + "/status", None
    path = root + "/failures/" + row["job"]
    if operation == "failure":
        return "GET", path, None
    return "POST", path + "/replay", json.dumps({"generation": row["generation"]},
                                                  separators=(",", ":")).encode()


def execute(plan, token, *, directory, now_ms, connection=http.client.HTTPSConnection):
    """Execute each approved probe once and write a body-free private receipt."""
    import os
    from stat import S_IMODE

    plan = validate_plan(plan)
    if (not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,22000}", token)
            or type(now_ms) is not int or now_ms >= plan["cutoff_ms"]):
        raise ValueError("valid token and current reviewed window required")
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir() or S_IMODE(directory.stat().st_mode) & 0o077:
        raise ValueError("owner-only receipt directory required")
    attempted = directory / (plan["run"] + ".t41-batch.attempted")
    descriptor = os.open(attempted, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(plan["commit"].encode("ascii"))
        stream.flush()
        os.fsync(stream.fileno())
    observations = []
    for row in plan["checks"]:
        method, path, payload = _request(row)
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        conn = connection(plan["host"], timeout=25, context=ssl.create_default_context())
        try:
            conn.request(method, path, body=payload, headers=headers)
            response = conn.getresponse()
            raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024 or response.status != row["expected_status"]:
                raise ValueError("T41 batch response differs from reviewed status")
            traces = [value for name, value in response.getheaders()
                      if name.casefold() == "x-foundry-query-trace"]
            if len(traces) > 1 or (traces and (not _TRACE.fullmatch(traces[0]) or not int(traces[0], 16))):
                raise ValueError("invalid T41 query trace")
            trace = traces[0] if traces else None
            if row["trace"] == "required" and trace is None:
                raise ValueError("required T41 query trace missing")
            if row["trace"] == "absent" and trace is not None:
                raise ValueError("denied T41 probe unexpectedly created a query trace")
            if row.get("expected_state") is not None:
                data = json.loads(raw)
                if data.get("status") != row["expected_state"]:
                    raise ValueError("T41 state differs from reviewed expectation")
            observations.append({"id": row["id"], "operation": row["operation"],
                                 "source": row["source"], "acl": row["acl"],
                                 "status": response.status, "trace_id": trace})
        finally:
            conn.close()
    receipt = {"kind": "t41-private-batch-observations", "run": plan["run"],
               "commit": plan["commit"], "checks": observations}
    output = directory / (plan["run"] + ".t41-batch.json")
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(receipt, stream, separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())
    return receipt


def main():
    import argparse
    from datetime import datetime, timezone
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
    receipt = execute(plan, token, directory=args.receipt_dir,
                      now_ms=int(datetime.now(timezone.utc).timestamp() * 1000))
    print(json.dumps({"kind": receipt["kind"], "checks": len(receipt["checks"])}))


if __name__ == "__main__":
    main()
