"""Synthetic signed events persisted via the production Cosmos adapter before acknowledgment."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import hmac
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from foundry_rag.blob_ingress import CosmosIngressStore
from foundry_rag.cosmos_publication import CatalogError
from foundry_rag.github_webhook import (
    GitHubOutbox, InstallationMap, mapping_records, webhook_app, branch_name,
)
from foundry_rag.source_access import CosmosSourceAccess
from test_job_failures import WireDatabase


class GitHubWebhookTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'outbox.sqlite')
        self.wire = WireDatabase(self.path)
        self.addCleanup(self.wire.db.close)
        self.access = CosmosSourceAccess(self.wire.endpoint, self.wire.get_token, request=self.wire.request)
        self.store = CosmosIngressStore(self.access)
        self.install, self.repo = mapping_records(100, 200, 300, 400, 'tenant-one', 'code', 'developers', 'main')
        for row in (self.install, self.repo):
            self.store.create('sources', row)
        self.mappings = InstallationMap(self.access, 100)
        self.outbox = GitHubOutbox(self.store, scan=self.pending)
        self.secret = 'synthetic-webhook-secret-' + 'a' * 32
        self.app = webhook_app(self.mappings, self.outbox, lambda: [self.secret])
        self.delivery = str(uuid4())
        self.payload = {'installation': {'id': 200}, 'repository': {'id': 300, 'owner': {'id': 400}},
                        'ref': 'refs/heads/main', 'after': 'a' * 40, 'deleted': False,
                        'head_commit': {'message': 'PRIVATE-CANARY document contents'},
                        'token': 'PRIVATE-CANARY untrusted token', 'tenant': 'attacker',
                        'collection': 'admin', 'policy': 'everyone',
                        'clone_url': 'https://attacker.invalid/never-fetch'}

    def committed_jobs(self):
        # The fixture shares one SQLite connection across delivery threads. Use the
        # wire adapter's lock for out-of-band inspection as well as for writes.
        with self.wire.lock:
            rows = [json.loads(r[0]) for r in self.wire.db.execute('SELECT body FROM docs')]
        return [r for r in rows if r.get('kind') == 't26_github']

    def pending(self):
        return iter([r for r in self.committed_jobs() if r['phase'] == 'pending'])

    def call(self, *, raw=None, payload=None, signature=None, delivery=None, event='push', extra=None, app=None):
        raw = raw if raw is not None else json.dumps(payload or self.payload).encode()
        env = {'PATH_INFO': '/hooks/github', 'REQUEST_METHOD': 'POST', 'CONTENT_LENGTH': str(len(raw)),
               'CONTENT_TYPE': 'application/json', 'wsgi.input': BytesIO(raw), 'HTTP_X_GITHUB_EVENT': event,
               'HTTP_X_GITHUB_DELIVERY': delivery or self.delivery,
               'HTTP_X_HUB_SIGNATURE_256': signature or 'sha256=' + hmac.new(self.secret.encode(), raw, sha256).hexdigest()}
        env.update(extra or {})
        statuses = []
        def acknowledged(status, headers):
            if status.startswith('202'):
                # The acknowledgment callback itself must observe the committed job.
                if event == 'push' and (payload or self.payload).get('ref') == 'refs/heads/main':
                    if (payload or self.payload).get('repository', {}).get('id') == 300:
                        self.assertTrue(self.committed_jobs())
            statuses.append((int(status[:3]), dict(headers)))
        body = b''.join((app or self.app)(env, acknowledged))
        return statuses[0][0], json.loads(body), statuses[0][1]

    def test_valid_signed_event_duplicate_and_restart_keep_one_durable_job_and_redact_payload(self):
        code, response, headers = self.call()
        self.assertEqual(code, 202)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(self.call()[1], response)
        rows = list(self.pending())
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['tenant'], rows[0]['collection'], rows[0]['policy'], rows[0]['commit']),
                         ('tenant-one', 'code', 'developers', 'a' * 40))
        serialized = json.dumps(rows)
        self.assertNotIn('PRIVATE-CANARY', serialized)
        self.assertNotIn(self.secret, serialized)
        self.assertNotIn('attacker', serialized)
        wire = WireDatabase(self.path)
        try:
            restored = GitHubOutbox(CosmosIngressStore(wire))
            self.assertEqual(restored.read(response['job_id'])['trace_id'], response['trace_id'])
        finally:
            wire.db.close()

    def test_concurrent_deliveries_create_one_job(self):
        def submit(_):
            return self.call()[0]
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(list(pool.map(submit, range(16))), [202] * 16)
        self.assertEqual(len(list(self.pending())), 1)

    def test_invalid_signature_or_tamper_never_creates_a_job(self):
        original = json.dumps(self.payload).encode()
        signature = 'sha256=' + hmac.new(self.secret.encode(), original, sha256).hexdigest()
        self.assertEqual(self.call(raw=original + b' ', signature=signature)[0], 401)
        self.assertEqual(self.call(signature='sha1=' + 'a' * 40)[0], 401)
        self.assertEqual(self.call(signature='sha256=' + '0' * 64)[0], 401)
        self.assertEqual(list(self.pending()), [])

    def test_body_bounds_duplicate_fields_unselected_repo_branch_and_cross_installation(self):
        self.assertEqual(self.call(extra={'CONTENT_LENGTH': str(1024 * 1024 + 1)})[0], 413)
        self.assertEqual(self.call(raw=b'{"installation":{},"installation":{}}')[0], 400)
        self.assertEqual(self.call(delivery='not-a-delivery')[0], 400)
        self.assertEqual(self.call(event='workflow_run')[0], 400)
        for path, value in [('installation', {'id': 999}), ('repository', {'id': 301, 'owner': {'id': 400}})]:
            payload = {**self.payload, path: value}
            self.assertEqual(self.call(payload=payload)[0], 403)
        payload = {**self.payload, 'ref': 'refs/heads/other'}
        self.assertEqual(self.call(payload=payload)[:2], (202, {'state': 'ignored'}))
        self.assertEqual(list(self.pending()), [])

    def test_redelivery_reuses_persisted_job_without_another_create(self):
        code, first, _ = self.call()
        self.assertEqual(code, 202)
        with patch.object(self.store, 'create', side_effect=AssertionError('duplicate write')):
            code, replay, _ = self.call()
            self.assertEqual((code, replay['job_id'], replay['trace_id']),
                             (202, first['job_id'], first['trace_id']))
            self.assertEqual(self.call(payload={**self.payload, 'after': 'b' * 40})[0], 403)
        self.assertEqual(len(list(self.pending())), 1)

    def test_same_delivery_with_different_signed_body_is_refused(self):
        self.assertEqual(self.call()[0], 202)
        payload = {**self.payload, 'after': 'b' * 40}
        self.assertEqual(self.call(payload=payload)[0], 403)
        self.assertEqual(len(list(self.pending())), 1)

    def test_storage_failure_is_not_acknowledged_and_errors_are_redacted(self):
        with patch.object(self.store, 'create', side_effect=CatalogError('PRIVATE-CANARY ' + self.secret)):
            code, result, _ = self.call()
        self.assertEqual((code, result), (503, {'error': 'webhook_unavailable'}))
        self.assertEqual(list(self.pending()), [])
        app = webhook_app(self.mappings, self.outbox, lambda: (_ for _ in ()).throw(RuntimeError('PRIVATE-CANARY')))
        self.assertEqual(self.call(app=app)[0], 503)

    def test_rotation_branch_delete_and_lifecycle_envelopes(self):
        app = webhook_app(self.mappings, self.outbox, lambda: ['other-synthetic-secret-' + 'b' * 32, self.secret])
        self.assertEqual(self.call(app=app)[0], 202)
        deleted = {**self.payload, 'deleted': True, 'after': '0' * 40}
        self.assertEqual(self.call(payload=deleted, delivery=str(uuid4()))[0], 202)
        self.assertEqual({row['action'] for row in self.pending()}, {'sync', 'branch_deleted'})
        lifecycle = {'installation': {'id': 200, 'app_id': 100, 'account': {'id': 400}}, 'action': 'deleted'}
        self.assertEqual(self.call(payload=lifecycle, delivery=str(uuid4()), event='installation')[0], 202)
        self.assertEqual(len(list(self.pending())), 3)
        self.assertEqual(self.call(payload={'hook': {'app_id': 100}}, event='ping')[1], {'state': 'ignored'})

    def test_lost_broker_ack_retry_reuses_message_id_and_stale_mapping_is_canceled(self):
        _, response, _ = self.call()
        sent = []
        def ambiguous(key, trace):
            sent.append((key, trace))
            raise TimeoutError('synthetic lost acknowledgment')
        with self.assertRaises(TimeoutError):
            self.outbox.drain(self.mappings, ambiguous)
        self.assertEqual(self.outbox.read(response['job_id'])['phase'], 'pending')
        self.assertEqual(self.outbox.drain(self.mappings, lambda key, trace: sent.append((key, trace))), 1)
        self.assertEqual(sent[0], sent[1])
        self.assertEqual(self.outbox.read(response['job_id'])['phase'], 'sent')
        self.assertEqual(self.outbox.drain(self.mappings, lambda *_: self.fail('must not resend')), 0)
        self.call(delivery=str(uuid4()))
        with patch.object(self.mappings, 'current', return_value=False):
            self.assertEqual(self.outbox.drain(self.mappings, lambda *_: self.fail('must not dispatch revoked mapping')), 0)
        self.assertEqual(list(self.pending()), [])

    def test_mapping_epoch_must_match_and_branch_names_cannot_be_paths(self):
        self.call()
        row = next(self.pending())
        self.assertTrue(self.mappings.current(row))
        altered = deepcopy(row)
        altered['epoch'] += 1
        self.assertFalse(self.mappings.current(altered))
        for invalid in ('../main', 'main.lock', 'feature//a', 'main@{1}', 'heads\\evil', '/main', 'main\n'):
            with self.assertRaises(ValueError):
                branch_name(invalid)
