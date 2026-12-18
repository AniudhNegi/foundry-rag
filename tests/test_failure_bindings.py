"""Index the actual default-off worker with the pinned Functions SDK; no host or Azure calls."""

import importlib.util
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch


class FailureBindingTests(TestCase):
    def load(self, enabled):
        path = Path(__file__).resolve().parents[1] / 'infra/t23-worker/function_app.py'
        spec = importlib.util.spec_from_file_location('t24_candidate', path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {'FOUNDRY_T24_FAILURES': '1' if enabled else '0'}):
            spec.loader.exec_module(module)
            functions = {f.get_function_name(): json.loads(f.get_function_json()) for f in module.app.get_functions()}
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
