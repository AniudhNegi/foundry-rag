"""Offline validation for a same-release promotion or rollback."""

import re

from .release_artifacts import COMPONENTS, _commit, _digest, _json, checksum


def release_lock(scan, package):
    """Bind the scanned OCI exports and verified Functions ZIP to one commit.

    Callers obtain these receipts from trusted scan and package verification.
    This function checks their structure and consistency, not their authenticity.
    """
    if (not isinstance(scan, dict) or set(scan) != {"source_commit", "platform", "images"}
            or not _commit(scan["source_commit"]) or scan["platform"] != "linux/amd64"
            or not isinstance(scan["images"], dict) or set(scan["images"]) != set(COMPONENTS)):
        raise ValueError("expected a complete source-bound image scan receipt")
    for image in scan["images"].values():
        if (not isinstance(image, dict)
                or set(image) != {"archive_digest", "image_digest", "scan_identity", "size"}
                or not all(_digest(image[field]) for field in ("archive_digest", "image_digest", "scan_identity"))
                or type(image["size"]) is not int or image["size"] <= 0):
            raise ValueError("invalid scanned image descriptor")
    if len({image["image_digest"] for image in scan["images"].values()}) != len(COMPONENTS):
        raise ValueError("component image digests must be distinct")
    if (not isinstance(package, dict) or set(package) != {"source_commit", "sha256", "size"}
            or package["source_commit"] != scan["source_commit"]
            or not isinstance(package["sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", package["sha256"])
            or type(package["size"]) is not int or package["size"] <= 0):
        raise ValueError("expected the verified Functions ZIP for the same source")
    return checksum(_json({"schema": "foundry-cd-release-v1", "scan": scan, "functions_zip": package}))


def validate_promotion(*, scan, package, rollback_scan, rollback_package, request,
                       protected_environment, approval, armed_cleanup_digest):
    """Check exact pins before a caller uses existing protected deployment tooling.

    The environment, approval and cleanup digest must come from independently
    verified operator evidence. This validator does not authenticate or deploy.
    """
    candidate = release_lock(scan, package)
    rollback = release_lock(rollback_scan, rollback_package)
    if (candidate == rollback or scan["source_commit"] == rollback_scan["source_commit"]
            or not isinstance(protected_environment, str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", protected_environment)
            or not _digest(armed_cleanup_digest)):
        raise ValueError("missing distinct rollback, protected environment or armed cleanup")
    if not isinstance(request, dict) or request.get("action") not in ("promote", "rollback"):
        raise ValueError("request must select promotion or rollback")
    expected = {"schema": "foundry-cd-promotion-v1", "action": request["action"],
                "environment": protected_environment, "candidate_digest": candidate,
                "rollback_digest": rollback, "cleanup_digest": armed_cleanup_digest}
    if request != expected or approval != checksum(_json(expected)):
        raise ValueError("request does not match the protected approval and release pins")
    return candidate if request["action"] == "promote" else rollback
