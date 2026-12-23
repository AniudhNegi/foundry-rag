"""Generated PDFs through Blob reconciliation, real publication adapters and fresh query gates."""

from base64 import b64encode
from copy import deepcopy
from dataclasses import replace
from hashlib import md5
import json
import re
import sqlite3
from time import monotonic_ns
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from azure.core.exceptions import HttpResponseError, ResourceNotFoundError

from foundry_rag.azure_blob import AzureBlob
from foundry_rag.azure_blob_writer import AzureBlobWriter
from foundry_rag.azure_search import AzureSearch, SearchConfig, SearchError
from foundry_rag.azure_search_publication import AzureSearchPublisher
from foundry_rag.blob_ingress import CosmosIngressStore, Enrollment, ingestion_job_id, source_id
from foundry_rag.contracts import SourceVersion, Modality, digest
from foundry_rag.cosmos_publication import CatalogError
from foundry_rag.document_flow import DocumentQuery, ingest_document
from foundry_rag.entra_api import Principal, document_app
from foundry_rag.pdf_ingestion import publish_uploaded_pdf
from foundry_rag.publication import PublicationError
from foundry_rag.reconciliation import BlobReconciler, ReconcileQueries
from foundry_rag.reconcile_cleanup import ArtifactCleaner
from foundry_rag.source_access import CosmosSourceAccess
from test_job_failures import WireDatabase
from pdf_browser_fixture import make_pdf


