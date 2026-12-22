"""Validate a compact operator-collected T41 live acceptance receipt.

Authenticity of the Azure/GitHub readbacks must be checked by the operator.
This validator does not call a provider, simulate success or sign off production.
"""
import re

from foundry_rag.contracts import digest

HEX = re.compile(r"[a-f0-9]{64}")
TRACE = re.compile(r"[a-f0-9]{32}")
MODALITIES = {"pdf", "text", "code", "image", "audio", "video"}
MARKERS = {"pdf": "1.29", "text": "cobalt 42", "code": "417",
           "image": "orchid 73", "audio": "copper lantern", "video": "amber 61"}
FORMAT = {"pdf":"pdf", "text":"txt", "image":"png", "audio":"wav", "video":"mp4"}
FAULTS = {
    "worker_interruption": {"same_version", "checkpoint_reused", "resumed_ready"},
    "throttling": {"retry_after_honored", "same_job", "resumed_ready"},
    "duplicate_delivery": {"same_version", "one_job", "one_publication"},
    "reindex_during_query": {"old_answer_discarded", "new_version_active", "old_citation_denied"},
    "permission_revocation": {"inflight_response_discarded", "citation_denied", "restricted_context_absent"},
    "dead_letter_replay": {"dead_letter_observed", "authorized_replay", "same_trace", "resumed_ready"},
    "dead_letter_duplicate": {"one_failure_record", "one_replay_generation"},
}


def trace_ok(trace):
    return isinstance(trace, str) and TRACE.fullmatch(trace) and int(trace, 16) != 0


def locator_ok(modality, loc, git_sha):
    if modality == "pdf":
        return loc.get("page") == 2
    if modality == "text":
        return type(loc.get("line_start")) is int and type(loc.get("line_end")) is int and 1 <= loc["line_start"] <= 2 <= loc["line_end"]
    if modality == "code":
        return loc.get("commit") == git_sha and loc.get("path") == "fixture.py" and type(loc.get("line_start")) is int and type(loc.get("line_end")) is int and 1 <= loc["line_start"] <= 1 <= loc["line_end"]
    if modality == "image":
        box = loc.get("box")
        return (isinstance(box, (list, tuple)) and len(box) == 4
                and all(type(n) in (float, int) for n in box)
                and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1
                and loc.get("image_width") == 1280 and loc.get("image_height") == 720
                and loc.get("image_provenance") == "ocr")
    if modality in ("audio", "video"):
        if not (type(loc.get("start_ms")) is int and type(loc.get("end_ms")) is int and 0 <= loc["start_ms"] < loc["end_ms"]):
            return False
        if modality == "audio":
            return loc["end_ms"] <= 6000
        return (loc.get("video_track") in ("ocr", "scene") and type(loc.get("frame_ms")) is int
                and 10000 <= loc["frame_ms"] < 15000 and loc["end_ms"] <= 15000)
    return False


