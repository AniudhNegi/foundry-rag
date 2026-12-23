"""Local mocked Video Indexer receipt, scoped auth and original timeline assertions."""
from types import SimpleNamespace
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.azure_video_indexer import AzureVideoIndexer, VideoIndexerError, timeline_chunks
from foundry_rag.contracts import Modality, SourceVersion, digest

RESOURCE = '/subscriptions/11111111-1111-1111-1111-111111111111/resourceGroups/fixture/providers/Microsoft.VideoIndexer/accounts/fixture-video'
ACCOUNT = '22222222-2222-2222-2222-222222222222'
ID = 'fixture123'
SOURCE = SourceVersion('tenant', 'video', 'v1', 'reader', Modality.VIDEO)


def instance(start, end):
    return {'start': start, 'end': end, 'adjustedStart': '0:00:00', 'adjustedEnd': '0:00:00'}


PAYLOAD = {'id': ID, 'state': 'Processed', 'videos': [{'id': ID, 'insights': {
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
                                 (200, {'accessToken': 'read-fixture'}), (200, {'id': ID, 'state': 'Processing'}),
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

    def test_rejected_arm_token_keeps_existing_intent_fail_closed(self):
        wire = Mock(side_effect=VideoIndexerError("rejected fixture token", status=400))
        client = AzureVideoIndexer(RESOURCE, ACCOUNT, 'uksouth', lambda: 'arm-fixture', self.store(), wire=wire)
        raw = b'\0\0\0\x18ftypmp42synthetic'
        with self.assertRaises(VideoIndexerError):
            client.read(raw, source_scope=SOURCE.key)
        with self.assertRaisesRegex(VideoIndexerError, "prior video upload is unconfirmed"):
            client.read(raw, source_scope=SOURCE.key)
        self.assertEqual(wire.call_count, 1)