class ReconciliationTests(TestCase):
    def setUp(self):
        self.wire = WireDatabase(':memory:')
        self.addCleanup(self.wire.db.close)
        self.access = CosmosSourceAccess(self.wire.endpoint, self.wire.get_token, request=self.wire.request)
        self.store = CosmosIngressStore(self.access)
        self.entry = Enrollment('tenant', 'manuals', 'manuals/', 'readers')
        self.name = 'manuals/' + 'a' * 32 + '.pdf'
        self.source = source_id('fixture', self.name)
        self.partition = digest('source', 'tenant', self.source)
        self.user = Principal('tenant', 'viewer')
        key = digest('reader', 'tenant', 'manuals', 'viewer')
        self.grant = dict(id=key, sourceKey=key, tenant='tenant', collection='manuals',
                          subject='viewer', policies=['readers'])
        self.store.create('sources', self.grant)
        self.current = 'v1'
        self.inputs = {'v1': make_pdf('Document D score: 1.29')}
        self.derived = {}
        self.rows = {}
        self.fail_delete = False
        self.fail_write = False
        self.input_failure = None
        self.on_properties = None
        self.fetches = self.model_calls = self.search_calls = self.preview_reads = 0
        self.queries = SimpleNamespace(sources=lambda account: iter(self.records(True)),
                                       jobs=lambda partition: iter(self.records(False, partition)))
        self.blobs = SimpleNamespace(account_name='fixture', get_blob_client=self.client,
                                      get_container_client=self.container)
        config = SearchConfig('https://fixture.search.windows.net', 'chunks-dev', 2, 'fixture-v1')
        self.search_writer = AzureSearchPublisher(config, lambda: 'fixture', post_json=self.post_search)
        self.search_writer.reconciled = True
        self.search = AzureSearch(config, lambda: 'fixture', post_json=self.post_search)
        self.endpoint = 'https://fixture.blob.core.windows.net'
        self.writer = AzureBlobWriter(self.endpoint, 'derived', lambda: 'fixture', put=self.put, get=self.get)
        self.reader = AzureBlob(self.endpoint, frozenset({'derived'}), lambda: 'fixture', get=self.get)
        self.cleaner = ArtifactCleaner(self.blobs, self.search_writer, self.store)
        self.controller = BlobReconciler(self.blobs, [self.entry], self.store, 'pipeline1', self.queries,
                                          cleaner=self.cleaner)
        self.catalog = self.controller._catalog('tenant', self.source)
        self.models = SimpleNamespace(config=SimpleNamespace(dimensions=2), embed=self.embed,
                                      choose_quotes=self.quotes)
        self.query = DocumentQuery(self.catalog, self.search, self.reader, self.models,
                                   lambda version: self.access.can_read(self.user, 'manuals', version))

    def records(self, sources, partition=None):
        values = [json.loads(r[0]) for r in self.wire.db.execute('SELECT body FROM docs')]
        return [r for r in values if r.get('account') == 'fixture' and r.get('container') == 'inputs'
                and (r['id'] == r['sourceKey']) == sources and (partition is None or r['sourceKey'] == partition)
                and 'kind' not in r]

    def container(self, name):
        if name == 'inputs':
            return SimpleNamespace(url=self.endpoint + '/inputs', list_blobs=lambda **kw: iter(
                [SimpleNamespace(name=self.name, is_current_version=True, deleted=False)] if self.current else []))
        self.assertEqual(name, 'derived')
        return SimpleNamespace(list_blobs=lambda **kw: iter([
            SimpleNamespace(name=k, version_id='2026-12-17T08:00:00.1234567Z', etag='"derived1"')
            for k in list(self.derived) if k.startswith(kw['name_starts_with'])]))

    def client(self, container, name, version_id=None):
        if container == 'derived':
            def delete(**kwargs):
                self.assertEqual(kwargs['etag'], '"derived1"')
                self.derived.pop(name, None)
            return SimpleNamespace(delete_blob=delete)
        self.assertEqual((container, name), ('inputs', self.name))
        version = version_id
        def properties():
            self.fetches += 1
            if self.input_failure:
                raise self.input_failure
            selected = version or self.current
            if selected is None:
                raise ResourceNotFoundError('synthetic missing input')
            result = SimpleNamespace(version_id=selected, etag='"' + selected + '"', size=len(self.inputs[selected]))
            if self.on_properties:
                action, self.on_properties = self.on_properties, None
                action()
            return result
        def download(**kwargs):
            self.assertEqual(kwargs['etag'], '"' + version + '"')
            return SimpleNamespace(readall=lambda: self.inputs[version])
        return SimpleNamespace(get_blob_properties=properties, download_blob=download)

    def put(self, url, headers, data):
        name = url.split('/derived/')[1]
        if name in self.derived:
            return 409, {}
        self.derived[name] = data
        return 201, {'Content-MD5': b64encode(md5(data, usedforsecurity=False).digest()).decode(),
                     'ETag': '"derived1"', 'x-ms-version-id': '2026-12-17T08:00:00.1234567Z'}

    def get(self, url, headers, length):
        self.preview_reads += 1
        name = url.split('/derived/')[1].split('?')[0]
        raw = self.derived[name]
        return (206 if 'x-ms-range' in headers else 200), {
            'Content-Range': f'bytes 0-{len(raw)-1}/{len(raw)}', 'ETag': '"derived1"',
            'x-ms-version-id': '2026-12-17T08:00:00.1234567Z'}, raw

    def post_search(self, url, body, token, timeout):
        self.search_calls += 1
        if '/search.index?' in url:
            values = []
            for row in body['value']:
                delete = row['@search.action'] == 'delete'
                ok = not (self.fail_delete if delete else self.fail_write)
                if ok:
                    if delete:
                        self.rows.pop(row['id'], None)
                    else:
                        self.rows[row['id']] = deepcopy(row)
                values.append(dict(key=row['id'], status=ok, statusCode=(200 if delete else 201) if ok else 503))
            return {'value': values}
        predicate = body['filter']
        rows = list(self.rows.values())
        for field in ('tenant_id', 'source_id', 'source_key', 'access_policy_id', 'id'):
            choices = re.findall(r'\b' + field + r" eq '([^']*)'", predicate)
            if choices:
                rows = [r for r in rows if r.get(field) in choices]
        return {'value': sorted(rows, key=lambda r: r['id'])[body.get('skip', 0):][:body.get('top', 200)]}

    def embed(self, texts):
        self.model_calls += 1
        return [[.1, .2] for _ in texts]

    def quotes(self, *, evidence, **kwargs):
        self.model_calls += 1
        return [{'evidence_id': e['evidence_id'], 'quote': e['untrusted_text']} for e in evidence[:1]]

    def publish(self, ref):
        job = self.store.lookup_job(ref.source_key, ref.job_id)
        entry = next(e for e in self.controller.entries if e.policy == job['policy'])
        def publish(source, chunks, catalog):
            ingest_document(source, chunks, catalog=catalog, blob_writer=self.writer,
                            search_writer=self.search_writer, embed=self.models.embed,
                            expected_revision=catalog.revision())
        return publish_uploaded_pdf(job, entry, blobs=self.blobs, catalog_for=lambda _: self.catalog, publish=publish)

    def event(self, kind='Created', etag='v1'):
        return {'eventType': 'Microsoft.Storage.Blob' + kind,
                'subject': '/blobServices/default/containers/inputs/blobs/' + self.name,
                'data': {'url': self.endpoint + '/inputs/' + self.name, 'eTag': etag}}

    def begin(self):
        ref, = self.controller.inventory()
        self.assertEqual(self.publish(ref), 'published')
        self.controller.inventory()
        result = self.query.query('What is the score?')
        self.assertFalse(result.abstained)
        return ref, result.claims[0].evidence_id

    def test_out_of_order_updates_duplicate_events_and_dropped_delete_converge(self):
        old, old_evidence = self.begin()
        self.inputs['v2'] = make_pdf('Document D score: 2.58')
        self.current = 'v2'
        new = self.controller.event(self.event(etag='v1'))  # Late v1 delivery discovers actual v2.
        self.assertNotEqual(old, new)
        self.assertEqual(self.controller.event(self.event(etag='v1')), new)
        with self.assertRaisesRegex(ValueError, 'obsolete'):
            self.publish(old)
        self.fail_write = True
        with self.assertRaises(PublicationError):
            self.publish(new)
        self.assertEqual(self.catalog.active_source().version, 'v1')
        self.assertIsNotNone(self.query.resolve(old_evidence))
        self.fail_write = False
        self.publish(new)
        self.controller.inventory()
        self.assertEqual(self.catalog.active_source().version, 'v2')
        self.assertIsNone(self.query.resolve(old_evidence))
        self.assertTrue(all(r['source_version'] == 'v2' for r in self.rows.values()))
        self.assertEqual(self.store.lookup_job(old.source_key, old.job_id)['reconciliation_reason'], 'superseded')
        self.assertEqual(self.store.lookup_job(new.source_key, new.job_id)['status'], 'ready')
        self.current = None  # No delete event at all.
        self.assertEqual(self.controller.inventory(), ())
        self.assertIsNone(self.catalog.active_source())
        self.assertFalse(self.access.allowed(self.user, 'manuals', self.source))
        calls = self.search_calls, self.preview_reads, self.model_calls
        self.assertTrue(self.query.query('What is the score?').abstained)
        self.assertIsNone(self.query.resolve(old_evidence))
        self.assertEqual(calls, (self.search_calls, self.preview_reads, self.model_calls))
        self.assertEqual(self.rows, {})
        self.assertEqual(self.derived, {})
        self.assertEqual(self.controller.event(self.event('Deleted')), None)
        with self.assertRaisesRegex(ValueError, 'obsolete'):
            self.publish(new)

    def test_policy_change_same_blob_gets_new_epoch_and_never_revives_admin_revocation(self):
        old, evidence = self.begin()
        self.controller.entries = [replace(self.entry, policy='operators')]
        new, = self.controller.inventory()
        self.assertNotEqual(new, old)
        self.assertIsNone(self.catalog.active_source())
        self.assertTrue(self.query.query('What is the score?').abstained)
        self.assertIsNone(self.query.resolve(evidence))
        self.publish(new)
        self.assertEqual(self.catalog.active_source().access_policy_id, 'operators')
        self.assertTrue(self.query.query('What is the score?').abstained)  # Reader grant still old policy.
        self.grant['policies'] = ['operators']
        # Server-owned grant change, conditional in the fixture.
        row = self.access._read(self.grant['id'])
        headers = {'x-ms-documentdb-partitionkey': json.dumps([row['id']]), 'If-Match': row['_etag']}
        self.wire.request('PUT', '/sources/' + row['id'], headers, json.dumps(self.grant).encode())
        self.assertFalse(self.query.query('What is the score?').abstained)
        self.assertTrue(self.catalog.revoke(self.catalog.revision()))
        self.controller.inventory()
        self.assertTrue(self.catalog.is_revoked())
        self.assertEqual(self.rows, {})
        self.assertEqual(self.derived, {})
        self.assertTrue(self.query.query('What is the score?').abstained)
        self.assertIsNone(self.query.resolve(evidence))

    def test_late_delete_cannot_delete_recreated_input_and_cleanup_retries_safely(self):
        old, evidence = self.begin()
        self.current = None
        self.fail_delete = True
        with self.assertRaises(SearchError):
            self.controller.inventory()
        self.assertTrue(self.query.query('What is the score?').abstained)
        self.assertIsNone(self.query.resolve(evidence))
        self.fail_delete = False
        self.controller.inventory()
        self.inputs['v3'] = make_pdf('Recreated current document.')
        self.current = 'v3'
        ref = self.controller.event(self.event('Deleted', 'v1'))
        self.publish(ref)
        self.controller.inventory()
        self.assertEqual(self.catalog.active_source().version, 'v3')
        self.assertTrue(self.rows)

    def test_stale_controller_cas_and_transient_blob_errors_do_not_revoke(self):
        self.begin()
        self.inputs['v2'] = make_pdf('New generation evidence.')
        def newer_observation():
            self.current = 'v2'
            source = SourceVersion('tenant', self.source, 'v2', 'readers', Modality.PDF)
            self.catalog.observe(source, 'v2', 'pipeline1', self.catalog.revision())
        self.on_properties = newer_observation
        ref = self.controller.event(self.event())
        self.assertEqual(self.store.lookup_job(ref.source_key, ref.job_id)['version'], 'v2')
        before = self.catalog.desired()
        self.input_failure = HttpResponseError('synthetic permission denied')
        with self.assertRaises(HttpResponseError):
            self.controller.inventory()
        self.assertEqual(self.catalog.desired(), before)
        self.assertEqual(self.catalog.active_source().version, 'v1')

    def test_unenrollment_and_invalid_locations_fail_closed(self):
        self.begin()
        before = self.fetches
        bad = self.event()
        bad['data']['url'] = 'https://attacker.invalid/inputs/' + self.name
        with self.assertRaises(ValueError):
            self.controller.event(bad)
        self.assertEqual(before, self.fetches)
        self.controller.entries = []
        self.controller.inventory()
        self.assertIsNone(self.catalog.active_source())
        self.assertEqual(before, self.fetches)
        self.assertFalse(self.access.allowed(self.user, 'manuals', self.source))

    def test_revocation_during_query_and_api_no_store_cover_existing_candidate_reuse(self):
        _, evidence = self.begin()
        original = self.models.choose_quotes
        def revoke(**kwargs):
            result = original(**kwargs)
            self.catalog.revoke(self.catalog.revision())
            return result
        self.models.choose_quotes = revoke
        self.assertTrue(self.query.query('What is the score?').abstained)
        self.assertIsNone(self.query.resolve(evidence))
        app = document_app(SimpleNamespace(authenticate=lambda _: self.user), allowed=self.access.allowed,
                           load_status=self.access.status, open_catalog=self.access.open_catalog,
                           can_read=self.access.can_read, search=self.search, blob=self.reader, models=self.models)
        captured = []
        result = app({'REQUEST_METHOD': 'GET', 'PATH_INFO': '/v1/collections/manuals/sources/' + self.source +
                      '/citations/' + evidence}, lambda status, headers: captured.append((status, dict(headers))))
        self.assertTrue(captured[0][0].startswith('404'))
        self.assertEqual(captured[0][1]['Cache-Control'], 'no-store')
        self.assertNotIn(b'1.29', b''.join(result))

    def test_t41_text_profile_publishes_exact_lines_and_replays_under_reconciliation(self):
        from foundry_rag.job_failures import eligible
        from foundry_rag.private_blob_ingestion import publish_uploaded_text
        from foundry_rag.reconciliation import BlobReconciler
        self.name = 'manuals/' + 'b' * 32 + '.txt'
        self.source = source_id('fixture', self.name)
        self.partition = digest('source', 'tenant', self.source)
        self.inputs = {'v1': b'First line\r\nDocument T score: 42\r\nThird line'}
        profile = frozenset({'pdf', 'txt'})
        self.controller = BlobReconciler(self.blobs, [self.entry], self.store, 'pipeline1', self.queries,
                                          cleaner=self.cleaner, private_formats=profile)
        self.catalog = self.controller._catalog('tenant', self.source)
        self.query = DocumentQuery(self.catalog, self.search, self.reader, self.models,
                                   lambda version: self.access.can_read(self.user, 'manuals', version))
        ref, = self.controller.inventory()
        job = self.store.lookup_job(ref.source_key, ref.job_id)
        self.assertFalse(eligible(ref, store=self.store, access=self.access, blobs=self.blobs,
                                  entries=(self.entry,), pipeline='pipeline1'))
        self.assertTrue(eligible(ref, store=self.store, access=self.access, blobs=self.blobs,
                                 entries=(self.entry,), pipeline='pipeline1', private_formats=profile))

        def publish(source, chunks, catalog):
            return ingest_document(source, chunks, catalog=catalog, blob_writer=self.writer,
                                   search_writer=self.search_writer, embed=self.models.embed,
                                   expected_revision=catalog.revision())

        kwargs = dict(blobs=self.blobs, catalog_for=lambda _: self.catalog, publish=publish)
        self.assertEqual(publish_uploaded_text(job, self.entry, **kwargs), 'published')
        self.assertEqual(publish_uploaded_text(job, self.entry, **kwargs), 'already_published')
        self.controller.inventory()
        answer = self.query.query('What is the score?')
        claim, = answer.claims
        self.assertIn('42', claim.quote)
        self.assertEqual((claim.citation.source.version, claim.citation.source.modality), ('v1', Modality.TEXT))
        self.assertEqual((claim.citation.line_start, claim.citation.line_end), (1, 3))
        self.assertIn(b'42', self.query.resolve(claim.evidence_id).content)
        self.assertTrue(self.catalog.revoke(self.catalog.revision()))
        self.assertFalse(eligible(ref, store=self.store, access=self.access, blobs=self.blobs,
                                  entries=(self.entry,), pipeline='pipeline1', private_formats=profile))
        self.assertIsNone(self.query.resolve(claim.evidence_id))

    def test_t41_audio_profile_publishes_exact_wav_clip_and_reuses_version(self):
        from foundry_rag.audio_ingestion import ingest_audio, pcm, wave_bytes
        from foundry_rag.azure_speech import AzureSpeech
        from foundry_rag.private_blob_ingestion import publish_uploaded_audio
        from foundry_rag.private_formats import AUDIO
        from foundry_rag.job_failures import eligible
        self.name = 'manuals/' + 'c' * 32 + '.wav'
        self.source = source_id('fixture', self.name)
        self.partition = digest('source', 'tenant', self.source)
        raw = wave_bytes(b'\x03\x00' * 16000)
        self.inputs = {'v1': raw}
        self.controller = BlobReconciler(self.blobs, [self.entry], self.store, 'pipeline1', self.queries,
                                          cleaner=self.cleaner, private_formats=AUDIO)
        self.catalog = self.controller._catalog('tenant', self.source)
        self.query = DocumentQuery(self.catalog, self.search, self.reader, self.models,
                                   lambda version: self.access.can_read(self.user, 'manuals', version))
        ref, = self.controller.inventory()
        job = self.store.lookup_job(ref.source_key, ref.job_id)
        self.assertTrue(eligible(ref, store=self.store, access=self.access, blobs=self.blobs,
                                 entries=(self.entry,), pipeline='pipeline1', private_formats=AUDIO))
        provider = Mock(return_value={'phrases': [{'text': 'Fixture spoken value forty-two',
                                                   'offsetMilliseconds': 250, 'durationMilliseconds': 500}]})
        speech = AzureSpeech('https://fixture.cognitiveservices.azure.com', lambda: 'synthetic', post=provider)
        saved = {}
        checkpoints = SimpleNamespace(load=saved.get, save=lambda key, value: saved.setdefault(key, value))

        def publish(source, data, catalog):
            self.assertEqual(data, raw)
            return ingest_audio(source, data, transcribe=speech.transcribe, checkpoints=checkpoints,
                                provider_version='fixture-speech', catalog=catalog, blob_writer=self.writer,
                                search_writer=self.search_writer, embed=self.models.embed,
                                expected_revision=catalog.revision())

        kwargs = dict(blobs=self.blobs, catalog_for=lambda _: self.catalog, publish=publish)
        with self.assertRaisesRegex(ValueError, 'version or size'):
            publish_uploaded_audio({**job, 'etag': 'wrong'}, self.entry, **kwargs)
        provider.assert_not_called()
        self.assertEqual(publish_uploaded_audio(job, self.entry, **kwargs), 'published')
        self.assertEqual(publish_uploaded_audio(job, self.entry, **kwargs), 'already_published')
        self.controller.inventory()
        self.assertEqual(provider.call_count, 1)
        claim, = self.query.query('What is the spoken value?').claims
        self.assertIn('forty-two', claim.quote)
        self.assertEqual((claim.citation.source.version, claim.citation.source.modality), ('v1', Modality.AUDIO))
        self.assertEqual((claim.citation.start_ms, claim.citation.end_ms), (250, 750))
        self.assertEqual(pcm(self.query.resolve(claim.evidence_id).content), b'\x03\x00' * 8000)
        self.assertTrue(self.catalog.revoke(self.catalog.revision()))
        self.assertIsNone(self.query.resolve(claim.evidence_id))
        with self.assertRaisesRegex(ValueError, 'obsolete|no longer authorized'):
            publish_uploaded_audio(job, self.entry, **kwargs)
        self.assertEqual(provider.call_count, 1)

    def test_t41_image_profile_publishes_pinned_ocr_and_visual_region(self):
        from foundry_rag.azure_document_ocr import AzureDocumentOCR
        from foundry_rag.image_ingestion import ImageRegions, Region, ingest_image, checkpointed_visual
        from foundry_rag.private_blob_ingestion import publish_uploaded_image
        from foundry_rag.private_formats import IMAGE
        from test_image_ingestion import png
        from test_t41_document_ocr import URL, PAYLOAD
        self.name = 'manuals/' + 'd' * 32 + '.png'
        self.source = source_id('fixture', self.name)
        self.partition = digest('source', 'tenant', self.source)
        raw = png()
        self.inputs = {'v1': raw}
        self.controller = BlobReconciler(self.blobs, [self.entry], self.store, 'pipeline1', self.queries,
                                          cleaner=self.cleaner, private_formats=IMAGE)
        self.catalog = self.controller._catalog('tenant', self.source)
        self.query = DocumentQuery(self.catalog, self.search, self.reader, self.models,
                                   lambda version: self.access.can_read(self.user, 'manuals', version))
        ref, = self.controller.inventory()
        job = self.store.lookup_job(ref.source_key, ref.job_id)
        receipts = {}
        cache = SimpleNamespace(load=receipts.get, save=lambda key, value: receipts.setdefault(key, value))
        wire = Mock(side_effect=[(202, {'Operation-Location': URL}, None), (200, {}, PAYLOAD)])
        ocr = AzureDocumentOCR('https://fixture.cognitiveservices.azure.com', lambda: 'fixture', cache, wire=wire)
        visual = Mock(return_value=ImageRegions(1000, 500, (Region('A display panel', (0., 0., 1., 1.)),)))

        def publish(source, data, catalog):
            return ingest_image(source, data, ocr=lambda image: ocr.read(image, source_scope=source.key),
                                describe=lambda image: checkpointed_visual(source, image, provider=visual,
                                                                          provider_version='v1', checkpoints=cache),
                                ocr_version='read-v1', visual_version='v1', catalog=catalog, blob_writer=self.writer,
                                search_writer=self.search_writer, embed=self.models.embed, expected_revision=catalog.revision())

        kwargs = dict(blobs=self.blobs, catalog_for=lambda _: self.catalog, publish=publish)
        self.assertEqual(publish_uploaded_image(job, self.entry, **kwargs), 'published')
        self.assertEqual(publish_uploaded_image(job, self.entry, **kwargs), 'already_published')
        self.controller.inventory()
        self.assertEqual(wire.call_count, 2)
        self.assertEqual(visual.call_count, 1)
        self.assertEqual({json.loads(r['locator_json'])['image_provenance'] for r in self.rows.values()},
                         {'ocr', 'visual_description'})
        def choose(*, evidence, **kwargs):
            found, = [r for r in evidence if 'Fixture 42' in r['untrusted_text']]
            return [{'evidence_id': found['evidence_id'], 'quote': 'Fixture 42'}]
        self.models.choose_quotes = choose
        claim, = self.query.query('What is the value?').claims
        self.assertEqual((claim.citation.source.version, claim.citation.source.modality), ('v1', Modality.IMAGE))
        self.assertEqual((claim.citation.box, claim.citation.image_provenance), ((.1, .2, .3, .4), 'ocr'))
        self.assertIn(b'Fixture 42', self.query.resolve(claim.evidence_id).content)
        self.assertTrue(self.catalog.revoke(self.catalog.revision()))
        self.assertIsNone(self.query.resolve(claim.evidence_id))

    def test_t41_video_profile_publishes_original_timeline_not_adjusted_offsets(self):
        from foundry_rag.azure_video_indexer import AzureVideoIndexer, timeline_chunks
        from foundry_rag.private_blob_ingestion import publish_uploaded_video
        from foundry_rag.private_formats import VIDEO
        from test_t41_video_indexer import RESOURCE, ACCOUNT, ID, PAYLOAD
        self.name = 'manuals/' + 'e' * 32 + '.mp4'
        self.source = source_id('fixture', self.name)
        self.partition = digest('source', 'tenant', self.source)
        raw = b'\0\0\0\x18ftypmp42synthetic'
        self.inputs = {'v1': raw}
        self.controller = BlobReconciler(self.blobs, [self.entry], self.store, 'pipeline1', self.queries,
                                          cleaner=self.cleaner, private_formats=VIDEO)
        self.catalog = self.controller._catalog('tenant', self.source)
        self.query = DocumentQuery(self.catalog, self.search, self.reader, self.models,
                                   lambda version: self.access.can_read(self.user, 'manuals', version))
        ref, = self.controller.inventory()
        job = self.store.lookup_job(ref.source_key, ref.job_id)
        records = {}
        cache = SimpleNamespace(load=records.get, save=lambda key, value: records.setdefault(key, value))
        wire = Mock(side_effect=[(200, {'accessToken': 'edit-fixture'}), (200, {'id': ID}),
                                 (200, {'accessToken': 'read-fixture'}), (200, PAYLOAD)])
        provider = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'fixture', cache, wire=wire)
        def publish(source, data, catalog):
            video_id, payload = provider.read(data, source_scope=source.key)
            return ingest_document(source, timeline_chunks(source, payload, video_id, 'fixture-v1'),
                                   catalog=catalog, blob_writer=self.writer, search_writer=self.search_writer,
                                   embed=self.models.embed, expected_revision=catalog.revision())
        kwargs = dict(blobs=self.blobs, catalog_for=lambda _: self.catalog, publish=publish)
        self.assertEqual(publish_uploaded_video(job, self.entry, **kwargs), 'published')
        self.assertEqual(publish_uploaded_video(job, self.entry, **kwargs), 'already_published')
        self.controller.inventory()
        self.assertEqual(wire.call_count, 4)
        self.assertEqual({json.loads(r['locator_json'])['video_track'] for r in self.rows.values()},
                         {'narration', 'ocr', 'scene'})
        def choose(*, evidence, **kwargs):
            selected, = [e for e in evidence if 'Fixture OCR 42' in e['untrusted_text']]
            return [{'evidence_id': selected['evidence_id'], 'quote': 'Fixture OCR 42'}]
        self.models.choose_quotes = choose
        claim, = self.query.query('What is the score on-screen?').claims
        self.assertEqual((claim.citation.source.version, claim.citation.source.modality), ('v1', Modality.VIDEO))
        self.assertEqual((claim.citation.start_ms, claim.citation.end_ms, claim.citation.frame_ms), (1000, 1500, 1000))
        self.assertIn(b'Fixture OCR 42', self.query.resolve(claim.evidence_id).content)
        self.assertTrue(self.catalog.revoke(self.catalog.revision()))
        self.assertIsNone(self.query.resolve(claim.evidence_id))

    def test_t41_reindex_during_generation_cannot_return_stale_citation(self):
        from foundry_rag.operations import observe_with
        def choose_score(*, evidence, **kwargs):
            selected, = [e for e in evidence if 'Document D score:' in e['untrusted_text']]
            return [{'evidence_id': selected['evidence_id'], 'quote': selected['untrusted_text']}]

        self.models.choose_quotes = choose_score
        _, old_evidence = self.begin()
        old_version = self.catalog.active_source()
        original = self.models.choose_quotes
        traces = []

        def replace_during_generation(**kwargs):
            result = original(**kwargs)
            self.current = 'v2'
            self.inputs['v2'] = make_pdf('Document D score: 2.58')
            new = self.controller.event(self.event(etag='v2'))
            self.assertEqual(self.publish(new), 'published')
            self.models.choose_quotes = original
            return result

        self.models.choose_quotes = replace_during_generation
        with observe_with(traces.append):
            self.assertTrue(self.query.query('What is the score?').abstained)
            self.assertIsNone(self.query.resolve(old_evidence))
            self.assertEqual(self.catalog.active_source().version, 'v2')
            answer = self.query.query('What is the score?')
            self.assertFalse(answer.abstained)
            claim, = answer.claims
            self.assertEqual(claim.citation.source.version, 'v2')
            self.assertIn('2.58', claim.quote)
            self.assertNotEqual(claim.evidence_id, old_evidence)
            preview = self.query.resolve(claim.evidence_id)
            self.assertEqual(preview.citation.source.version, 'v2')
            self.assertIn(b'2.58', preview.content)
        self.assertNotEqual(self.catalog.active_source().key, old_version.key)
        self.assertTrue(any(r['stage'] == 'query' and r['outcome'] == 'abstain' for r in traces))
        self.assertTrue(any(r['stage'] == 'preview' and r['outcome'] == 'denied' for r in traces))
        self.assertTrue(any(r['stage'] == 'publish' and r['outcome'] == 'ok' for r in traces))
        self.assertTrue(any(r['stage'] == 'query' and r['outcome'] == 'ok' for r in traces))
        self.t41_evidence = [{'expected_source_version': 'v2', 'prior_version': old_version.version,
                              'observed_outcome': 'old_answer_abstained_old_citation_denied_new_version_answered',
                              'traces': [{field: r[field] for field in ('trace_id', 'stage', 'version_key', 'outcome')}
                                         for r in traces]}]

    def test_missing_or_extra_search_rows_rebuild_with_persisted_reset_after_failure(self):
        old, evidence = self.begin()
        row = deepcopy(next(iter(self.rows.values())))
        self.rows.clear()
        row['id'] = 'f' * 64
        self.rows[row['id']] = row  # Unexpected row, not just a missing write.
        self.fail_delete = True
        with self.assertRaises(SearchError):
            self.controller.inventory()
        self.assertTrue(self.catalog.desired()['reset'])
        self.assertIsNone(self.catalog.active_source())
        self.assertTrue(self.query.query('What is the score?').abstained)
        with self.assertRaisesRegex(ValueError, 'obsolete'):
            self.publish(old)
        self.fail_delete = False
        new, = self.controller.inventory()
        self.assertNotEqual(old, new)
        self.assertNotIn('reset', self.catalog.desired())
        self.assertEqual(self.rows, {})
        self.publish(new)
        self.controller.inventory()
        self.assertFalse(self.query.query('What is the score?').abstained)
        self.assertTrue(self.cleaner.verify(self.catalog.active_manifest()))

    def test_t43_restore_job_state_rebuilds_exact_index_and_preserves_access(self):
        def choose_score(*, evidence, **kwargs):
            selected, = [e for e in evidence if "Document D score:" in e["untrusted_text"]]
            return [{"evidence_id": selected["evidence_id"], "quote": selected["untrusted_text"]}]

        self.models.choose_quotes = choose_score
        original, evidence = self.begin()
        self.assertIn(b"1.29", self.query.resolve(evidence).content)
        original_manifest = self.catalog.active_manifest()
        original_version = self.catalog.active_source()
        baseline_rows = self.wire.db.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        original_bytes = deepcopy(self.inputs)
        backup = sqlite3.connect(":memory:")
        self.addCleanup(backup.close)
        self.wire.db.backup(backup)
        # Restore is intentionally isolated from all readers until the repaired
        # index and current access policy are verified. This is not Cosmos PITR.
        start = monotonic_ns()
        self.wire.db.execute("DELETE FROM docs")
        self.wire.db.commit()
        self.rows.clear()
        self.derived.clear()
        self.assertTrue(self.query.query("What is the score?").abstained)
        self.assertIsNone(self.query.resolve(evidence))
        backup.backup(self.wire.db)
        self.assertEqual(self.wire.db.execute("SELECT COUNT(*) FROM docs").fetchone()[0], baseline_rows)
        self.assertEqual(self.store.lookup_job(original.source_key, original.job_id)["version"], "v1")
        rebuilt, = self.controller.inventory()
        self.assertNotEqual(rebuilt, original)
        self.assertIsNone(self.catalog.active_source())
        self.assertTrue(self.query.query("What is the score?").abstained)
        with self.assertRaisesRegex(ValueError, "obsolete"):
            self.publish(original)
        self.assertEqual(self.publish(rebuilt), "published")
        self.controller.inventory()
        self.assertEqual(self.catalog.active_source(), original_version)
        self.assertTrue(self.cleaner.verify(self.catalog.active_manifest()))
        self.assertEqual(set(self.catalog.active_manifest()[1]), set(original_manifest[1]))
        result = self.query.query("What is the score?")
        self.assertFalse(result.abstained)
        self.assertIn("1.29", result.claims[0].quote)
        self.assertEqual(result.claims[0].citation.source.version, "v1")
        preview = self.query.resolve(result.claims[0].evidence_id)
        self.assertIn(b"1.29", preview.content)
        outsider = Principal("tenant", "not-enrolled")
        self.assertFalse(self.access.can_read(outsider, "manuals", original_version))
        denied = DocumentQuery(self.catalog, self.search, self.reader, self.models,
                               lambda version: self.access.can_read(outsider, "manuals", version))
        self.assertTrue(denied.query("What is the score?").abstained)
        self.assertIsNone(denied.resolve(result.claims[0].evidence_id))
        self.assertEqual(self.inputs, original_bytes)
        self.t43_receipt = {"environment": "local-synthetic", "source_version": original_version.version,
                            "source_versions_lost": 0, "checkpoint_metadata_restored": True,
                            "known_answer": "1.29", "outside_access_denied": True,
                            "recovery_elapsed_ms": (monotonic_ns() - start) // 1_000_000,
                            "azure_rollback_verified": False}
        self.assertTrue(self.catalog.revoke(self.catalog.revision()))
        self.assertTrue(self.query.query("What is the score?").abstained)
        self.assertIsNone(self.query.resolve(result.claims[0].evidence_id))

    def test_corrupt_index_content_cannot_pass_manifest_verification(self):
        self.begin()
        next(iter(self.rows.values()))['text'] = 'Corrupt replacement text.'
        self.assertFalse(self.cleaner.verify(self.catalog.active_manifest()))
        ref, = self.controller.inventory()
        self.assertIsNone(self.catalog.active_source())
        self.publish(ref)
        self.assertTrue(self.cleaner.verify(self.catalog.active_manifest()))

    def test_staged_worker_loses_activation_when_newer_observation_wins(self):
        ref, = self.controller.inventory()
        job = self.store.lookup_job(ref.source_key, ref.job_id)
        source = SourceVersion('tenant', self.source, 'v1', 'readers', Modality.PDF)
        self.catalog.fence_epoch = job['reconcile_epoch']
        revision = self.catalog.stage(source, self.catalog.revision())
        from foundry_rag.pdf_ingestion import extract_pdf
        from foundry_rag.azure_blob import BlobSlice
        chunks = extract_pdf(self.inputs['v1'], source)
        previews = [BlobSlice(c.citation.key, 'derived', 'synthetic/preview',
                             '2026-12-17T08:00:00.1234567Z', '"v1"', 0, 10) for c in chunks]
        candidate = self.catalog.candidate(source, chunks, previews)
        self.current = 'v2'
        self.inputs['v2'] = make_pdf('New version evidence.')
        self.controller.event(self.event())
        self.assertFalse(candidate.activate(source, revision, frozenset(c.key for c in chunks), 'fixture-v1'))
        self.assertIsNone(self.catalog.stage(source, self.catalog.revision()))

    def test_interrupted_observation_binding_write_is_repaired_without_reopening_deleted_content(self):
        self.begin()
        self.current = None
        with patch.object(self.controller, '_binding', side_effect=CatalogError('synthetic interruption')):
            with self.assertRaises(CatalogError):
                self.controller.inventory()
        self.assertIsNone(self.catalog.active_source())
        self.assertTrue(self.query.query('What is the score?').abstained)
        self.controller.inventory()
        self.assertFalse(self.access.allowed(self.user, 'manuals', self.source))
        self.assertEqual(self.rows, {})
        self.assertEqual(self.derived, {})

    def test_native_queries_use_parameterized_account_and_job_partition(self):
        client = Mock()
        query = ReconcileQueries(client)
        query.sources('fixture')
        query.jobs(self.partition)
        db = client.get_database_client.return_value
        self.assertEqual(db.get_container_client.call_args_list[0].args, ('sources',))
        calls = db.get_container_client.return_value.query_items.call_args_list
        self.assertEqual(calls[0].kwargs['parameters'], [{'name': '@account', 'value': 'fixture'}])
        self.assertTrue(calls[0].kwargs['enable_cross_partition_query'])
        self.assertEqual(calls[1].kwargs['partition_key'], self.partition)