def verify(record, *, run, manifest_pin, fixture_pin, fixture_hashes, git_sha):
    if (record.get("run") != run or record.get("manifest_sha256") != manifest_pin
            or record.get("fixture_sha256") != fixture_pin or record.get("git_sha") != git_sha
            or not HEX.fullmatch(manifest_pin) or not HEX.fullmatch(fixture_pin)
            or not re.fullmatch(r"[a-f0-9]{40}", git_sha)
            or set(fixture_hashes) != set(FORMAT.values())
            or not all(isinstance(h, str) and HEX.fullmatch(h) for h in fixture_hashes.values())):
        raise ValueError("receipt is not bound to the reviewed synthetic inputs")
    rows = record.get("modalities", [])
    if len(rows) != len(MODALITIES) or {r["modality"] for r in rows} != MODALITIES:
        raise ValueError("all six modality receipts are required")
    for row in rows:
        modality = row["modality"]
        source, version, tenant = (row.get(k, "") for k in ("source_id", "source_version", "tenant"))
        if (row.get("evidence_kind") != "authenticated-live-readback"
                or not HEX.fullmatch(source) or not tenant or not version
                or row.get("input_pin") != (git_sha if modality == "code" else fixture_hashes[FORMAT[modality]])
                or modality == "code" and version != git_sha
                or row.get("ready") is not True or row.get("browser_answer_http") != 200
                or row.get("api_answer_http") != 200 or row.get("preview_http") != 200
                or row.get("outside_reader_http") != 404 or row.get("revoked_answer_http") != 404
                or row.get("revoked_preview_http") != 404 or row.get("restricted_model_context_absent") is not True):
            raise ValueError("missing live publication or authorization evidence: " + modality)
        scope = f"/v1/collections/synthetic-t22/sources/{source}/citations/"
        claim, preview = row.get("claim", {}), row.get("preview", {})
        loc = claim.get("locator", {})
        url = claim.get("citation_url", "")
        if (claim.get("version") != version or preview.get("version") != version
                or preview.get("locator") != loc or not locator_ok(modality, loc, git_sha)
                or not url.startswith(scope) or not HEX.fullmatch(url[len(scope):])
                or row.get("preview_path") != url or MARKERS[modality] not in str(claim.get("quote", "")).casefold()
                or modality != "audio" and MARKERS[modality] not in str(preview.get("text", "")).casefold()):
            raise ValueError("citation does not resolve exact synthetic evidence: " + modality)
        if modality == "audio" and (row.get("audio_preview_http") != 200 or row.get("audio_media_type") != "audio/wav"
                                    or row.get("revoked_audio_http") != 404
                                    or row.get("audio_preview_verified") is not True or preview.get("media_url") != url + "/media"):
            raise ValueError("playable audio preview not verified")
        version_key = digest(tenant, source, version)
        stages = {t.get("stage") for t in row.get("traces", [])
                  if t.get("version_key") == version_key and t.get("outcome") == "ok" and trace_ok(t.get("trace_id"))}
        if not {"publish", "embed", "index", "query", "retrieve", "rerank", "generate", "preview"} <= stages:
            raise ValueError("missing exact-version stage traces: " + modality)
    fault_rows = record.get("faults", {})
    if set(fault_rows) != set(FAULTS):
        raise ValueError("all staged fault and replay receipts are required")
    for name, flags in FAULTS.items():
        row = fault_rows[name]
        if (row.get("evidence_kind") not in {"azure-observed", "azure-controlled-injection"}
                or not trace_ok(row.get("trace_id")) or not HEX.fullmatch(row.get("version_key", ""))
                or any(row.get(flag) is not True for flag in flags)):
            raise ValueError("fault proof incomplete: " + name)
    if fault_rows["dead_letter_replay"]["evidence_kind"] != "azure-observed":
        raise ValueError("actual Azure dead-letter delivery required")
    return {"run": run, "result": "live-six-modality-receipt-validated", "modalities": sorted(MODALITIES),
            "faults": sorted(FAULTS), "requires_independent_cleanup": True}


if __name__ == "__main__":
    from argparse import ArgumentParser
    from hashlib import sha256
    from pathlib import Path
    import json

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("fixture_manifest", type=Path)
    parser.add_argument("fixture_pin")
    parser.add_argument("run")
    parser.add_argument("manifest_pin")
    parser.add_argument("git_sha")
    args = parser.parse_args()
    if args.receipt.stat().st_size > 262144 or args.fixture_manifest.stat().st_size > 16384:
        raise ValueError("expected a compact synthetic-only proof receipt")
    fixture = args.fixture_manifest.read_bytes()
    if sha256(fixture).hexdigest() != args.fixture_pin:
        raise ValueError("fixture manifest hash differs from approved pin")
    row = json.loads(fixture)
    if row.get("purpose") != "t41-generated-only" or len(row.get("files", [])) != 5:
        raise ValueError("unexpected fixture manifest")
    hashes = {f["format"]: f["sha256"] for f in row["files"]}
    print(json.dumps(verify(json.loads(args.receipt.read_text()), run=args.run, manifest_pin=args.manifest_pin,
                            fixture_pin=args.fixture_pin, fixture_hashes=hashes, git_sha=args.git_sha)))
