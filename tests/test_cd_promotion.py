from copy import deepcopy
from unittest import TestCase

from foundry_rag.cd_promotion import release_lock, validate_promotion
from foundry_rag.release_artifacts import COMPONENTS, _json, checksum


def receipt(marker):
    source = marker * 40
    images = {
        role: {field: checksum(f"{marker}:{role}:{field}".encode())
               for field in ("archive_digest", "image_digest", "scan_identity")} | {"size": 32}
        for role in COMPONENTS
    }
    return ({"source_commit": source, "platform": "linux/amd64", "images": images},
            {"source_commit": source, "sha256": marker * 64, "size": 64})


class PromotionTests(TestCase):
    def setUp(self):
        scan, package = receipt("a")
        rollback_scan, rollback_package = receipt("b")
        cleanup = checksum(b"protected teardown")
        self.request = {
            "schema": "foundry-cd-promotion-v1", "action": "promote", "environment": "approved-pilot",
            "candidate_digest": release_lock(scan, package),
            "rollback_digest": release_lock(rollback_scan, rollback_package), "cleanup_digest": cleanup,
        }
        self.args = dict(scan=scan, package=package, rollback_scan=rollback_scan,
                         rollback_package=rollback_package, protected_environment="approved-pilot",
                         request=self.request, approval=checksum(_json(self.request)),
                         armed_cleanup_digest=cleanup)

    def test_promotion_and_separately_approved_rollback(self):
        self.assertEqual(validate_promotion(**self.args), self.request["candidate_digest"])
        rollback = self.request | {"action": "rollback"}
        with self.assertRaises(ValueError):
            validate_promotion(**(self.args | {"request": rollback}))
        self.assertEqual(validate_promotion(**(self.args | {
            "request": rollback, "approval": checksum(_json(rollback)),
        })), self.request["rollback_digest"])

    def test_fails_closed_on_missing_or_changed_evidence(self):
        changed = deepcopy(self.args["scan"])
        changed["images"]["api"]["scan_identity"] = checksum(b"unexpected")
        for override in (
            {"scan": {}}, {"scan": changed}, {"package": {}},
            {"package": self.args["package"] | {"sha256": "b" * 64}},
            {"protected_environment": "another-environment"}, {"approval": None},
            {"armed_cleanup_digest": None}, {"rollback_scan": self.args["scan"]},
            {"request": self.request | {"rollback_digest": self.request["candidate_digest"]}},
        ):
            with self.subTest(fields=tuple(override)), self.assertRaises(ValueError):
                validate_promotion(**(self.args | override))
