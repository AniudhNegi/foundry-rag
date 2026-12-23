import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from email.message import Message

from foundry_rag.azure_blob import BlobError
from foundry_rag.contracts import digest
from foundry_rag.github_app import GitHubDenied, GitHubUnavailable
from foundry_rag.github_snapshot import (CosmosSnapshotCatalog, SnapshotArtifact, SnapshotBlobStore,
                                        SnapshotSource, SnapshotWorkflow, download_archive, snapshot_status)

FIRST = 'a' * 40
NEXT = 'b' * 40
ARCHIVE = b'\x1f\x8bsynthetic'
TOKEN = 'synthetic-token'
VERSION = '2026-12-18T14:00:00.0000000Z'


class SnapshotTests(TestCase):
    def setUp(self):
        self.current = dict(tenant='tenant', collection='docs', policy='policy', branch='main',
                            epoch=1, account=40)
        self.mappings = Mock()
        self.mappings.load.side_effect = lambda *_: dict(self.current)
        self.app = Mock(app_id=10)
        self.app.installation_token.return_value = TOKEN
        self.head = FIRST

        def api(method, path, token):
            self.assertEqual((method, token), ('GET', TOKEN))
            if path == '/repositories/30':
                return dict(id=30, owner=dict(id=40, login='fixture'), name='repo', full_name='fixture/repo')
            self.assertEqual(path, '/repos/fixture/repo/git/ref/heads/main')
            return {'ref': 'refs/heads/main', 'object': {'type': 'commit', 'sha': self.head}}

        self.app._request.side_effect = api
        self.archive = Mock(return_value=ARCHIVE)
        self.source = SnapshotSource(self.app, self.mappings, archive=self.archive)

    def pin(self):
        return self.source.resolve(20, 30, 'tenant', 'docs', 'policy', 'main')

    def test_authorized_connect_reserves_exact_sha_and_a_later_push_does_not_change_it(self):
        access, catalog, blobs = Mock(), Mock(), Mock()
        pipeline = SnapshotWorkflow(access, self.source, catalog, blobs)
        principal = SimpleNamespace(tenant_id='tenant')
        pin = pipeline.connect(principal, 'docs', 'policy', 20, 30, 'main')
        self.assertEqual(pin.commit, FIRST)
        catalog.reserve.assert_called_once_with(pin)
        catalog.load_pin.return_value = pin
        catalog.staged_artifact.return_value = None
        self.head = NEXT
        pipeline.process(pin.key)
        self.archive.assert_called_once_with('fixture/repo', FIRST, TOKEN)
        catalog.mark_staged.assert_called_once_with(pin, blobs.save.return_value)
        self.assertNotEqual(self.pin().key, pin.key)
        self.assertEqual(pin.commit, FIRST)

    def test_catalog_persists_pin_and_conditionally_attaches_archive_without_publishing(self):
        access = SimpleNamespace(endpoint='https://fixture.documents.azure.com',
                                 get_token=lambda: TOKEN, request=Mock())
        catalog = CosmosSnapshotCatalog(access)
        catalog.store = Mock()
        pin = self.pin()
        row = {**catalog._row(pin), '_etag': '"first"'}
        catalog.store.create.return_value = row
        catalog.store.lookup_job.return_value = row
        catalog.reserve(pin)
        self.assertEqual(catalog.store.create.call_args.args[1]['pin']['commit'], FIRST)
        self.assertEqual(catalog.load_pin(pin.key), pin)
        artifact = SnapshotArtifact('snapshots', f'github/{pin.key}/{FIRST}.tar.gz',
                                    VERSION, '"archive"', 'c' * 64, len(ARCHIVE))

        def put(method, url, headers, body):
            self.assertEqual((method, headers['If-Match']), ('PUT', '"first"'))
            self.assertTrue(url.endswith('/' + pin.key))
            return 200, {**json.loads(body), '_etag': '"updated"'}

        access.request.side_effect = put
        catalog.mark_staged(pin, artifact)
        staged = json.loads(access.request.call_args.args[-1])
        self.assertEqual(staged['phase'], 'staged')
        self.assertEqual(staged['artifact']['version'], VERSION)
        self.assertNotIn('searchable_sha', staged)
        self.head = NEXT
        self.assertEqual(snapshot_status(self.pin(), FIRST), {'head_sha': NEXT, 'searchable_sha': FIRST})

    def test_t26_push_queues_its_original_commit_not_a_later_head(self):
        catalog, outbox = Mock(), Mock()
        pipeline = SnapshotWorkflow(Mock(), self.source, catalog, Mock())
        key = 'c' * 64
        outbox.read.return_value = {
            'id': key, 'sourceKey': key, '_etag': '"queued"', 'kind': 't26_github',
            'app_id': 10, 'installation': 20, 'repository': 30, 'account': 40, 'epoch': 1,
            'tenant': 'tenant', 'collection': 'docs', 'policy': 'policy',
            'branch': 'main', 'event': 'push', 'action': 'sync', 'commit': FIRST,
            'payload_hash': 'e' * 64, 'trace_id': digest('github_trace', key)[:32],
            'phase': 'sent', 'ttl': -1,
        }
        self.head = NEXT
        raw = json.dumps({'source_key': key, 'job_id': key}).encode()
        pin = pipeline.accept_push(raw, outbox)
        outbox.read.assert_called_once_with(key)
        catalog.reserve.assert_called_once_with(pin)
        self.assertEqual(pin.commit, FIRST)
        self.app._request.assert_not_called()
        with self.assertRaises(GitHubDenied):
            pipeline.accept_push(json.dumps({'source_key': key, 'job_id': key, 'commit': NEXT}).encode(), outbox)

    def test_unselected_repository_and_wrong_collection_never_request_github(self):
        self.mappings.load.side_effect = GitHubDenied('repository not selected')
        with self.assertRaises(GitHubDenied):
            self.source.resolve(20, 31, 'tenant', 'docs', 'policy', 'main')
        self.mappings.load.side_effect = lambda *_: dict(self.current)
        with self.assertRaises(GitHubDenied):
            self.source.resolve(20, 30, 'tenant', 'other', 'policy', 'main')
        self.app.installation_token.assert_not_called()
        self.archive.assert_not_called()

    def test_revocation_or_reenrollment_during_fetch_is_rechecked(self):
        pin = self.pin()

        def change(*_):
            self.current['epoch'] = 2
            return ARCHIVE

        self.archive.side_effect = change
        with self.assertRaises(GitHubDenied):
            self.source.fetch(pin)

    def test_archive_follows_only_exact_codeload_path_and_strips_authorization(self):
        target = 'https://codeload.github.com/fixture/repo/legacy.tar.gz/' + FIRST
        res = Mock(status=200, headers={'Content-Length': str(len(ARCHIVE))})
        res.__enter__ = lambda _: res
        res.__exit__ = lambda *args: None
        res.read.return_value = ARCHIVE
        for location in (target, target.replace('codeload.github.com', 'invalid.example'),
                         target.replace(FIRST, NEXT), target.replace('/repo/', '/other/')):
            headers = Message()
            headers['Location'] = location
            opener = Mock()
            opener.open.side_effect = [HTTPError('https://api.github.com', 302, 'Found', headers, None), res]
            if location == target:
                with patch('foundry_rag.github_snapshot.github_opener', return_value=opener) as trusted:
                    self.assertEqual(download_archive('fixture/repo', FIRST, TOKEN), ARCHIVE)
                trusted.assert_called_once_with()
                self.assertEqual(opener.open.call_count, 2)
                first, second = (c.args[0] for c in opener.open.call_args_list)
                self.assertEqual(first.get_header('Authorization'), 'Bearer ' + TOKEN)
                self.assertFalse(second.has_header('Authorization'))
            else:
                with self.assertRaises(GitHubUnavailable):
                    download_archive('fixture/repo', FIRST, TOKEN, opener=opener)
                opener.open.assert_called_once()

    def test_blob_writer_requires_version_verifies_checksum_and_never_replaces_bytes(self):
        pin = self.pin()
        saved = {'x-ms-version-id': VERSION, 'etag': '"fixture"'}
        get = Mock()
        put = Mock(side_effect=lambda _, h, data: (201, {**saved, 'Content-MD5': h['Content-MD5']}))
        blobs = SnapshotBlobStore('https://fixture.blob.core.windows.net', lambda: TOKEN, put=put, get=get)
        artifact = blobs.save(pin, ARCHIVE)
        self.assertEqual(artifact.version, VERSION)
        self.assertTrue(artifact.name.endswith(FIRST + '.tar.gz'))
        self.assertEqual(put.call_args.args[1]['If-None-Match'], '*')
        put.side_effect = None
        put.return_value = (412, {})
        get.return_value = (200, saved, ARCHIVE)
        self.assertEqual(blobs.save(pin, ARCHIVE), artifact)
        get.return_value = (200, saved, b'\x1f\x8bnot the same')
        with self.assertRaises(BlobError):
            blobs.save(pin, ARCHIVE)
