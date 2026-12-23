"""Local mocked Video Indexer receipt, scoped auth and original timeline assertions."""
from types import SimpleNamespace
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.azure_video_indexer import AzureVideoIndexer, VideoIndexerError, timeline_chunks
from foundry_rag.contracts import Modality, SourceVersion, digest
from foundry_rag.operations import observe_with, operation

RESOURCE = '/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/fixture/providers/Microsoft.VideoIndexer/accounts/fixture-video'
ACCOUNT = '22222222-2222-2222-2222-222222222222'
ID = 'fixture123'
SOURCE = SourceVersion('tenant', 'video', 'v1', 'reader', Modality.VIDEO)


def instance(start, end):
    return {'start': start, 'end': end, 'adjustedStart': '0:00:00', 'adjustedEnd': '0:00:00'}


PAYLOAD = {'id': ID, 'accountId': ACCOUNT, 'privacyMode': 'Private', 'state': 'Processed', 'videos': [{'id': ID, 'insights': {
    'duration': {'time': '0:00:03'},
    'transcript': [{'text': 'Fixture narration', 'instances': [instance('0:00:00.1', '0:00:00.7')]}],
    'ocr': [{'text': 'Fixture OCR 42', 'instances': [instance('0:00:01', '0:00:01.5')]}],
    'shots': [{'tags': ['Wide'], 'instances': [instance('0:00:02', '0:00:03')],
               'keyFrames': [{'instances': [instance('0:00:02.2', '0:00:02.3')]}]}],
}}]}


