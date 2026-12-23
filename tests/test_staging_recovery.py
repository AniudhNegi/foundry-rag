from dataclasses import replace
import unittest

from foundry_rag.staging_recovery import (
    AnswerEvidence, QueueState, RebuildEvidence, RecoveryError, Scope,
    Snapshot, Version, run_recovery,
)


class FakeTransport:
    def __init__(self, scope, old, candidate):
        self.scope = scope
        self.old, self.candidate = old, candidate
        self.version = old
        self.cleanup_armed = True
        self.queue = QueueState(0, 0, 2, 0)
        self.snapshot_state = Snapshot("a"*64, "b"*64, "c"*64, 3, 5)
        self.fenced = 4
        self.bad_acl = False
        self.bad_answer = False
        self.calls = []

    def _call(self, scope, operation):
        assert scope == self.scope
        self.calls.append(operation)

    def verify_cleanup_armed(self, scope):
        self._call(scope, "cleanup")
        return self.cleanup_armed

    def current_version(self, scope):
        self._call(scope, "version")
        return self.version

    def quiesce_ingress_and_replay(self, scope):
        self._call(scope, "quiesce")

    def queue_state(self, scope):
        self._call(scope, "queue")
        return self.queue

    def snapshot(self, scope):
        self._call(scope, "snapshot")
        return self.snapshot_state

    def fence_worker(self, scope, old_generation):
        self._call(scope, "fence")
        assert old_generation == self.snapshot_state.generation
        return self.fenced

    def activate_revision(self, scope, revision):
        self._call(scope, "activate:" + revision)
        self.version = {self.old.app_revision: self.old,
                        self.candidate.app_revision: self.candidate}[revision]

    def restore_and_rebuild(self, scope, snapshot, active_generation):
        self._call(scope, "rebuild")
        assert snapshot == self.snapshot_state
        return RebuildEvidence(snapshot.source_manifest_hash,
                               snapshot.job_manifest_hash,
                               "d"*64 if self.bad_acl else snapshot.acl_hash,
                               active_generation, snapshot.jobs, 0)

    def select_index(self, scope, index):
        self._call(scope, "select:" + index)

    def answer_probe(self, scope, index):
        self._call(scope, "probe:" + index)
        return AnswerEvidence(index, "1.29", True, not self.bad_answer, True, True)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.scope = Scope.synthetic("abcd1234")
        self.old = Version("app--v1", "sha256:" + "a"*64, "sha256:" + "b"*64,
                           "c"*64, "durable-v1")
        self.candidate = replace(self.old, app_revision="app--v2")
        self.transport = FakeTransport(self.scope, self.old, self.candidate)

    def run_harness(self, **overrides):
        args = dict(scope=self.scope, expected_group=self.scope.resource_group,
                    old=self.old, candidate=self.candidate, transport=self.transport,
                    deadline=10, clock=lambda: 1)
        args.update(overrides)
        return run_recovery(**args)

    def test_complete_sequence_records_not_live(self):
        receipt = self.run_harness()
        self.assertFalse(receipt["staging_validated"])
        self.assertEqual(receipt["logical_job_data_loss"], 0)
        self.assertEqual(receipt["dead_letter_count"], 2)
        self.assertTrue(receipt["ingress_remains_quiesced"])
        self.assertEqual(self.transport.calls, [
            "cleanup", "version", "quiesce", "queue", "snapshot", "fence",
            "activate:app--v2", "version", "activate:app--v1", "version",
            "rebuild", "select:synthetic-t43-abcd1234", "probe:synthetic-t43-abcd1234",
            "select:synthetic-t22", "probe:synthetic-t22", "queue"])

    def test_outside_scope_fails_before_transport(self):
        for scope in (replace(self.scope, resource_group="production"),
                      replace(self.scope, search="prod-search"),
                      replace(self.scope, rebuilt_index="synthetic-t22")):
            with self.assertRaises(RecoveryError):
                self.run_harness(scope=scope)
        self.assertEqual(self.transport.calls, [])

    def test_schema_or_envelope_diff_fails_before_transport(self):
        for candidate in (replace(self.candidate, index_schema_hash="a"*64),
                          replace(self.candidate, queue_envelope="new-envelope"),
                          replace(self.candidate, worker_digest="latest")):
            with self.assertRaises(RecoveryError):
                self.run_harness(candidate=candidate)
        self.assertEqual(self.transport.calls, [])

    def test_cleanup_not_armed(self):
        self.transport.cleanup_armed = False
        with self.assertRaises(RecoveryError):
            self.run_harness()
        self.assertEqual(self.transport.calls, ["cleanup"])

    def test_inflight_or_scheduled_stops_before_snapshot(self):
        for queue in (QueueState(1, 0, 0, 0), QueueState(0, 1, 0, 0),
                      QueueState(0, 0, 0, 1)):
            self.transport.queue = queue
            with self.assertRaises(RecoveryError):
                self.run_harness()
        self.assertNotIn("snapshot", self.transport.calls)

    def test_fencing_required_before_activation(self):
        self.transport.fenced = 3
        with self.assertRaises(RecoveryError):
            self.run_harness()
        self.assertNotIn("activate:app--v2", self.transport.calls)

    def test_acl_mismatch_denies_index_selection(self):
        self.transport.bad_acl = True
        with self.assertRaises(RecoveryError):
            self.run_harness()
        self.assertNotIn("select:synthetic-t43-abcd1234", self.transport.calls)

    def test_denial_failure_never_attests_rollback(self):
        self.transport.bad_answer = True
        with self.assertRaises(RecoveryError):
            self.run_harness()
        self.assertNotIn("select:synthetic-t22", self.transport.calls)

    def test_deadline_blocks_mutation(self):
        values = iter([0, 0, 10])  # start, initial gate, before quiesce
        with self.assertRaises(RecoveryError):
            self.run_harness(clock=lambda: next(values))
        self.assertEqual(self.transport.calls, ["cleanup", "version"])


if __name__ == "__main__":
    unittest.main()
