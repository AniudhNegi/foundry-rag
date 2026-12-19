import copy
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import Mock

from foundry_rag.release_publish import ImagePin, PublishRejected, rehearse_publish
from foundry_rag.release_review import ReviewExpectation


def utc(hour):
    return datetime(2026, 12, 19, hour, tzinfo=timezone.utc)


def digest(c):
    return "sha256:" + c * 64


class ReleasePublishTest(unittest.TestCase):
    def setUp(self):
        self.commit = "b" * 40
        self.policy = ReviewExpectation(
            91, 45, ".github/workflows/publish.yml", "a" * 40, 63, 17, 12,
            34, "artifact-publish", "review", utc(10), utc(14),
        )
        run = dict(
            id=63, workflow_id=45, path=self.policy.workflow_path,
            head_sha=self.policy.workflow_commit, head_branch="main", event="workflow_dispatch",
            repository={"id": 91}, head_repository={"id": 91},
            run_attempt=1, status="completed", conclusion="success",
            actor={"id": 17}, triggering_actor={"id": 17},
            created_at="2026-12-19T10:00:00Z", updated_at="2026-12-19T11:00:00Z",
        )
        approvals = [dict(state="approved", user={"id": 12},
                          environments=[{"id": 34, "name": "artifact-publish"}])]
        jobs = dict(total_count=1, jobs=[
            dict(name="review", run_id=63, run_attempt=1, head_sha=self.policy.workflow_commit,
                 status="completed", conclusion="success"),
        ])
        self.evidence = (run, approvals, jobs)
        self.review = Mock(side_effect=lambda: copy.deepcopy(self.evidence))
        self.clock = Mock(return_value=utc(12))
        self.pins = tuple(ImagePin(role, digest(a), digest(i)) for role, a, i in [
            ("api", "1", "4"), ("worker", "2", "5"), ("reranker", "3", "6")
        ])
        self.prepare = Mock(return_value={image.role: image for image in self.pins})
        self.write = Mock(side_effect=lambda image: image.image_digest)

    def publish(self):
        return rehearse_publish(
            source_commit=self.commit, expected=self.pins, policy=self.policy,
            review_evidence=self.review, now=self.clock, prepare_archives=self.prepare,
            transfer_and_read_back=self.write,
        )

    def test_exact_approval_and_all_readbacks_required(self):
        receipt = self.publish()
        self.assertEqual(receipt.images, self.pins)
        self.assertEqual(receipt.source_commit, self.commit)
        self.assertEqual(receipt.review_run_id, self.policy.run_id)
        self.assertEqual([c.args[0] for c in self.write.call_args_list], list(self.pins))

    def test_missing_approval_never_reads_archives_or_uploads(self):
        self.evidence[1].clear()
        with self.assertRaisesRegex(PublishRejected, "review"):
            self.publish()
        self.prepare.assert_not_called()
        self.write.assert_not_called()

    def test_wrong_reviewer_never_uploads(self):
        self.evidence[1][0]["user"]["id"] = 999
        with self.assertRaisesRegex(PublishRejected, "review"):
            self.publish()
        self.write.assert_not_called()

    def test_tampered_third_archive_blocks_all_uploads(self):
        self.prepare.return_value["reranker"] = replace(self.pins[2], archive_digest=digest("0"))
        with self.assertRaisesRegex(PublishRejected, "archives"):
            self.publish()
        self.write.assert_not_called()

    def test_expiry_during_prepare_prevents_first_upload(self):
        self.clock.side_effect = [utc(12), utc(14)]
        with self.assertRaisesRegex(PublishRejected, "review"):
            self.publish()
        self.write.assert_not_called()

    def test_expiry_between_uploads_stops_remaining_writes(self):
        self.clock.side_effect = [utc(12), utc(12), utc(14)]
        with self.assertRaisesRegex(PublishRejected, "review"):
            self.publish()
        self.write.assert_called_once_with(self.pins[0])

    def test_registry_digest_mismatch_stops_without_receipt(self):
        self.write.side_effect = [self.pins[0].image_digest, digest("0")]
        with self.assertRaisesRegex(PublishRejected, "readback"):
            self.publish()
        self.assertEqual(self.write.call_count, 2)