class VideoIndexerTests(TestCase):
    def store(self):
        data = {}
        return SimpleNamespace(load=data.get, save=lambda k, v: data.setdefault(k, v))

    def test_timeline_uses_source_times_and_actual_shot_anchor(self):
        chunks = timeline_chunks(SOURCE, PAYLOAD, ID, 'fixture-v1')
        self.assertEqual([(c.citation.video_track, c.citation.start_ms, c.citation.end_ms, c.citation.frame_ms) for c in chunks],
                         [('narration', 100, 700, None), ('ocr', 1000, 1500, 1000), ('scene', 2000, 3000, 2200)])
        self.assertEqual(chunks[1].text, 'Fixture OCR 42')
        self.assertTrue(all(c.citation.source == SOURCE for c in chunks))
        with self.assertRaises(VideoIndexerError):
            timeline_chunks(SOURCE, PAYLOAD, 'other', 'fixture-v1')

    def test_private_upload_and_resume_without_second_submit(self):
        wire = Mock(side_effect=[(200, {'accessToken': 'edit-fixture'}), (200, {'id': ID}),
                                 (200, {'accessToken': 'read-fixture'}), (200, {'id': ID, 'accountId': ACCOUNT, 'privacyMode': 'Private', 'state': 'Processing'}),
                                 (200, {'accessToken': 'read-fixture'}), (200, PAYLOAD)])
        client = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'arm-fixture', self.store(), wire=wire)
        raw = b'\0\0\0\x18ftypmp42synthetic'
        with self.assertRaises(VideoIndexerError) as error:
            client.read(raw, source_scope=SOURCE.key)
        self.assertTrue(error.exception.transient)
        self.assertEqual(client.read(raw, source_scope=SOURCE.key), (ID, PAYLOAD))
        calls = wire.call_args_list
        self.assertEqual(len([c for c in calls if c.args[0] == 'POST' and '.api.videoindexer.ai/' in c.args[1]]), 1)
        self.assertIn('privacy=Private', calls[1].args[1])
        self.assertIn('streamingPreset=NoStreaming', calls[1].args[1])
        self.assertIn(raw, calls[1].args[3])
        self.assertIn(b'"scope": "Video"', calls[2].args[3])
        expected = "https://management.azure.com" + RESOURCE + "/generateAccessToken?api-version=2025-04-01"
        self.assertEqual([calls[i].args[1] for i in (0, 2, 4)], [expected] * 3)
        self.assertNotIn("2024-04-01", repr(calls))

    def test_ambiguous_submit_is_not_repeated(self):
        wire = Mock(side_effect=[(200, {'accessToken': 'edit-fixture'}), VideoIndexerError('lost response', transient=True)])
        client = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'arm-fixture', self.store(), wire=wire)
        raw = b'\0\0\0\x18ftypmp42synthetic'
        for _ in range(2):
            with self.assertRaises(VideoIndexerError):
                client.read(raw, source_scope=SOURCE.key)
        self.assertEqual(wire.call_count, 2)

    def test_existing_old_release_intent_blocks_new_token_or_upload(self):
        raw = b'\0\0\0\x18ftypmp42synthetic'
        store = self.store()
        wire = Mock()
        client = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'arm-fixture', store, wire=wire)
        # Identical pre-fix v1 checkpoint identity: a token API correction is
        # not authority to repeat an ambiguous prior paid submission.
        old_key = digest("vi-source-v1", SOURCE.key, sha256(raw).hexdigest(), RESOURCE, client.base)
        store.save(digest("vi-intent", old_key), b"0"*32)
        with self.assertRaisesRegex(VideoIndexerError, "prior video upload is unconfirmed"):
            client.read(raw, source_scope=SOURCE.key)
        wire.assert_not_called()

    def test_pre_submit_token_rejection_does_not_strand_source(self):
        wire = Mock(side_effect=[VideoIndexerError("rejected fixture token", status=429, retry_after=9),
                                 (200, {'accessToken': 'edit-fixture'}), (200, {'id': ID}),
                                 (200, {'accessToken': 'read-fixture'}), (200, PAYLOAD)])
        store = self.store()
        client = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'arm-fixture', store, wire=wire)
        raw = b'\0\0\0\x18ftypmp42synthetic'
        traces = []
        with observe_with(traces.append), self.assertRaises(VideoIndexerError):
            with operation('extract', version=SOURCE.key):
                client.read(raw, source_scope=SOURCE.key)
        self.assertEqual(traces[0]['provider_status'], 429)
        self.assertEqual(traces[0]['provider_retry_after_s'], 9)
        self.assertNotIn('fixture token', repr(traces))
        key = digest("vi-source-v1", SOURCE.key, sha256(raw).hexdigest(), RESOURCE, client.base)
        self.assertIsNone(store.load(digest('vi-intent', key)))
        self.assertEqual(client.read(raw, source_scope=SOURCE.key), (ID, PAYLOAD))
        uploads = [c for c in wire.call_args_list if c.args[0] == 'POST' and '.api.videoindexer.ai/' in c.args[1]]
        self.assertEqual(len(uploads), 1)

    def test_upload_http_failure_is_logged_but_remains_fenced(self):
        wire = Mock(side_effect=[(200, {'accessToken': 'secret-fixture'}),
                                 VideoIndexerError('raw secret body', status=503, retry_after=10)])
        client = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'arm-fixture', self.store(), wire=wire)
        raw = b'\0\0\0\x18ftypmp42synthetic'
        traces = []
        with observe_with(traces.append), self.assertRaises(VideoIndexerError) as error:
            with operation('extract', version=SOURCE.key):
                client.read(raw, source_scope=SOURCE.key)
        self.assertIsNone(error.exception.status)
        self.assertFalse(error.exception.transient)
        self.assertEqual(traces[0]['provider_status'], 503)
        self.assertEqual(traces[0]['provider_retry_after_s'], 10)
        self.assertNotIn('secret', repr(traces))
        with self.assertRaisesRegex(VideoIndexerError, 'prior video upload is unconfirmed'):
            client.read(raw, source_scope=SOURCE.key)
        self.assertEqual(wire.call_count, 2)

    def test_private_account_readback_is_mandatory_and_never_reuploads(self):
        raw = b'\0\0\0\x18ftypmp42synthetic'
        for field, bad in [('privacyMode', None), ('privacyMode', 'Public'),
                           ('accountId', None), ('accountId', '33333333-3333-3333-3333-333333333333')]:
            with self.subTest(field=field, bad=bad):
                payload = dict(PAYLOAD)
                if bad is None:
                    payload.pop(field)
                else:
                    payload[field] = bad
                wire = Mock(side_effect=[(200, {'accessToken': 'edit-fixture'}), (200, {'id': ID}),
                                         (200, {'accessToken': 'read-fixture'}), (200, payload),
                                         (200, {'accessToken': 'read-fixture'}), (200, PAYLOAD)])
                client = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'arm-fixture', self.store(), wire=wire)
                with self.assertRaises(VideoIndexerError):
                    client.read(raw, source_scope=SOURCE.key)
                self.assertEqual(client.read(raw, source_scope=SOURCE.key), (ID, PAYLOAD))
                uploads = [c for c in wire.call_args_list if c.args[0] == 'POST' and '.api.videoindexer.ai/' in c.args[1]]
                self.assertEqual(len(uploads), 1)

    def test_token_before_fence_does_not_let_racing_worker_submit_again(self):
        raw = b'\0\0\0\x18ftypmp42synthetic'
        store = self.store()
        wire = Mock()
        client = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'arm-fixture', store, wire=wire)
        key = digest('vi-source-v1', SOURCE.key, sha256(raw).hexdigest(), RESOURCE, client.base)
        intent = digest('vi-intent', key)

        def competitor(*args):
            # Rival commits while the current worker is obtaining its token.
            store.save(intent, b'rival')
            store.save(key, ID.encode('ascii'))
            return (200, {'accessToken': 'edit-fixture'})

        calls = iter([competitor, lambda *args: (200, {'accessToken': 'read-fixture'}),
                      lambda *args: (200, PAYLOAD)])
        wire.side_effect = lambda *args: next(calls)(*args)
        self.assertEqual(client.read(raw, source_scope=SOURCE.key), (ID, PAYLOAD))
        self.assertEqual(store.load(intent), b'rival')
        self.assertEqual([c.args[0] for c in wire.call_args_list], ['POST', 'POST', 'GET'])
        self.assertTrue(all('.api.videoindexer.ai/' not in c.args[1] for c in wire.call_args_list[:2]))
