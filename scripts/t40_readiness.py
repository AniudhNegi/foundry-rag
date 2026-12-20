"""Check staged observations offline. Does not authorize or perform ARM actions."""
from datetime import timedelta
import re

from t22_deadline import utc
from t40_teardown import reviewed

SHA = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
PHASES = {
    "foundation": {"old_teardown_verified", "budget_headroom_verified", "cleanup_armed"},
    "function-storage": {"foundation_healthy"},
    "publisher": {"foundation_healthy", "package_storage_private", "protected_sender_reviewed",
                  "release_pins_verified", "function_shell_private", "private_scm_ready"},
    "functions": {"foundation_healthy", "package_storage_private"},
    "function-package": {"function_shell_private", "private_scm_ready", "publisher_succeeded",
                         "function_zip_blob_readback", "function_scm_succeeded"},
    "runtime": {"publisher_succeeded", "pull_only_digests_match", "model_roles_exact"},
    "events": {"runtime_tls_ready", "function_package_healthy", "broker_session_binding_verified",
               "private_bootstrap_succeeded", "signed_in_synthetic_user_verified"},
    "smoke": {"event_delivery_enabled", "runtime_tls_ready", "signed_in_synthetic_user_verified"},
}
PINNED = {
    "protected_sender_reviewed", "release_pins_verified", "publisher_succeeded",
    "function_zip_blob_readback", "function_scm_succeeded", "pull_only_digests_match", "function_package_healthy",
}
PREEXISTING = {"old_teardown_verified", "budget_headroom_verified", "cleanup_armed",
               "protected_sender_reviewed", "release_pins_verified"}


def verify_phase(manifest, pin, exact_commit, release, records, phase, now):
    run, _ = reviewed(manifest, pin)
    if phase not in PHASES or not SHA.fullmatch(exact_commit):
        raise ValueError("wrong T40 stage and candidate")
    now = utc(now)
    if not utc(run.started) <= now < utc(run.cleanup) - timedelta(minutes=10):
        raise ValueError("not enough time before independent cleanup")
    missing = (PHASES["foundation"] | PHASES[phase]) - records.keys()
    if missing:
        raise ValueError("missing staging readiness: " + ", ".join(sorted(missing)))
    if PINNED & PHASES[phase]:
        if (not isinstance(release, dict) or release.get("commit") != exact_commit
                or not DIGEST.fullmatch(release.get("package_sha256", ""))
                or not DIGEST.fullmatch(release.get("scan_receipt_sha256", ""))
                or not isinstance(release.get("images"), dict)
                or set(release["images"]) != {"api", "worker", "reranker"}
                or not all(DIGEST.fullmatch(v) for v in release["images"].values())):
            raise ValueError("invalid protected staging release pins")
    for check in PHASES["foundation"] | PHASES[phase]:
        observation = records[check]
        if (observation.get("run") != run.run_id or observation.get("manifest_sha256") != pin
                or observation.get("commit") != exact_commit or observation.get("passed") is not True):
            raise ValueError("observation does not belong to this reviewed test: " + check)
        time = utc(observation["observed_at"])
        latest = utc(run.started) if check == "cleanup_armed" else now
        age_scope = utc(run.started) - timedelta(minutes=30) if check in PREEXISTING else utc(run.started)
        if not age_scope <= time <= latest:
            raise ValueError("observation outside safe window: " + check)
        if check in PINNED and observation.get("release") != release:
            raise ValueError("observation used different artifact pins: " + check)
    return True
