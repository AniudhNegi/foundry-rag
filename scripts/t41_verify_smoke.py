"""Validate a compact operator-collected T41 live acceptance receipt.

Authenticity of the Azure/GitHub readbacks must be checked by the operator.
This validator does not call a provider, simulate success or sign off production.
"""
import re

from foundry_rag.contracts import digest
from t41_inventory import run_type_for, FiveModalityStagingRun

HEX = re.compile(r"[a-f0-9]{64}")
TRACE = re.compile(r"[a-f0-9]{32}")
SPAN = re.compile(r"[a-f0-9]{16}")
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


def span_ok(span):
    return isinstance(span, str) and SPAN.fullmatch(span) and int(span, 16) != 0


def successful_tree(traces, root_stage, version_key, required, *, receipt=None):
    roots = [t for t in traces if t.get("stage") == root_stage and t.get("root_stage") == root_stage
             and t.get("version_key") == version_key and t.get("outcome") == "ok"
             and (receipt is None or t.get("trace_id") == receipt)]
    for root in roots:
        trace_id = root.get("trace_id")
        if not trace_ok(trace_id):
            continue
        lane = [t for t in traces if t.get("trace_id") == trace_id and t.get("root_stage") == root_stage]
        if any(not span_ok(t.get("span_id")) for t in lane):
            continue
        by_span = {t["span_id"]: t for t in lane}
        if len(by_span) != len(lane):
            continue
        def linked(row):
            seen = set()
            while row is not root:
                if row is None or row["span_id"] in seen:
                    return False
                seen.add(row["span_id"])
                row = by_span.get(row.get("parent_span_id"))
            return True
        stages = {t["stage"] for t in lane if t.get("version_key") == version_key
                  and t.get("outcome") == "ok" and linked(t)}
        if required <= stages:
            return trace_id
    return None


def preview_trace(traces, observation, path):
    # The frozen API emits no preview response trace header. Correlate an
    # isolated request using its access log and complete same-replica span slice.
    stream = observation.get("stream")
    start, end, access = (observation.get(k) for k in ("start_utc_ms", "end_utc_ms", "access_utc_ms"))
    if (not isinstance(stream, str) or not stream or observation.get("method") != "GET"
            or observation.get("path") != path or observation.get("status") != 200
            or observation.get("isolated_complete_slice") is not True
            or not all(type(n) is int for n in (start, end, access))
            or not 0 < start < end or not start <= access <= end):
        return None
    candidates = [t for t in traces if t.get("stream") == stream and t.get("stage") == "preview"
                  and type(t.get("observed_utc_ms")) is int and start <= t["observed_utc_ms"] <= end]
    if len(candidates) != 1:
        return None
    candidate, = candidates
    if (candidate.get("root_stage") == "preview" and candidate.get("outcome") == "ok"
            and candidate.get("version_key") == digest("ops:unbound")
            and candidate.get("parent_span_id") is None and span_ok(candidate.get("span_id"))
            and trace_ok(candidate.get("trace_id")) and candidate["observed_utc_ms"] <= access):
        return candidate["trace_id"]
    return None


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
    parked = run_type_for(run) is FiveModalityStagingRun
    modalities = MODALITIES - {"video"} if parked else MODALITIES
    formats = {FORMAT[m] for m in modalities if m in FORMAT}
    if parked and record.get("release_profile") != "five-modalities-video-parked":
        raise ValueError("current receipt must explicitly park video")
    if (record.get("run") != run or record.get("manifest_sha256") != manifest_pin
            or record.get("fixture_sha256") != fixture_pin or record.get("git_sha") != git_sha
            or not HEX.fullmatch(manifest_pin) or not HEX.fullmatch(fixture_pin)
            or not re.fullmatch(r"[a-f0-9]{40}", git_sha)
            or set(fixture_hashes) != formats
            or not all(isinstance(h, str) and HEX.fullmatch(h) for h in fixture_hashes.values())):
        raise ValueError("receipt is not bound to the reviewed synthetic inputs")
    rows = record.get("modalities", [])
    if len(rows) != len(modalities) or {r["modality"] for r in rows} != modalities:
        raise ValueError("all in-scope modality receipts are required")
    observed = set()
    sources = set()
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
        if (tenant, source) in sources:
            raise ValueError("modality receipts reuse a source identity")
        sources.add((tenant, source))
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
        active = row.get("active_publication") or {}
        ids = active.get("evidence_ids")
        if (active.get("version_key") != version_key or active.get("version") != version
                or not isinstance(ids, list) or not all(isinstance(i, str) and HEX.fullmatch(i) for i in ids)
                or len(set(ids)) != len(ids)
                or url[len(scope):] not in ids):
            raise ValueError("citation absent from active publication: " + modality)
        traces = row.get("traces", [])
        query_receipt = row.get("query_trace_id")
        if not trace_ok(query_receipt):
            raise ValueError("missing authenticated query response trace: " + modality)
        joined = [successful_tree(traces, "publish", version_key, {"publish", "embed", "index"}),
                  successful_tree(traces, "query", digest("operator-query", tenant, source),
                                  {"query", "embed", "retrieve", "rerank", "generate"}, receipt=query_receipt),
                  preview_trace(traces, row.get("preview_readback") or {}, url)]
        if not all(joined) or len(set(joined)) != 3 or observed.intersection(joined):
            raise ValueError("missing, ambiguous or reused runtime trace join: " + modality)
        observed.update(joined)
    if parked:
        exclusion = record.get("video_parked") or {}
        if (exclusion.get("evidence_kind") != "authenticated-live-readback"
                or exclusion.get("upload_http") not in (400, 415)
                or exclusion.get("video_provider_count") != 0
                or exclusion.get("video_storage_count") != 0
                or exclusion.get("video_job_count") != 0
                or exclusion.get("video_blob_count") != 0
                or exclusion.get("video_event_count") != 0
                or exclusion.get("upload_error_code") != "unsupported_video"
                or exclusion.get("video_provider_config_absent") is not True):
            raise ValueError("missing end-to-end negative video admission evidence")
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
    return {"run": run, "result": ("live-five-modality-receipt-validated" if parked else "live-six-modality-receipt-validated"), "modalities": sorted(modalities),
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
    parked = run_type_for(args.run) is FiveModalityStagingRun
    if row.get("purpose") != ("t41-generated-five-modalities" if parked else "t41-generated-only") or len(row.get("files", [])) != (4 if parked else 5):
        raise ValueError("unexpected fixture manifest")
    hashes = {f["format"]: f["sha256"] for f in row["files"]}
    print(json.dumps(verify(json.loads(args.receipt.read_text()), run=args.run, manifest_pin=args.manifest_pin,
                            fixture_pin=args.fixture_pin, fixture_hashes=hashes, git_sha=args.git_sha)))
