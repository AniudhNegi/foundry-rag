"""Synthetic, tenant-bound query/preview, operator disconnect, and installation lifecycle tests."""

import io
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.azure_blob import BlobSlice
from foundry_rag.contracts import Chunk, Citation, Modality, SourceVersion, digest
from foundry_rag.entra_api import Unauthorized, document_app
from foundry_rag.git_incremental import connect_source_binding, cosmos_catalog_for
from foundry_rag.github_snapshot import SnapshotPin
from foundry_rag.github_snapshot_api import snapshot_routes
from foundry_rag.github_webhook import InstallationMap, mapping_records
from foundry_rag.repository_entitlements import RepositoryEntitlements, grant_record
from foundry_rag.source_access import CosmosSourceAccess
from test_cosmos_publication import FakeCosmos


PIN = SnapshotPin(1, 2, 3, 4, 'tenant', 'engineering', 'acl', 7, 'main', 'a' * 40)


class Sources:
    def __init__(self):
        self.rows = {}
        self.publication = FakeCosmos()

    def put(self, row):
        self.rows[row['id']] = {**row, '_etag': '"fixture"'}

    def request(self, method, url, headers, payload):
        if '/colls/publication/' in url:
            return self.publication.request(method, url, headers, payload)
        key, = json.loads(headers['x-ms-documentdb-partitionkey'])
        if method == 'GET':
            assert headers['x-ms-consistency-level'] == 'Strong'
            return (200, dict(self.rows[key])) if key in self.rows else (404, None)
        assert method == 'POST'
        if key in self.rows:
            return 409, None
        self.put(json.loads(payload))
        return 201, dict(self.rows[key])


