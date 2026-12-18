"""T26 exact-scope, wrong-tag and independent-clock cleanup with local ARM fixtures."""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import importlib
from pathlib import Path
import sys
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
watchdog = importlib.import_module('t26_watchdog')
base = importlib.import_module('t22_watchdog')
sys.path.pop(0)
from test_t22_watchdog import Arm


class T26WatchdogTests(TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.run = watchdog.Run.new('t26abc12', self.start, 'a' * 32, self.start + timedelta(minutes=45),
                                    cleanup_after=timedelta(minutes=45), expire_after=timedelta(minutes=90))
        self.rows = [{'id': f'/subscriptions/{self.run.subscription}/resourceGroups/{self.run.resource_group}'
                      '/providers/Microsoft.Web/sites/fdrt26-t26abc12', 'apiVersion': '2024-11-01'}]
        self.manifest = {'run': asdict(self.run), 'resources': self.rows}
        self.azure = Arm(self.run, self.rows)

    def test_pinned_arming_and_deletion_with_t26_tags(self):
        evidence = base.arm(self.manifest, base.fingerprint(self.manifest), self.azure,
                            self.start - timedelta(seconds=30), run_type=watchdog.Run)
        self.assertEqual(evidence['run_id'], self.run.run_id)
        self.azure.stack = {'id': base.stack_id(self.run), 'tags': {
            'purpose': 'foundry-rag-github-t26', 'smokeRun': self.run.run_id, 'expiresUtc': self.run.expires},
            'properties': {'resources': self.rows, 'provisioningState': 'Succeeded'}}
        self.azure.present.add(self.rows[0]['id'])
        self.assertEqual(base.tick(self.manifest, self.azure, self.start, run_type=watchdog.Run), 'waiting')
        now = watchdog.utc(self.run.watch_at)
        self.assertEqual(base.tick(self.manifest, self.azure, now, run_type=watchdog.Run), 'deleting')
        self.assertEqual(base.tick(self.manifest, self.azure, now, run_type=watchdog.Run), 'verified-absent')
        self.assertEqual(self.azure.deletes[0][0], base.stack_id(self.run))

    def test_t22_manifest_wrong_tags_unknown_inventory_and_wrong_subscription_are_rejected(self):
        with self.assertRaises(ValueError):
            base.validate(self.manifest, base.fingerprint(self.manifest))
        bad = deepcopy(self.manifest)
        bad['run']['subscription'] = 'f' * 36
        with self.assertRaises(ValueError):
            base.validate(bad, base.fingerprint(bad), run_type=watchdog.Run)
        for tags, resources in [({'purpose': 'foundry-rag-synthetic-t22'}, self.rows),
                                ({'purpose': 'foundry-rag-github-t26', 'smokeRun': self.run.run_id,
                                  'expiresUtc': self.run.expires}, self.rows + [{'id': 'unreviewed'}])]:
            self.azure.stack = {'id': base.stack_id(self.run), 'tags': tags,
                                'properties': {'resources': resources}}
            with self.assertRaises(ValueError):
                base.tick(self.manifest, self.azure, watchdog.utc(self.run.watch_at), run_type=watchdog.Run)
        self.assertEqual(self.azure.deletes, [])

    def test_independent_runner_can_retire_only_its_fixed_cleanup_identity_after_absence(self):
        from unittest.mock import Mock
        azure = Mock()
        watchdog.retire_identity(azure)
        method, resource, version = azure.call.call_args.args
        self.assertEqual(method, 'DELETE')
        self.assertTrue(resource.endswith('/userAssignedIdentities/foundry-rag-t26-teardown-id'))
        self.assertEqual(version, '2023-01-31')
