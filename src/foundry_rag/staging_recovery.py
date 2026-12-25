"""T43 synthetic recovery orchestration contract, with injected private transport.

No Azure SDK, network calls, credential loading or automatic execution here.
Transport implementations must enforce the exact staging scope, honor the
deadline before each write and use conditional writes. This is testable
preparation, not evidence of a hosted rehearsal.
"""
from dataclasses import dataclass
import re
from time import monotonic
from typing import Protocol

from .staging_names import names_for


class RecoveryError(RuntimeError):
    """Unsafe or incomplete recovery proof."""


@dataclass(frozen=True)
class Scope:
    run_id: str
    resource_group: str
    app: str
    worker: str
    namespace: str
    search: str
    cosmos: str
    original_index: str
    rebuilt_index: str
    recovery_database: str

    @classmethod
    def synthetic(cls, run_id):
        if not re.fullmatch(r"[a-z0-9]{8,12}", run_id):
            raise RecoveryError("invalid bounded run ID")
        names = names_for(run_id)
        return cls(run_id, names.resource_group, names.app("api"),
                   names.function_app, names.bus, names.search, names.cosmos,
                   "synthetic-t22", f"synthetic-t43-{run_id}",
                   f"foundry-recovery-{run_id}")

    def check(self, expected_group):
        # The group is independently approved; never derive approval from a name.
        if self != Scope.synthetic(self.run_id) or self.resource_group != expected_group:
            raise RecoveryError("target differs from reviewed synthetic scope")


@dataclass(frozen=True)
class Version:
    app_revision: str
    app_digest: str
    worker_digest: str
    index_schema_hash: str
    queue_envelope: str


@dataclass(frozen=True)
class Snapshot:
    job_manifest_hash: str
    source_manifest_hash: str
    # This must capture the latest authorization state outside the job backup.
    acl_hash: str
    generation: int
    jobs: int


@dataclass(frozen=True)
class QueueState:
    active: int
    scheduled: int
    dead_letter: int
    durable_inflight: int

    def drained(self):
        return self.active == self.scheduled == self.durable_inflight == 0


@dataclass(frozen=True)
class RebuildEvidence:
    source_manifest_hash: str
    job_manifest_hash: str
    acl_hash: str
    generation: int
    jobs: int
    duplicate_publications: int


@dataclass(frozen=True)
class AnswerEvidence:
    index: str
    value: str
    citation_same_version: bool
    unauthorized_denied: bool
    revoked_query_denied: bool
    revoked_preview_denied: bool

    def valid(self, index):
        return (self.index == index and self.value == "1.29"
                and all(v is True for v in (self.citation_same_version,
                    self.unauthorized_denied, self.revoked_query_denied,
                    self.revoked_preview_denied)))


class RecoveryTransport(Protocol):
    """Explicit operations; implementations must never target production."""

    def current_version(self, scope: Scope) -> Version: ...
    def snapshot(self, scope: Scope) -> Snapshot: ...
    def verify_cleanup_armed(self, scope: Scope) -> bool: ...
    def quiesce_ingress_and_replay(self, scope: Scope) -> None: ...
    def queue_state(self, scope: Scope) -> QueueState: ...
    def fence_worker(self, scope: Scope, old_generation: int) -> int: ...
    def activate_revision(self, scope: Scope, revision: str) -> None: ...
    def restore_and_rebuild(self, scope: Scope, snapshot: Snapshot,
                            active_generation: int) -> RebuildEvidence: ...
    def select_index(self, scope: Scope, index: str) -> None: ...
    def answer_probe(self, scope: Scope, index: str) -> AnswerEvidence: ...


