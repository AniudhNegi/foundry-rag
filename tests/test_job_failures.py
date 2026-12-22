"""Synthetic T24 flow with real SQLite persistence and conditional Cosmos wire semantics."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.blob_ingress import CosmosIngressStore, Enrollment, source_id
from foundry_rag.contracts import digest, Modality, SourceVersion, SourceState
from foundry_rag.cosmos_publication import CatalogError
from foundry_rag.durable_pdf_worker import PdfJobRef, run_publication, queue_refs
from foundry_rag.failure_api import failure_routes
from foundry_rag.failure_worker import consume_dead_letter, drain_replays, traced_attempt, tracked_orchestration
from foundry_rag.job_failures import FailureJournal, FailureQuery, ReplayConflict, eligible, worker_journal
from foundry_rag.entra_api import EntraAccessTokens
from foundry_rag.source_access import CosmosSourceAccess
from test_pdf_checkpoints import Clockwork
from pdf_browser_fixture import make_pdf
from foundry_rag.pdf_ingestion import extract_pdf
from cryptography.hazmat.primitives.asymmetric import rsa
from datetime import datetime, timedelta, timezone
import jwt


class WireDatabase:
    """Tests the production adapter through HTTP-shaped CAS requests, not a dict journal."""
    endpoint = "https://fixture.documents.azure.com"

    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS docs (part TEXT, id TEXT, body TEXT, rev INT, PRIMARY KEY(part,id))')
        self.db.commit()
        self.lock = Lock()

    def get_token(self):
        return "synthetic"

    def failure_query(self, query, partition):
        with self.lock:
            rows = [(json.loads(r[0]), r[1]) for r in self.db.execute(
                'SELECT body,rev FROM docs' + (' WHERE part=?' if partition else ''),
                (partition,) if partition else ())]
        rows = [(row, revision) for row, revision in rows if row.get('kind') == 't24_failure'
                and (partition or row['phase'] in ('pending', 'dispatched'))]
        return iter([row for row, _ in sorted(rows, key=lambda item:item[1], reverse=bool(partition))][:20])

    def request(self, method, url, headers, body):
        with self.lock:
            part = json.loads(headers.get('x-ms-documentdb-partitionkey', '[null]'))[0]
            if headers.get('x-ms-documentdb-isquery') == 'true':
                if part:
                    assert headers['x-ms-consistency-level'] == 'Strong'
                values = [json.loads(r[0]) for r in self.db.execute('SELECT body FROM docs' +
                           (' WHERE part=?' if part else ''), (part,) if part else ())]
                values = [r for r in values if r.get('kind') == 't24_failure' and
                          (part or r['phase'] in ('pending', 'dispatched'))]
                return 200, {'Documents': values[:20]}
            if method == 'GET':
                assert headers['x-ms-consistency-level'] == 'Strong'
                row = self.db.execute('SELECT body FROM docs WHERE part=? AND id=?',
                                      (part, url.rsplit('/', 1)[1])).fetchone()
                return (200, json.loads(row[0])) if row else (404, None)
            data = json.loads(body)
            assert part == data['sourceKey']
            self.db.execute('BEGIN IMMEDIATE')
            old = self.db.execute('SELECT body,rev FROM docs WHERE part=? AND id=?', (part, data['id'])).fetchone()
            if method == 'POST' and old:
                self.db.rollback()
                return 409, None
            if method == 'PUT' and (not old or headers.get('If-Match') != json.loads(old[0])['_etag']):
                self.db.rollback()
                return 412, None
            rev = old[1] + 1 if old else 1
            data['_etag'] = '"' + str(rev) + '"'
            self.db.execute('INSERT OR REPLACE INTO docs VALUES (?,?,?,?)', (part, data['id'], json.dumps(data), rev))
            self.db.commit()
            return (200 if method == 'PUT' else 201), data


class FailureTests(TestCase):
    tenant = '11111111-1111-1111-1111-111111111111'
    reader = '44444444-4444-4444-4444-444444444444'
    operator = '55555555-5555-5555-5555-555555555555'
    audience = '22222222-2222-2222-2222-222222222222'
    client = '33333333-3333-3333-3333-333333333333'

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.path = str(Path(self.temp.name) / 'state.sqlite')
        self.wire = WireDatabase(self.path)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: self.wire.db.close())
        self.store = CosmosIngressStore(self.wire)
        self.journal = FailureJournal(self.store)
        self.name = 'manuals/' + 'a' * 32 + '.pdf'
        self.source = source_id('fixture', self.name)
        part = digest('source', self.tenant, self.source)
        job_id = digest(digest(self.tenant, self.source, 'version1'), 'pipeline1')
        self.ref = PdfJobRef(part, job_id)
        self.job = dict(id=job_id, sourceKey=part, tenant=self.tenant, source=self.source,
                        collection='manuals', policy='readers', version='version1', pipeline='pipeline1',
                        account='fixture', container='inputs', name=self.name, etag='etag1', status='queued')
        self.store.create('jobs', self.job)
        self.entry = Enrollment(self.tenant, 'manuals', 'manuals/', 'readers')
        self.props = SimpleNamespace(version_id='version1', etag='"etag1"')
        self.blobs = SimpleNamespace(account_name='fixture', get_blob_client=lambda *args: SimpleNamespace(
            get_blob_properties=lambda: self.props))
        self.revoked = False
        self.visible = True
        self.binding = {**self.job, 'status': 'queued'}
        self.access = SimpleNamespace(
            source_binding=lambda *_: self.binding,
            open_catalog=lambda *_: SimpleNamespace(is_revoked=lambda: self.revoked),
            allowed=lambda user, collection, source: self.visible and user.tenant_id == self.tenant
                and collection == 'manuals' and source == self.source,
            can_replay=lambda user, *_: user.object_id == self.operator,
        )

    def allowed(self, ref):
        return eligible(ref, store=self.store, access=self.access, blobs=self.blobs,
                        entries=(self.entry,), pipeline='pipeline1')

    def test_malformed_pdf_persists_then_corrected_processing_unit_replays_with_same_trace(self):
        version = SourceVersion(self.tenant, self.source, 'version1', 'readers', Modality.PDF)
        def malformed(*_):
            with self.assertLogs('pypdf', level='WARNING'):
                return extract_pdf(b'%PDF-1.7\nsynthetic malformed content', version)
        kwargs = dict(store=self.store, entries=(self.entry,), pipeline='pipeline1',
                      source_binding=lambda *_: True)
        spans = []
        result = traced_attempt(self.ref, 0, 0, self.journal,
                                lambda: run_publication(self.ref, processor=malformed, **kwargs), spans.append)
        row = self.journal.finish(self.ref, 0, result)
        self.assertEqual((row['phase'], row['reason']), ('failed', 'invalid_document'))
        self.assertNotIn('synthetic malformed content', json.dumps(row))
        self.wire.db.close()
        self.wire = WireDatabase(self.path)
        self.store = CosmosIngressStore(self.wire)
        self.journal = FailureJournal(self.store)
        self.assertEqual(self.journal.read(self.ref)['reason'], 'invalid_document')
        self.journal.replay(self.ref, 0)
        # Immutable malformed bytes remain malformed: replay cannot silently substitute a file.
        again = traced_attempt(self.ref, 1, 0, self.journal,
                               lambda: run_publication(self.ref, processor=malformed, **{**kwargs, 'store': self.store}), spans.append)
        self.journal.finish(self.ref, 1, again)
        self.assertEqual(self.journal.read(self.ref)['phase'], 'failed')
        self.assertEqual({s['trace_id'] for s in spans}, {row['trace_id']})

        # Corrected document bytes are a NEW registered version, never a swap under the old job.
        new_id = digest(digest(self.tenant, self.source, 'version2'), 'pipeline1')
        ref = PdfJobRef(self.ref.source_key, new_id)
        corrected_job = {**self.job, 'id': new_id, 'version': 'version2'}
        self.store.create('jobs', corrected_job)
        self.journal.finish(ref, 0, {'state': 'failed', 'reason': 'provider_rejected'})
        self.journal.replay(ref, 0)
        raw = make_pdf('Synthetic recovered evidence')
        chunks = extract_pdf(raw, replace(version, version='version2'))
        published = []
        def fixed(*_):
            published.extend(chunks)
            return 'published'
        replay_spans = []
        result = traced_attempt(ref, 1, 0, self.journal,
                                lambda: run_publication(ref, processor=fixed, **{**kwargs, 'store': self.store}), replay_spans.append)
        saved = self.journal.finish(ref, 1, result)
        self.assertEqual(saved['phase'], 'ready')
        self.assertTrue(published)
        self.assertEqual({s['trace_id'] for s in replay_spans}, {saved['trace_id']})
        self.journal.finish(ref, 0, {'state': 'failed', 'reason': 'provider_rejected'})
        self.assertEqual(self.journal.read(ref)['phase'], 'ready')
        self.assertEqual(self.journal.read(self.ref)['phase'], 'failed')
        self.t41_evidence = [{'expected_source_version': 'version1', 'observed_outcome': 'immutable_invalid_version_failed',
                              'traces': [{field: r[field] for field in ('trace_id', 'stage', 'version_key', 'outcome')}
                                         for r in spans]},
                             {'expected_source_version': 'version2', 'observed_outcome': 'corrected_new_version_replayed_ready',
                              'traces': [{field: r[field] for field in ('trace_id', 'stage', 'version_key', 'outcome')}
                                         for r in replay_spans]}]

    def test_concurrent_duplicate_replay_and_start_before_ack_recover_once(self):
        self.journal.finish(self.ref, 0, {'state': 'failed', 'reason': 'provider_rejected'})
        values = []
        def replay():
            values.append(self.journal.replay(self.ref, 0)['generation'])
        threads = [Thread(target=replay) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(values, [1] * 8)
        starts = {}
        async def status(key):
            return starts.get(key)
        async def start(operation, key, payload):
            self.assertEqual(operation, 't24_replay_pdf')
            self.assertNotIn(key, starts)
            starts[key] = SimpleNamespace(runtime_status='Running')
            raise TimeoutError('lost acknowledgement')
        client = SimpleNamespace(get_status=status, start_new=start)
        with self.assertRaises(TimeoutError):
            asyncio.run(drain_replays(self.journal, client, self.allowed))
        self.assertEqual(self.journal.read(self.ref)['phase'], 'pending')
        asyncio.run(drain_replays(self.journal, client, self.allowed))
        self.assertEqual(len(starts), 1)
        self.assertEqual(self.journal.read(self.ref)['phase'], 'dispatched')
        item = next(iter(starts.values()))
        item.runtime_status = 'Failed'
        asyncio.run(drain_replays(self.journal, client, self.allowed))
        self.assertEqual(self.journal.read(self.ref)['phase'], 'failed')

    def test_dead_letter_duplicate_and_quarantine_never_store_event_contents(self):
        base = 'https://fixture.blob.core.windows.net/inputs'
        raw = json.dumps({'eventType': 'Microsoft.Storage.BlobCreated',
                          'subject': '/blobServices/default/containers/inputs/blobs/'+self.name,
                          'data': {'url': base+'/'+self.name, 'eTag': '"etag1"'}}).encode()
        container = SimpleNamespace(url=base, list_blobs=lambda **_: [
            SimpleNamespace(name=self.name, etag='"etag1"', version_id='version1')])
        blobs = SimpleNamespace(account_name='fixture', get_container_client=lambda _: container)
        def register(body):
            return queue_refs(body, blobs=blobs, entries=(self.entry,), store=self.store, pipeline='pipeline1')
        for _ in range(2):
            self.assertEqual(consume_dead_letter(raw, register=register, journal=self.journal,
                                               store=self.store), {'associated_jobs': 1})
        self.assertEqual(self.journal.read(self.ref)['reason'], 'event_delivery_failed')
        raw = b'{"private": "synthetic-canary"}'
        def reject(_): raise ValueError('synthetic-private-error')
        consume_dead_letter(raw, register=reject, journal=self.journal, store=self.store)
        all_rows = str(self.wire.db.execute('SELECT body FROM docs').fetchall())
        self.assertNotIn('synthetic-canary', all_rows)
        self.assertNotIn('synthetic-private-error', all_rows)
        before = self.wire.db.execute('SELECT COUNT(*) FROM docs').fetchone()[0]
        consume_dead_letter(raw, register=reject, journal=self.journal, store=self.store)
        self.assertEqual(self.wire.db.execute('SELECT COUNT(*) FROM docs').fetchone()[0], before)

    def test_late_dead_letter_cannot_mark_published_version_failed(self):
        source = SourceVersion(self.tenant, self.source, 'version1', 'readers', Modality.PDF, SourceState.ACTIVE)
        access = SimpleNamespace(source_binding=lambda *_: self.binding,
                                 open_catalog=lambda *_: SimpleNamespace(active_manifest=lambda: (source, 'embedding', {'id'})))
        journal = worker_journal(self.store, access)
        row = journal.finish(self.ref, 0, {'state': 'failed', 'reason': 'event_delivery_failed'})
        self.assertEqual(row['phase'], 'ready')
        self.assertEqual(journal.finish(self.ref, 0, {'state': 'failed'})['phase'], 'ready')

    def test_native_query_scopes_partition_and_enables_cross_partition_only_for_worker(self):
        client, factory = Mock(), Mock()
        factory.return_value = client
        container = client.get_database_client.return_value.get_container_client.return_value
        container.query_items.return_value = iter([])
        scan = FailureQuery(self.wire.endpoint, 'synthetic-credential', client_factory=factory)
        list(scan('SELECT TOP 20 * FROM c', self.ref.source_key))
        self.assertEqual(container.query_items.call_args.kwargs,
                         {'query':'SELECT TOP 20 * FROM c', 'max_item_count':20,
                          'partition_key':self.ref.source_key})
        list(scan('SELECT TOP 20 * FROM c', None))
        self.assertEqual(container.query_items.call_args.kwargs,
                         {'query':'SELECT TOP 20 * FROM c', 'max_item_count':20,
                          'enable_cross_partition_query':True})
        scan.close()
        client.close.assert_called_once()
        with self.assertRaises(ValueError):
            FailureQuery('https://untrusted.example', 'synthetic-credential', client_factory=factory)

    def test_stale_version_wrong_policy_and_revocation_prevent_dispatch(self):
        self.assertTrue(self.allowed(self.ref))
        self.props.version_id = 'version2'
        self.assertFalse(self.allowed(self.ref))
        self.props.version_id = 'version1'
        self.props.etag = '"changed"'
        self.assertFalse(self.allowed(self.ref))
        self.props.etag = '"etag1"'
        self.revoked = True
        self.assertFalse(self.allowed(self.ref))
        self.revoked = False
        self.binding = {**self.binding, 'policy': 'different'}
        self.assertFalse(self.allowed(self.ref))
        self.journal.finish(self.ref, 0, {'state': 'failed', 'reason': 'provider_rejected'})
        self.journal.replay(self.ref, 0)
        async def start(*_): self.fail('must not dispatch revoked or changed source')
        asyncio.run(drain_replays(self.journal, SimpleNamespace(start_new=start), self.allowed))
        self.assertEqual(self.journal.read(self.ref)['reason'], 'job_not_enrolled')

    def test_signed_api_operator_only_scope_and_idempotency(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        readers = EntraAccessTokens(self.tenant, self.audience, [self.client], select_key=lambda _: key.public_key())
        writers = EntraAccessTokens(self.tenant, self.audience, [self.client], select_key=lambda _: key.public_key(), scope='Sources.Write')
        self.store.create('sources', {**self.binding, 'id': self.ref.source_key})
        for subject in (self.reader, self.operator):
            for purpose in ('reader', 'operator') if subject == self.operator else ('reader',):
                grant = digest(purpose, self.tenant, 'manuals', subject)
                self.store.create('sources', dict(id=grant, sourceKey=grant, tenant=self.tenant,
                                                  collection='manuals', subject=subject, policies=['readers']))
        access = CosmosSourceAccess(self.wire.endpoint, self.wire.get_token, request=self.wire.request)
        app = failure_routes(lambda env, start: [], readers=readers, writers=writers,
                             access=access, journal=self.journal, replay_allowed=self.allowed)
        self.journal.finish(self.ref, 0, {'state': 'failed', 'reason': 'provider_rejected'})
        base = '/v1/collections/manuals/sources/' + self.source + '/failures'
        def call(user, method='GET', source_path=base, scope='Sources.Read Sources.Write', body=None, **claims):
            now = datetime.now(timezone.utc)
            token = jwt.encode({'iss': readers.issuer, 'aud': self.audience, 'tid': self.tenant,
                                'oid': user, 'azp': self.client, 'ver': '2.0', 'scp': scope,
                                'nbf': now-timedelta(minutes=1), 'iat': now-timedelta(minutes=1),
                                'exp': now+timedelta(minutes=5), **claims},
                               key, algorithm='RS256', headers={'kid': 'synthetic'})
            data = json.dumps(body or {}).encode()
            responses = []
            result = app({'PATH_INFO': source_path, 'REQUEST_METHOD': method,
                          'HTTP_AUTHORIZATION': 'Bearer '+token, 'CONTENT_TYPE': 'application/json',
                          'CONTENT_LENGTH': str(len(data)), 'wsgi.input': BytesIO(data)},
                         lambda code, headers: responses.append(code))
            return responses[0], json.loads(b''.join(result))
        code, listing = call(self.reader)
        self.assertEqual(code, '200 OK')
        self.assertFalse(listing['can_replay'])
        path = base + '/' + self.ref.job_id + '/replay'
        self.assertEqual(call(self.reader, 'POST', path, body={'generation': 0})[0], '403 Forbidden')
        self.assertEqual(call(self.operator, 'POST', path, scope='Sources.Read', body={'generation': 0})[0], '401 Unauthorized')
        self.assertEqual(call(self.operator, tid='66666666-6666-6666-6666-666666666666')[0], '401 Unauthorized')
        self.assertEqual(call('77777777-7777-7777-7777-777777777777')[0], '404 Not Found')
        self.assertEqual(call(self.operator, source_path=base.replace(self.source, 'f'*64))[0], '404 Not Found')
        self.props.version_id = 'version2'
        self.assertEqual(call(self.operator, 'POST', path, body={'generation': 0})[0], '409 Conflict')
        self.props.version_id = 'version1'
        first = call(self.operator, 'POST', path, body={'generation': 0})
        self.assertEqual(first[0], '202 Accepted')
        self.assertEqual(call(self.operator, 'POST', path, body={'generation': 0}), first)
        publication_key = digest(self.tenant, self.source)
        self.store.create('publication', dict(id=publication_key, sourceKey=publication_key,
                                               revoked=True, staged=None, active=None))
        self.assertEqual(call(self.operator)[0], '404 Not Found')
        self.assertEqual(call(self.operator, 'POST', path, body={'generation': 0})[0], '404 Not Found')

    def test_operator_grant_is_distinct_from_upload_permission(self):
        key = digest('operator', self.tenant, 'manuals', self.operator)
        record = dict(id=key, sourceKey=key, tenant=self.tenant, collection='manuals',
                      subject=self.operator, policies=['readers'])
        self.store.create('sources', record)
        access = CosmosSourceAccess(self.wire.endpoint, self.wire.get_token, request=self.wire.request)
        # Fixture table is shared; production URIs select the sources container.
        self.assertTrue(access.can_replay(SimpleNamespace(tenant_id=self.tenant, object_id=self.operator), 'manuals', 'readers'))
        self.assertFalse(access.can_replay(SimpleNamespace(tenant_id=self.tenant, object_id=self.reader), 'manuals', 'readers'))

    def test_tracked_orchestration_persists_terminal_before_return_and_honors_retry(self):
        clock = Clockwork(self.ref.job_id)
        clock.get_input = self.ref.payload
        run = tracked_orchestration(clock)
        name, payload = next(run)
        self.assertEqual(name, 't24_publish_pdf')
        deadline = run.send({'state': 'transient', 'retry_after': 4})
        self.assertGreaterEqual((deadline-clock.current_utc_datetime).total_seconds(), 4)
        self.assertEqual(run.send(None)[0], 't24_publish_pdf')
        name, payload = run.send({'state': 'failed', 'reason': 'invalid_document'})
        self.assertEqual(name, 't24_terminal')
        saved = self.journal.finish(self.ref, payload['generation'], payload['outcome'])
        with self.assertRaises(StopIteration): run.send({'state': saved['phase']})
        self.assertEqual(self.journal.read(self.ref)['phase'], 'failed')
        with self.assertRaises(ReplayConflict): self.journal.replay(self.ref, 3)
        with self.assertRaises(ReplayConflict): self.journal.replay(self.ref, True)

    def test_t41_video_pending_replay_keeps_generation_and_terminal_after_poll_budget(self):
        clock = Clockwork(self.ref.job_id)
        clock.get_input = self.ref.payload
        run = tracked_orchestration(clock)
        name, payload = next(run)
        self.assertEqual((name, payload['generation'], payload['attempt']), ('t24_publish_pdf', 0, 0))
        for _ in range(12):
            wake = run.send({'state': 'provider_pending', 'retry_after': 30})
            self.assertEqual((wake - clock.current_utc_datetime).total_seconds(), 30)
            name, payload = run.send(None)
            self.assertEqual((name, payload['generation'], payload['attempt']), ('t24_publish_pdf', 0, 0))
        name, payload = run.send({'state': 'provider_pending', 'retry_after': 30})
        self.assertEqual((name, payload['outcome']), ('t24_terminal', {'state': 'failed', 'reason': 'retry_budget'}))
