"""Fail-closed offline verification of the expanded T41 staging readiness receipt.

This module deliberately does not deploy resources or declare the run approved.
A separately reviewed exact cleanup inventory and signed operator observations
are required before the event subscription can be enabled.
"""
from datetime import timedelta
import re

from t22_deadline import utc
from t41_inventory import run_type_for, FiveModalityStagingRun

HEX = re.compile(r"[a-f0-9]{64}")
SHA = re.compile(r"[a-f0-9]{40}")
FUNCTIONS = {
    "t23_queue", "t23_durable_pdf", "t23_publish_pdf",
    "t24_replay_pdf", "t24_publish_pdf", "t24_terminal",
    "t24_replay_outbox", "t24_dead_letter", "t25_reconcile",
}
CHECKS = {
    "exact_cleanup_armed", "budget_headroom_verified", "private_release_verified",
    "private_speech_verified", "private_ocr_verified", "foundry_vision_verified",
    "private_video_indexer_verified", "video_storage_firewall_verified",
    "github_access_verified", "recovery_destination_verified",
    "recovery_network_verified", "private_api_ready", "session_binding_verified",
    "function_names_verified", "synthetic_fixture_pin_verified", "signed_in_user_verified",
}


def checks_for(run):
    if run_type_for(run.run_id) is FiveModalityStagingRun:
        return (CHECKS - {"private_video_indexer_verified", "video_storage_firewall_verified"}) | {"video_parked_verified"}
    return CHECKS


def verify(*, run, manifest_pin, commit, release_pin, fixture_pin, observations, now):
    """All checks must belong to the exact run and reviewed artifacts.

    The caller must establish real provider observations from authenticated
    readbacks. A fabricated receipt, a local mock, or a previous run isn't proof.
    """
    if not (HEX.fullmatch(manifest_pin) and HEX.fullmatch(release_pin)
            and HEX.fullmatch(fixture_pin) and SHA.fullmatch(commit)):
        raise ValueError("exact manifest, release, fixture and commit pins required")
    started, cleanup, expires = map(utc, (run.started, run.cleanup, run.expires))
    now = utc(now)
    minimum_cleanup = 100 if run_type_for(run.run_id) is FiveModalityStagingRun else 90
    if expires - cleanup < timedelta(minutes=minimum_cleanup) or not started <= now < cleanup - timedelta(minutes=15):
        raise ValueError("insufficient time for the live test and independent teardown")
    if set(observations) != checks_for(run):
        raise ValueError("missing or unexpected T41 staging readiness checks")
    for name, row in observations.items():
        if (row.get("run") != run.run_id or row.get("manifest_sha256") != manifest_pin
                or row.get("commit") != commit or row.get("release_sha256") != release_pin
                or row.get("fixture_sha256") != fixture_pin or row.get("passed") is not True
                or row.get("evidence_kind") != "authenticated-live-readback"):
            raise ValueError("invalid T41 readiness observation: " + name)
        observed = utc(row["observed_at"])
        if name == "exact_cleanup_armed":
            if not started - timedelta(minutes=5) <= observed <= started:
                raise ValueError("independent cleanup not armed before launch")
        elif name == "budget_headroom_verified":
            if not started - timedelta(minutes=30) <= observed <= now:
                raise ValueError("stale cost verification")
        elif not started <= observed <= now:
            raise ValueError("observation outside current staging window: " + name)
    if run_type_for(run.run_id) is FiveModalityStagingRun:
        parked = observations["video_parked_verified"]
        if (parked.get("function_blob_formats") != "pdf,txt,wav,png"
                or parked.get("api_blob_formats") != "pdf,txt,wav,png"
                or parked.get("video_provider_count") != 0
                or parked.get("video_storage_count") != 0
                or parked.get("video_provider_config_absent") is not True
                or parked.get("mp4_upload_http") not in (400, 415)
                or parked.get("mp4_job_count") != 0
                or parked.get("mp4_blob_count") != 0
                or parked.get("mp4_event_count") != 0
                or parked.get("mp4_error_code") != "unsupported_video"):
            raise ValueError("current staging must demonstrate video is disabled end-to-end")
    functions = observations["function_names_verified"].get("functions")
    if not isinstance(functions, list) or len(functions) != len(FUNCTIONS) or set(functions) != FUNCTIONS:
        raise ValueError("exact recovery-enabled worker function inventory not verified")
    return True