def _sha(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[a-f0-9]{64}", value))


def _compatible(old, candidate):
    return (old.app_revision != candidate.app_revision
            and all(re.fullmatch(r"sha256:[a-f0-9]{64}", d)
                    for d in (old.app_digest, candidate.app_digest,
                              old.worker_digest, candidate.worker_digest))
            and _sha(old.index_schema_hash)
            and old.index_schema_hash == candidate.index_schema_hash
            and bool(old.queue_envelope)
            and old.queue_envelope == candidate.queue_envelope)


def run_recovery(scope, *, expected_group, old, candidate, transport,
                 deadline, clock=monotonic):
    """Execute one bounded synthetic rehearsal via reviewed transport.

    On failure, caller must leave ingestion fenced and hand off to independently
    armed teardown rather than attempting additional writes after the deadline.
    No exception is interpreted as successful rollback, restore or cleanup.
    """
    scope.check(expected_group)
    if not _compatible(old, candidate):
        raise RecoveryError("unsupported schema/queue compatibility or digest")

    start = clock()

    def bound():
        if clock() >= deadline:
            raise RecoveryError("recovery cutoff reached")

    bound()
    if transport.verify_cleanup_armed(scope) is not True:
        raise RecoveryError("independent exact-scope cleanup not armed")
    if transport.current_version(scope) != old:
        raise RecoveryError("known-good current version not confirmed")

    # Quiesce producers before taking a consistent job/source snapshot.
    bound()
    transport.quiesce_ingress_and_replay(scope)
    baseline = transport.queue_state(scope)
    if not baseline.drained():
        raise RecoveryError("queue or durable orchestrations not drained")
    snapshot = transport.snapshot(scope)
    if (not all(_sha(h) for h in (snapshot.job_manifest_hash,
                                 snapshot.source_manifest_hash, snapshot.acl_hash))
            or type(snapshot.generation) is not int or snapshot.generation < 0
            or type(snapshot.jobs) is not int or snapshot.jobs < 1):
        raise RecoveryError("incomplete or invalid recovery snapshot")
    bound()
    generation = transport.fence_worker(scope, snapshot.generation)
    if type(generation) is not int or generation <= snapshot.generation:
        raise RecoveryError("old worker not fenced")
    bound()
    transport.activate_revision(scope, candidate.app_revision)
    if transport.current_version(scope) != candidate:
        raise RecoveryError("candidate activation not confirmed")
    bound()
    transport.activate_revision(scope, old.app_revision)
    if transport.current_version(scope) != old:
        raise RecoveryError("revision rollback not confirmed")

    bound()
    rebuilt = transport.restore_and_rebuild(scope, snapshot, generation)
    # An absent/changed ACL, missing job or manifest mismatch prevents serving
    # restored data. Transport must snapshot current ACL atomically at rebuild.
    expected = RebuildEvidence(snapshot.source_manifest_hash,
                              snapshot.job_manifest_hash,
                              snapshot.acl_hash, generation, snapshot.jobs, 0)
    if rebuilt != expected:
        raise RecoveryError("recovery manifest, ACL or generation mismatch")
    bound()
    transport.select_index(scope, scope.rebuilt_index)
    if not transport.answer_probe(scope, scope.rebuilt_index).valid(scope.rebuilt_index):
        raise RecoveryError("rebuilt index or access proof failed")
    bound()
    transport.select_index(scope, scope.original_index)
    if not transport.answer_probe(scope, scope.original_index).valid(scope.original_index):
        raise RecoveryError("index rollback or access proof failed")

    end_queue = transport.queue_state(scope)
    if not end_queue.drained() or end_queue.dead_letter != baseline.dead_letter:
        raise RecoveryError("queue state changed across recovery")
    bound()
    return {
        "environment": "transport-rehearsal",
        "staging_validated": False,  # only independent live evidence can attest
        "run_id": scope.run_id,
        "old_revision": old.app_revision,
        "candidate_revision": candidate.app_revision,
        "old_app_digest": old.app_digest,
        "candidate_app_digest": candidate.app_digest,
        "old_worker_digest": old.worker_digest,
        "candidate_worker_digest": candidate.worker_digest,
        "index_schema_hash": old.index_schema_hash,
        "queue_envelope": old.queue_envelope,
        "original_index": scope.original_index,
        "rebuilt_index": scope.rebuilt_index,
        "drained": True,
        "dead_letter_count": end_queue.dead_letter,
        "recovered_jobs": rebuilt.jobs,
        "duplicate_publications": rebuilt.duplicate_publications,
        "logical_job_data_loss": snapshot.jobs - rebuilt.jobs,
        "generation": generation,
        "elapsed_ms": int((clock() - start) * 1000),
        "ingress_remains_quiesced": True,
    }
