"""Index the actual default-off worker with the pinned Functions SDK; no host or Azure calls."""

import importlib.util
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch, Mock
from contextlib import contextmanager


class FailureBindingTests(TestCase):
    def load(self, enabled, reconcile=False):
        path = Path(__file__).resolve().parents[1] / 'infra/t23-worker/function_app.py'
        spec = importlib.util.spec_from_file_location('t24_candidate', path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {'FOUNDRY_T24_FAILURES': '1' if enabled else '0',
                                     'FOUNDRY_T25_RECONCILE': '1' if reconcile else '0'}):
            spec.loader.exec_module(module)
            functions = {f.get_function_name(): json.loads(f.get_function_json()) for f in module.app.get_functions()}
        self.module = module
        return functions

    def test_failure_features_default_off_and_bindings_index_with_sdk(self):
        disabled = self.load(False)
        self.assertFalse(any(name.startswith('t24_') for name in disabled))
        enabled = self.load(True)
        self.assertTrue({'t24_publish_pdf', 't24_terminal', 't24_replay_pdf',
                         't24_replay_outbox', 't24_dead_letter'} <= set(enabled))
        binding, = [b for b in enabled['t24_dead_letter']['bindings'] if b['type']=='blobTrigger']
        self.assertEqual((binding['path'], binding['connection']), ('eventgrid-failed/{name}', 'FoundryDeadLetters'))
        self.assertFalse(any(b['type']=='httpTrigger' for f in enabled.values() for b in f['bindings']))
        timer, = [b for b in enabled['t24_replay_outbox']['bindings'] if b['type']=='timerTrigger']
        self.assertEqual(timer['schedule'], '*/30 * * * * *')

    def test_reconciliation_timer_default_off_and_requires_failure_recovery(self):
        self.assertNotIn('t25_reconcile', self.load(True))
        enabled = self.load(True, True)
        timer, = [b for b in enabled['t25_reconcile']['bindings'] if b['type']=='timerTrigger']
        self.assertEqual(timer['schedule'], '0 */5 * * * *')
        self.assertFalse(any(b['type']=='httpTrigger' for f in enabled.values() for b in f['bindings']))
        with self.assertRaises(ValueError):
            self.load(False, True)

    def test_actual_queue_registration_routes_both_event_types_through_reconciliation(self):
        self.load(True, True)
        controller = Mock()
        from foundry_rag.durable_pdf_worker import PdfJobRef
        ref = PdfJobRef('a' * 64, 'b' * 64)
        controller.event.side_effect = [ref, None]
        @contextmanager
        def services():
            yield (None, None, None, None, {'FOUNDRY_T25_RECONCILE': '1'}, ())
        with patch.object(self.module, 'services', services), patch.object(self.module, 'reconciler', return_value=controller):
            result = self.module.registrations(json.dumps([
                {'eventType': 'Microsoft.Storage.BlobCreated'},
                {'eventType': 'Microsoft.Storage.BlobDeleted'},
            ]).encode())
        self.assertEqual(result, (ref,))
        self.assertEqual(controller.event.call_count, 2)
        with self.assertRaises(ValueError):
            self.module.reconciliation_events(b'[]', controller)
