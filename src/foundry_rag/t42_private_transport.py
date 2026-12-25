"""Direct HTTPS transport for the exact disposable private combined T42 API.

Run inside the already-approved private network. No ARM socket per request,
redirects, general proxy, external host, token printing or automatic retries.
"""
from hashlib import sha256
import http.client
import json
import re
import ssl
from pathlib import Path
from threading import Lock

from .t40_smoke import check_target
from .staging_names import names_for
from .private_formats import validate_body

_SHA = re.compile(r"[a-f0-9]{64}")
_COLLECTION = "/v1/collections/synthetic-t22"
_MEDIA = {"pdf": ("pdf", "application/pdf"), "text": ("txt", "text/plain"),
          "image": ("png", "image/png"), "audio": ("wav", "audio/wav"), "video": ("mp4", "video/mp4")}


# Canonical bytes of the deterministic 15 PDF + 15 text candidate manifest
# produced by t42_fixture_candidates. It is a profile pin, not evidence of
# owner approval: the actual manifest must independently be approved and
# SHA-pinned, with all normal_size_reviewed flags true.
_FIVE_LOAD_CANDIDATE_PIN = "d75915e3d0326a9f7c96d2e85bae400a32f26eea8880d7aee360da7d0c910b84"


def guard_current_load_profile(run, fixtures):
    """Reject non-current or non-generated load fixtures before credentials/I/O."""
    if not isinstance(run, str):
        raise ValueError("valid run identity required")
    if not run.startswith("c41f"):
        return  # historical/generic six-input path stays unchanged
    if not re.fullmatch(r"c41f[a-z0-9]{4,8}", run):
        raise ValueError("expected current five-profile run identity")
    rows = []
    for item, _ in fixtures:
        if (not isinstance(item, dict) or set(item) != {
                "file", "sha256", "modality", "bytes", "media_ms", "normal_size_reviewed"}
                or item["modality"] not in {"pdf", "text"}
                or item["normal_size_reviewed"] is not True or item["media_ms"] is not None
                or not isinstance(item["file"], str)):
            raise ValueError("current T42 load requires only reviewed synthetic PDF/text fixtures")
        # The generated candidate pin records review=false. Verify its exact
        # rows after normalization; the original approved flags remain intact.
        rows.append({**item, "normal_size_reviewed": False})
    if len(rows) != 30:
        raise ValueError("current T42 requires exact 30 generated PDF/text fixtures")
    canonical = json.dumps(sorted(rows, key=lambda row: row["file"]), sort_keys=True, indent=2).encode()
    if sha256(canonical).hexdigest() != _FIVE_LOAD_CANDIDATE_PIN:
        raise ValueError("current T42 load differs from the canonical generated PDF/text profile")


