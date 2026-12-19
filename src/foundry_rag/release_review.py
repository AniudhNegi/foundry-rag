"""Offline policy check; callers must provide fresh canonical GitHub API data."""

import re
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ReviewExpectation:
    repository_id: int
    workflow_id: int
    workflow_path: str
    workflow_commit: str
    run_id: int
    bot_id: int
    reviewer_id: int
    environment_id: int
    environment_name: str
    approval_job: str
    not_before: datetime
    expires_at: datetime


def _time(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("expected UTC timestamp")
    return datetime.fromisoformat(value)


def _same_id(value, expected):
    return type(value) is int and type(expected) is int and value == expected > 0


def matches_review(run, review_history, job_listing, policy, *, now):
    """Match one pinned first attempt and one explicit approval, or fail closed.

    This never fetches remote data, authorizes a deployment, or grants registry
    rights. Never populate expected values from the candidate run itself.
    """
    try:
        if (
            now.tzinfo is None
            or not policy.not_before <= now < policy.expires_at
            or not re.fullmatch("[0-9a-f]{40}", policy.workflow_commit)
            or policy.bot_id == policy.reviewer_id
        ):
            return False
        if not (
            _same_id(run["id"], policy.run_id)
            and _same_id(run["workflow_id"], policy.workflow_id)
            and run["path"] == policy.workflow_path
            and run["head_sha"] == policy.workflow_commit
            and _same_id(run["head_repository"]["id"], policy.repository_id)
            and _same_id(run["repository"]["id"], policy.repository_id)
            and run["head_branch"] == "main"
            and run["event"] == "workflow_dispatch"
            and _same_id(run["run_attempt"], 1)
            and run["status"] == "completed"
            and run["conclusion"] == "success"
            and _same_id(run["actor"]["id"], policy.bot_id)
            and _same_id(run["triggering_actor"]["id"], policy.bot_id)
            and policy.not_before <= _time(run["created_at"])
            <= _time(run["updated_at"]) <= now
        ):
            return False
        if not isinstance(review_history, list) or len(review_history) != 1:
            return False
        review = review_history[0]
        environments = review["environments"]
        if not (
            review["state"] == "approved"
            and _same_id(review["user"]["id"], policy.reviewer_id)
            and isinstance(environments, list)
            and len(environments) == 1
            and _same_id(environments[0]["id"], policy.environment_id)
            and environments[0]["name"] == policy.environment_name
        ):
            return False
        jobs = job_listing["jobs"]
        if not isinstance(jobs, list) or not _same_id(job_listing["total_count"], len(jobs)):
            return False
        matching = [job for job in jobs if job["name"] == policy.approval_job]
        if len(matching) != 1:
            return False
        job = matching[0]
        return (
            _same_id(job["run_id"], policy.run_id)
            and _same_id(job["run_attempt"], 1)
            and job["head_sha"] == policy.workflow_commit
            and job["status"] == "completed"
            and job["conclusion"] == "success"
        )
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError):
        return False
