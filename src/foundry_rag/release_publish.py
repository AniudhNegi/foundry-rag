"""Offline T39 orchestration; no production adapters or deployment grant."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Mapping

from .release_review import ReviewExpectation, matches_review


class PublishRejected(RuntimeError):
    """No completed rehearsal record was issued."""


@dataclass(frozen=True)
class ImagePin:
    role: str
    archive_digest: str
    image_digest: str


@dataclass(frozen=True)
class RehearsalRecord:
    source_commit: str
    review_run_id: int
    images: tuple[ImagePin, ...]


Evidence = tuple[object, object, object]


def rehearse_publish(
    *,
    source_commit: str,
    expected: tuple[ImagePin, ...],
    policy: ReviewExpectation,
    review_evidence: Callable[[], Evidence],
    now: Callable[[], datetime],
    prepare_archives: Callable[[], Mapping[str, ImagePin]],
    transfer_and_read_back: Callable[[ImagePin], str],
) -> RehearsalRecord:
    """Exercise the ordering with injected local-only adapters.

    The trusted rehearsal plan fixes the source and all three archive and
    image digests. The reader must return independently verified archive pins.
    The transfer adapter must use the exact prepared bytes, checked again on
    use, and return the image digest calculated from registry bytes, not a tag.
    Partial transfers do not produce a record. No code should treat this
    rehearsal record as evidence of an approved or completed Azure publish.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise PublishRejected("invalid source commit")
    if (
        len(expected) != 3
        or {pin.role for pin in expected} != {"api", "worker", "reranker"}
        or any(
            not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            for pin in expected
            for digest in (pin.archive_digest, pin.image_digest)
        )
    ):
        raise PublishRejected("invalid release pins")
    locked = {pin.role: pin for pin in expected}

    def require_review() -> None:
        run, approvals, jobs = review_evidence()
        if not matches_review(run, approvals, jobs, policy, now=now()):
            raise PublishRejected("no current verified review")

    require_review()
    prepared = dict(prepare_archives())
    if prepared != locked:
        raise PublishRejected("prepared archives do not match release pins")

    for role in ("api", "worker", "reranker"):
        require_review()
        pin = locked[role]
        actual = transfer_and_read_back(pin)
        if actual != pin.image_digest:
            raise PublishRejected("registry readback does not match release pin")
    require_review()
    return RehearsalRecord(
        source_commit, policy.run_id, tuple(locked[role] for role in ("api", "worker", "reranker"))
    )
