import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.t41_git_fixture import run
from foundry_rag.github_snapshot import SnapshotPin


class GitFixtureTests(TestCase):
    def setUp(self):
        self.pin = SnapshotPin(1, 2, 3, 4, 'tenant', 'synthetic-t22', 'synthetic-t22', 1, 'main', 'a' * 40)
        fields = {'installation': 2, 'repository': 3, 'tenant': 'tenant', 'collection': 'synthetic-t22',
                  'policy': 'synthetic-t22', 'branch': 'main'}
        self.settings = {'FOUNDRY_T41_GIT_JOB': '1', 'FOUNDRY_T27_SNAPSHOTS': '1', 'FOUNDRY_T29_GIT_SYNC': '1',
                         'FOUNDRY_GIT_CONNECTIONS': json.dumps([fields]), 'FOUNDRY_T41_GIT_SHA': self.pin.commit,
                         'FOUNDRY_T41_GIT_JOB_ID': self.pin.key}
        self.workflow = SimpleNamespace(source=SimpleNamespace(resolve=Mock(return_value=self.pin)),
                                        catalog=SimpleNamespace(status=Mock(return_value=(self.pin, 'queued'))))
        self.runtime = SimpleNamespace(_current=Mock(return_value=('published', None)),
                                       catalog_for=lambda _: SimpleNamespace(active_source=lambda: SimpleNamespace(version=self.pin.commit, source_id=self.pin.source_id)))

    def test_exact_reserved_snapshot_job_only(self):
        self.assertEqual(run(self.settings, self.workflow, self.runtime), {'source': self.pin.source_id, 'commit': self.pin.commit, 'result': 'published'})
        self.runtime._current.assert_called_once_with(self.pin)

    def test_missing_reservation_or_changed_head_fails_closed(self):
        self.workflow.catalog.status.return_value = None
        with self.assertRaises(ValueError):
            run(self.settings, self.workflow, self.runtime)
        self.runtime._current.assert_not_called()
        with self.assertRaises(ValueError):
            run({**self.settings, 'FOUNDRY_T41_GIT_SHA': 'b' * 40}, self.workflow, self.runtime)
        self.runtime._current.assert_not_called()
        self.workflow.catalog.status.return_value = (self.pin, 'queued')
        self.runtime._current.return_value = ('superseded', None)
        with self.assertRaisesRegex(ValueError, 'head changed'):
            run(self.settings, self.workflow, self.runtime)
        self.runtime._current.assert_called_once_with(self.pin)
