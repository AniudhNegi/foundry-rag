"""Exercise actual Functions bindings, WSGI HTTP transport and Service Bus SDK envelopes offline."""

from contextlib import contextmanager
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.request import Request, build_opener, ProxyHandler
from wsgiref.simple_server import make_server, WSGIRequestHandler

import azure.functions as func

from foundry_rag import github_runtime
from foundry_rag.github_webhook import webhook_app
import test_github_webhook as webhook_fixture


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class GitHubRuntimeTests(TestCase):
    def test_default_off_candidate_and_actual_sdk_binding_contract(self):
        path = Path(__file__).resolve().parents[1] / 'infra/t26-github/function_app.py'
        for enabled in (False, True):
            spec = importlib.util.spec_from_file_location('t26_candidate', path)
            module = importlib.util.module_from_spec(spec)
            with patch.dict(os.environ, {'FOUNDRY_T26_GITHUB': '1' if enabled else '0'}):
                spec.loader.exec_module(module)
            if not enabled:
                self.assertEqual(len(module.app._function_builders), 0)
                continue
            bindings = {f.get_function_name(): json.loads(f.get_function_json()) for f in module.app.get_functions()}
            http, = [b for b in bindings['github_webhook']['bindings'] if b['type'] == 'httpTrigger']
            self.assertEqual(http['route'], 'hooks/github')
            self.assertEqual(http['methods'], ['POST'])
            self.assertEqual(http['authLevel'].lower(), 'anonymous')  # HMAC authenticates this separate route.
            timer, = [b for b in bindings['github_outbox']['bindings'] if b['type'] == 'timerTrigger']
            self.assertEqual(timer['schedule'], '*/30 * * * * *')

    def test_real_loopback_http_and_actual_functions_wsgi_bridge_persist_the_same_job(self):
        fixture = webhook_fixture.GitHubWebhookTests('test_valid_signed_event_duplicate_and_restart_keep_one_durable_job_and_redact_payload')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        app = webhook_app(fixture.mappings, fixture.outbox, lambda: [fixture.secret])
        raw = json.dumps(fixture.payload).encode()
        headers = {'Content-Type': 'application/json', 'X-GitHub-Event': 'push',
                   'X-GitHub-Delivery': fixture.delivery,
                   'X-Hub-Signature-256': 'sha256=' + hmac.new(fixture.secret.encode(), raw, hashlib.sha256).hexdigest()}
        server = make_server('127.0.0.1', 0, app, handler_class=QuietHandler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = 'http://127.0.0.1:' + str(server.server_port) + '/hooks/github'
            opener = build_opener(ProxyHandler({}))
            with opener.open(Request(url, raw, headers=headers), timeout=5) as response:
                self.assertEqual(response.status, 202)
                saved = json.load(response)
            self.assertEqual(fixture.outbox.read(saved['job_id'])['phase'], 'pending')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        @contextmanager
        def services(settings):
            yield fixture.mappings, fixture.outbox, lambda: [fixture.secret], None
        with patch.object(github_runtime, 'services', services):
            response = github_runtime.receive(func.HttpRequest('POST', 'https://fixture.example/hooks/github',
                headers=headers, body=raw), Mock(), {})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(json.loads(response.get_body())['job_id'], saved['job_id'])
        self.assertEqual(len(list(fixture.pending())), 1)
        with patch.object(github_runtime, 'services', services):
            response = github_runtime.receive(func.HttpRequest('POST', 'https://fixture.example/hooks/github',
                headers={**headers, 'X-Hub-Signature-256': 'sha256=' + '0' * 64}, body=raw), Mock(), {})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(len(list(fixture.pending())), 1)

    def test_receiver_does_not_open_the_timer_only_cosmos_scan(self):
        settings = {'FOUNDRY_T26_GITHUB': '1', 'AZURE_CLIENT_ID': 'fixture', 'FOUNDRY_GITHUB_APP_ID': '100',
                    'FOUNDRY_COSMOS_ENDPOINT': 'https://fixture.documents.azure.com',
                    'FOUNDRY_GITHUB_WEBHOOK_SECRET_REFS': 'https://fixturevault.vault.azure.net/secrets/hook/' + 'a' * 32}
        with patch.object(github_runtime, 'worker_identity'), patch.object(github_runtime, 'FailureQuery') as scan:
            with github_runtime.services(settings) as (_, outbox, _, _):
                self.assertIsNone(outbox.scan)
            scan.assert_not_called()
            with github_runtime.services(settings, scan_jobs=True) as (_, outbox, _, _):
                self.assertIsNotNone(outbox.scan)
            scan.assert_called_once()
            scan.return_value.close.assert_called_once()

    def test_worker_identity_is_reused_and_network_attempts_are_bounded(self):
        github_runtime.worker_identity.cache_clear()
        self.addCleanup(github_runtime.worker_identity.cache_clear)
        with patch.object(github_runtime, 'ManagedIdentityCredential') as factory:
            self.assertIs(github_runtime.worker_identity('fixture'), github_runtime.worker_identity('fixture'))
            factory.assert_called_once_with(client_id='fixture', connection_timeout=2, read_timeout=3, retry_total=0)

    def test_actual_servicebus_message_contains_only_opaque_ids_and_stable_trace(self):
        key, trace = 'a' * 64, 'b' * 32
        outbox = Mock()
        def drain(mappings, send):
            send(key, trace)
            return 1
        outbox.drain.side_effect = drain
        @contextmanager
        def services(settings, *, scan_jobs=False):
            self.assertTrue(scan_jobs)
            yield Mock(), outbox, Mock(), Mock()
        sender = Mock()
        class Client:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def get_queue_sender(self, name):
                self.name = name
                return self
            def send_messages(self, message): sender(message)
        context = Client()
        with patch.object(github_runtime, 'services', services), patch.object(github_runtime, 'ServiceBusClient', return_value=context):
            count = github_runtime.drain({'FOUNDRY_SERVICEBUS_NAMESPACE': 'fixture.servicebus.windows.net'})
        self.assertEqual(count, 1)
        self.assertEqual(context.name, 'github-sync')
        message = sender.call_args.args[0]
        self.assertEqual(json.loads(b''.join(message.body)), {'source_key': key, 'job_id': key})
        self.assertEqual(message.message_id, key)
        self.assertEqual(message.application_properties, {'traceparent': '00-' + trace + '-0000000000000001-01'})