class PrivateTransport:
    def __init__(self, *, run, host, target, token, fixtures, cases, connection=http.client.HTTPSConnection):
        if not re.fullmatch(r"c41[a-z0-9]{5,9}", run):
            raise ValueError("expected exact bounded combined run")
        fixtures = tuple(fixtures)
        guard_current_load_profile(run, fixtures)
        names = names_for(run)
        name, group = names.app("api"), names.resource_group
        if not re.fullmatch(re.escape(name) + r"\.internal\.[a-z0-9.-]+\.uksouth\.azurecontainerapps\.io", host):
            raise ValueError("expected exact private staging API")
        check_target(target, group=group, name=name, host=host, run=run)
        if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,22000}", token):
            raise ValueError("bearer token required")
        self._token, self._host, self._connection = token, host, connection
        self._fixtures = {item["sha256"]: (dict(item), path) for item, path in fixtures}
        if len(self._fixtures) != 30:
            raise ValueError("exact 30 separately reviewed fixture digests required")
        self._cases = set()
        for case in cases:
            if (not isinstance(case, tuple) or len(case) != 4 or not _SHA.fullmatch(case[0])
                    or any(not isinstance(v, str) or not 1 <= len(v) <= 2048 for v in case[1:])):
                raise ValueError("exact source, question, answer marker and citation version required")
            self._cases.add(case)
        if not self._cases:
            raise ValueError("at least one pinned query case required")
        self._attempted, self._sources = set(), set()
        self._lock = Lock()

    def _call(self, verb, path, timeout, *, payload=None, kind=None, query_trace=False):
        if not 0 < timeout <= 25:
            raise ValueError("bounded request timeout required")
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        if kind:
            headers["Content-Type"] = kind
        conn = self._connection(self._host, timeout=timeout, context=ssl.create_default_context())
        try:
            conn.request(verb, path, body=payload, headers=headers)
            response = conn.getresponse()
            if response.status not in {200, 201}:
                raise OSError("private API did not return success")
            data = response.read(2 * 1024 * 1024 + 1)
            if len(data) > 2 * 1024 * 1024:
                raise ValueError("response exceeds bound")
            row = json.loads(data)
            if query_trace:
                headers = [value for name, value in response.getheaders()
                           if name.casefold() == "x-foundry-query-trace"]
                if (response.status != 200 or len(headers) != 1
                        or not re.fullmatch(r"[a-f0-9]{32}", headers[0]) or not int(headers[0], 16)):
                    raise ValueError("missing or invalid root query correlation receipt")
                return row, headers[0]
            return row
        finally:
            conn.close()

    def upload(self, item, path, timeout):
        pin = item["sha256"]
        if self._fixtures.get(pin) != (item, path):
            raise ValueError("fixture differs from reviewed scope")
        with self._lock:
            if pin in self._attempted:
                raise ValueError("fixture already attempted")
            self._attempted.add(pin)
        if Path(path).is_symlink() or Path(path).stat().st_size != item["bytes"]:
            raise ValueError("file changed after review")
        raw = Path(path).read_bytes()
        if sha256(raw).hexdigest() != pin:
            raise ValueError("bytes changed after review")
        extension, kind = _MEDIA[item["modality"]]
        validate_body(extension, raw)
        row = self._call("POST", _COLLECTION + "/uploads", timeout, payload=raw, kind=kind)
        source = row.get("source")
        if not isinstance(source, str) or not _SHA.fullmatch(source):
            raise ValueError("invalid upload receipt")
        with self._lock:
            if source in self._sources:
                raise ValueError("duplicate source")
            self._sources.add(source)
        return source

    def status(self, source, timeout):
        if source not in self._sources:
            raise ValueError("unapproved status source")
        row = self._call("GET", f"{_COLLECTION}/sources/{source}/status", timeout)
        if row.get("source") != source:
            raise ValueError("source receipt mismatch")
        state = row.get("status")
        if state not in {"ready", "failed", "revoked", "queued", "extracting", "chunking", "embedding", "indexing"}:
            raise ValueError("unexpected job status")
        return "ready" if state == "ready" else "error" if state in {"failed", "revoked"} else "pending"

    def query(self, case, timeout):
        if case not in self._cases:
            raise ValueError("unapproved query case")
        source, question, marker, version = case
        root = f"{_COLLECTION}/sources/{source}"
        payload = json.dumps({"question": question}).encode()
        row, trace = self._call("POST", root + "/answer", timeout, payload=payload,
                                kind="application/json", query_trace=True)
        receipt = {"outcome": "error", "trace_id": trace}
        if row.get("abstained") is not False or not isinstance(row.get("claims"), list):
            return receipt
        prefix = root + "/citations/"
        for claim in row["claims"]:
            url = claim.get("citation_url", "")
            if (claim.get("version") != version or not url.startswith(prefix)
                    or not _SHA.fullmatch(url[len(prefix):])):
                return receipt
        if any(marker in c.get("quote", "") for c in row["claims"]):
            receipt["outcome"] = "ok"
        return receipt


def load_pinned_json(path, pin, *, limit):
    """Read exact pre-review JSON bytes; reject symlinks and oversized inputs."""
    path = Path(path)
    if (not isinstance(pin, str) or not _SHA.fullmatch(pin) or path.is_symlink()
            or not path.is_file() or not 0 < path.stat().st_size <= limit):
        raise ValueError("exact pinned private JSON required")
    raw = path.read_bytes()
    if len(raw) > limit or sha256(raw).hexdigest() != pin:
        raise ValueError("JSON differs from reviewed pin")
    return json.loads(raw)