class EntitlementTests(TestCase):
    def setUp(self):
        self.service = Sources()
        self.access = CosmosSourceAccess('https://example.documents.azure.com', lambda: 'fixture',
                                         request=self.service.request)
        for row in mapping_records(1, 2, 3, 4, 'tenant', 'engineering', 'acl', 'main', epoch=7):
            self.service.put(row)
        connect_source_binding(self.access, PIN)
        for person in ('alice', 'bob'):
            key = digest('reader', 'tenant', 'engineering', person)
            self.service.put(dict(id=key, sourceKey=key, tenant='tenant', collection='engineering',
                                  subject=person, policies=['acl']))
        self.grant = grant_record(PIN, 'alice')
        self.service.put(self.grant)
        self.operator = digest('operator', 'tenant', 'engineering', 'alice')
        self.service.put(dict(id=self.operator, sourceKey=self.operator, tenant='tenant',
                              collection='engineering', subject='alice', policies=['acl']))
        self.source = SourceVersion('tenant', PIN.source_id, PIN.commit, 'acl', Modality.CODE)
        self.citation = Citation(self.source, path='src/retrieval.py', commit=PIN.commit, line_start=3, line_end=4)
        self.chunk = Chunk(self.citation, 0, 'def limit():\n    return 12', 'fixture', 'fixture')
        catalog = cosmos_catalog_for(self.access)(PIN)
        revision = catalog.stage(self.source, None)
        preview = BlobSlice(self.citation.key, 'derived', 'fixture/immutable', '2026-12-18T14:00:00.0000000Z',
                            '"fixture"', 0, len(self.chunk.text))
        candidate = catalog.candidate(self.source, [self.chunk], [preview])
        self.assertTrue(candidate.activate(self.source, revision, frozenset({self.chunk.key}), 'fixture'))
        self.search = Mock()
        self.search.config = SimpleNamespace(dimensions=1, embedding_version='fixture')
        self.search.retrieve.side_effect = lambda question, authorize, **unused: SimpleNamespace(
            evidence=(self.chunk,) if authorize().permits(self.chunk) else ())
        self.search.find_evidence.side_effect = lambda key, scope: self.chunk if scope.permits(self.chunk) else None
        self.blob = Mock()
        self.blob.read.return_value = self.chunk.text.encode()
        self.models = Mock()
        self.models.config = SimpleNamespace(dimensions=1)
        self.models.choose_quotes.side_effect = lambda **_: [{'evidence_id': self.chunk.key, 'quote': 'return 12'}]

        def authenticate(value):
            if value not in ('alice', 'bob'):
                raise Unauthorized()
            return SimpleNamespace(tenant_id='tenant', object_id=value)

        self.tokens = Mock(authenticate=authenticate)
        self.doc = document_app(self.tokens, allowed=self.access.allowed, load_status=self.access.status,
                                open_catalog=self.access.open_catalog, can_read=self.access.can_read,
                                search=self.search, blob=self.blob, models=self.models)
        self.base = f'/v1/collections/engineering/sources/{PIN.source_id}'

    def call(self, app, rel, person, body=None):
        data = b'' if body is None else json.dumps(body).encode()
        status = []
        response = b''.join(app(dict(PATH_INFO=rel, REQUEST_METHOD='GET' if body is None else 'POST',
                                     HTTP_AUTHORIZATION=person, CONTENT_TYPE='application/json',
                                     CONTENT_LENGTH=str(len(data)), **{'wsgi.input': io.BytesIO(data)}),
                                lambda code, _: status.append(int(code.split()[0]))))
        return status[0], json.loads(response)

    def test_two_callers_and_exact_code_citation_without_restricted_reads(self):
        self.assertEqual(self.call(self.doc, self.base + '/answer', 'bob', {'question': 'limit?'})[0], 404)
        self.search.retrieve.assert_not_called()
        status, result = self.call(self.doc, self.base + '/answer', 'alice', {'question': 'limit?'})
        self.assertEqual(status, 200)
        claim, = result['claims']
        loc = claim['locator']
        self.assertEqual((loc['path'], loc['commit'], loc['line_start'], loc['line_end']),
                         ('src/retrieval.py', PIN.commit, 3, 4))
        self.assertEqual(self.call(self.doc, claim['citation_url'], 'bob')[0], 404)
        self.blob.read.assert_not_called()
        status, opened = self.call(self.doc, claim['citation_url'], 'alice')
        self.assertEqual((status, opened['locator'], opened['text']), (200, loc, self.chunk.text))

    def test_revocation_during_search_keeps_code_out_of_answer_model(self):
        def revoke(question, authorize, **_):
            self.assertTrue(authorize().permits(self.chunk))
            self.service.put({**self.grant, 'enabled': False})
            return SimpleNamespace(evidence=(self.chunk,))

        self.search.retrieve.side_effect = revoke
        result = self.call(self.doc, self.base + '/answer', 'alice', {'question': 'limit?'})
        self.assertEqual(result, (404, {'error': 'source_not_found'}))
        self.models.choose_quotes.assert_not_called()
        self.blob.read.assert_not_called()

    def test_caller_grant_revokes_while_preview_bytes_are_in_flight(self):
        def revoke(_):
            self.service.put({**self.grant, 'enabled': False})
            return self.chunk.text.encode()

        self.blob.read.side_effect = revoke
        citation = self.base + '/citations/' + self.chunk.key
        self.assertEqual(self.call(self.doc, citation, 'alice')[0], 404)
        self.assertEqual(self.call(self.doc, self.base + '/answer', 'alice', {'question': 'limit?'})[0], 404)
        self.models.choose_quotes.assert_not_called()

    def test_operator_only_disconnect_is_durable_and_job_cannot_restage(self):
        workflow = Mock()
        workflow.catalog.status.return_value = (PIN, 'staged')
        api = snapshot_routes(self.doc, readers=self.tokens, writers=self.tokens,
                              access=self.access, workflow=workflow)
        path = '/v1/collections/engineering/sources/github/' + PIN.key + '/disconnect'
        self.assertEqual(self.call(api, path, 'bob', {})[0], 404)
        self.assertEqual(self.call(api, path, 'alice', {}), (200, {'disconnected': True}))
        self.assertEqual(self.call(api, path, 'alice', {}), (200, {'disconnected': True}))
        self.assertEqual(self.call(self.doc, self.base + '/citations/' + self.chunk.key, 'alice')[0], 404)
        self.assertEqual(self.call(self.doc, self.base + '/answer', 'alice', {'question': 'limit?'})[0], 404)
        self.assertTrue(cosmos_catalog_for(self.access)(PIN).is_revoked())

    def test_trusted_installation_removal_fences_epoch_unsuspend_never_grants(self):
        key = 'c' * 64
        lifecycle = {'id': key, 'sourceKey': key, 'kind': 't26_github', 'app_id': 1,
                     'installation': 2, 'repository': None, 'account': 4, 'tenant': 'tenant',
                     'collection': 'engineering', 'policy': 'acl', 'branch': None, 'epoch': 7,
                     'event': 'installation_repositories', 'action': 'removed', 'commit': None,
                     'payload_hash': 'b' * 64, 'trace_id': digest('github_trace', key)[:32],
                     'phase': 'sent', 'ttl': -1, '_etag': '"fixture"'}
        outbox = Mock()
        outbox.read.return_value = lifecycle
        controls = RepositoryEntitlements(self.access)
        self.assertTrue(controls.lifecycle(outbox, key))
        self.assertEqual(self.call(self.doc, self.base + '/citations/' + self.chunk.key, 'alice')[0], 404)
        self.blob.read.assert_not_called()
        outbox.read.return_value = {**lifecycle, 'event': 'installation', 'action': 'unsuspend'}
        self.assertFalse(controls.lifecycle(outbox, key))
        with self.assertRaises(ValueError):
            InstallationMap(self.access, 1).load(2, 3)
