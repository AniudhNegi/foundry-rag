import copy
import unittest
from datetime import datetime, timezone

from foundry_rag.release_review import ReviewExpectation, matches_review


def time(hour):
    return datetime(2026, 12, 19, hour, tzinfo=timezone.utc)


class ReleaseReviewTest(unittest.TestCase):
    def setUp(self):
        self.p = ReviewExpectation(
            91, 45, ".github/workflows/publish.yml", "a" * 40, 63, 17, 12,
            34, "artifact-publish", "review", time(10), time(14),
        )
        self.run = dict(
            id=63, workflow_id=45, path=self.p.workflow_path,
            head_sha=self.p.workflow_commit, head_branch="main", event="workflow_dispatch",
            repository={"id": 91}, head_repository={"id": 91},
            run_attempt=1, status="completed", conclusion="success",
            actor={"id": 17}, triggering_actor={"id": 17},
            created_at="2026-12-19T10:00:00Z", updated_at="2026-12-19T11:00:00Z",
        )
        self.review = [
            dict(state="approved", user={"id": 12},
                 environments=[{"id": 34, "name": "artifact-publish"}]),
        ]
        self.jobs = dict(total_count=1, jobs=[
            dict(name="review", run_id=63, run_attempt=1, head_sha=self.p.workflow_commit,
                 status="completed", conclusion="success"),
        ])

    def valid(self, *, now=None):
        return matches_review(self.run, self.review, self.jobs, self.p, now=now or time(12))

    def test_accepts_exact_human_review_of_bot_run(self):
        self.assertTrue(self.valid())

    def test_rejects_wrong_run_source_or_attempt(self):
        for key, value in {
            "id": 64, "workflow_id": 46, "path": ".github/workflows/unrelated.yml",
            "head_branch": "topic", "head_sha": "b" * 40, "run_attempt": True,
            "repository": {"id": 92}, "head_repository": {"id": 92},
            "triggering_actor": {"id": 12}, "actor": {"id": 12},
            "created_at": "2026-12-18T10:00:00Z", "updated_at": "2026-12-20T11:00:00Z",
        }.items():
            with self.subTest(key=key):
                original = self.run[key]
                self.run[key] = value
                self.assertFalse(self.valid())
                self.run[key] = original
        self.assertFalse(self.valid(now=time(14)))

    def test_rejects_missing_review_wrong_reviewer_deleted_environment_or_rejection(self):
        original = copy.deepcopy(self.review)
        for review in ([], [None], original * 2, *(
            [dict(original[0], **change)] for change in (
                {"state": "rejected"}, {"user": {"id": 17}}, {"environments": [{}]},
                {"environments": [{"id": 35, "name": "artifact-publish"}]},
                {"environments": [{"id": 34, "name": "staging"}]},
            )
        )):
            self.review = review
            self.assertFalse(self.valid())

    def test_rejects_skipped_job_or_incomplete_job_listing(self):
        self.jobs["jobs"][0]["conclusion"] = "skipped"
        self.assertFalse(self.valid())
        self.jobs["jobs"][0]["conclusion"] = "success"
        self.jobs["total_count"] = 2
        self.assertFalse(self.valid())