def execute_reviewed(plan, fixtures, token, *, execute, directory, now=None, clock=None,
                     connection=http.client.HTTPSConnection):
    """One attempt per approved private plan; write only numeric client evidence.

    This cannot sign off server telemetry, normal-size approval, readiness or
    spending. The independent cleanup gate is external and must already exist.
    """
    from datetime import datetime
    import os
    from stat import S_IMODE
    import time
    from .t42_workload import run_ingestions, run_queries

    clock = clock or time.time
    now = clock() if now is None else now
    if (execute is not True or set(plan) != {"run", "host", "target", "fixture_pin", "cases",
                                           "start_not_before_ms", "deadline_ms", "commit", "ready_pin"}
            or not re.fullmatch(r"[a-f0-9]{40}", plan["commit"])
            or not _SHA.fullmatch(plan["ready_pin"]) or not _SHA.fullmatch(plan["fixture_pin"])
            or type(plan["start_not_before_ms"]) is not int or type(plan["deadline_ms"]) is not int
            or not plan["start_not_before_ms"] <= now * 1000 < plan["deadline_ms"]
            or not 0 < plan["deadline_ms"] - plan["start_not_before_ms"] <= 5.75 * 3600 * 1000):
        raise ValueError("exact approved run with bounded readiness and cutoff required")
    expiry = datetime.fromisoformat(plan["target"]["tags"]["expiresUtc"]).timestamp()
    deadline = plan["deadline_ms"] / 1000
    # The current five-input acceptance plan reserves ten extra minutes for
    # the independently armed teardown. Historical c41 profiles retain 90.
    run = plan["run"]
    if not isinstance(run, str):
        raise ValueError("valid run identity required")
    cleanup_minutes = 100 if run.startswith("c41f") else 90
    if deadline > expiry - cleanup_minutes * 60:
        raise ValueError(f"cutoff must preserve {cleanup_minutes}-minute cleanup margin")
    path = Path(directory)
    if path.is_symlink() or not path.is_dir() or S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("owner-only receipts directory required")
    cases = [tuple(row) for row in plan["cases"]]
    transport = PrivateTransport(run=plan["run"], host=plan["host"], target=plan["target"],
                                 token=token, fixtures=fixtures, cases=cases, connection=connection)
    # Exclusive durable attempted marker prevents rerunning a partially completed campaign.
    marker = path / (plan["run"] + ".t42.attempted")
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(plan["commit"].encode("ascii"))
        stream.flush()
        os.fsync(stream.fileno())
    started_ms = int(clock() * 1000)
    queries = run_queries(transport.query, cases, deadline=deadline, clock=clock)
    ingestions = []
    if len(queries) == 304 and all(q["outcome"] == "ok" for q in queries) and clock() < deadline:
        ingestions = run_ingestions(fixtures, transport.upload, transport.status, deadline=deadline, clock=clock)
    receipt = {"kind": "client-observations-only", "run": plan["run"], "commit": plan["commit"],
               "start_ms": started_ms, "end_ms": int(clock() * 1000), "queries": queries,
               "ingestions": ingestions}
    fd = os.open(path / (plan["run"] + ".t42.client.json"),
                 os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(receipt, stream, separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())
    return receipt


def main():
    import argparse
    import getpass
    import sys
    import warnings
    from .t42_workload import reviewed_fixtures

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--plan-pin", required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--receipt-dir", type=Path, required=True)
    parser.add_argument("--execute-reviewed", action="store_true")
    args = parser.parse_args()
    if not args.execute_reviewed or not sys.stdin.isatty():
        parser.error("reviewed execution and secure interactive terminal required")
    plan = load_pinned_json(args.plan, args.plan_pin, limit=64 * 1024)
    rows = load_pinned_json(args.fixtures / "manifest.json", plan["fixture_pin"], limit=64 * 1024)
    fixtures = reviewed_fixtures(args.fixtures, rows)
    guard_current_load_profile(plan["run"], fixtures)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        token = getpass.getpass("Delegated synthetic operator bearer token (not saved): ")
    receipt = execute_reviewed(plan, fixtures, token, execute=True, directory=args.receipt_dir)
    print(json.dumps({"kind": receipt["kind"], "queries": len(receipt["queries"]),
                      "ingestions": len(receipt["ingestions"])}))


if __name__ == "__main__":
    main()
