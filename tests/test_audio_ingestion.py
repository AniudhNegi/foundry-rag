"""Generated PCM fixture, exact audio timestamps, and authenticated clip playback."""

from base64 import b64encode
from hashlib import md5, sha256
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.audio_ingestion import (Utterance, audio_chunks, audio_clip, ingest_audio, pcm,
                                         segments, wave_bytes)
from foundry_rag.azure_blob import AzureBlob
from foundry_rag.azure_blob_writer import AzureBlobWriter
from foundry_rag.azure_speech import AzureSpeech, SpeechError
from foundry_rag.azure_audio_checkpoints import AzureAudioCheckpoints
from foundry_rag.azure_blob import BlobError
from azure.core.exceptions import ResourceExistsError
from foundry_rag.contracts import Citation, Modality, SourceVersion
from foundry_rag.cosmos_publication import CosmosPublicationCatalog
from foundry_rag.entra_api import document_app
from foundry_rag.publication import publish
from test_cosmos_publication import FakeCosmos, SyntheticIndex


SOURCE = SourceVersion('tenant', 'mock-audio', 'v1', 'acl', Modality.AUDIO)


class Checkpoints:
    def __init__(self):
        self.rows = {}

    def load(self, key):
        return self.rows.get(key)

    def save(self, key, data):
        return self.rows.setdefault(key, data)


def fixture_audio():
    # Distinct samples let the fixture assert exact clip byte boundaries.
    return wave_bytes(b'\x01\x00' * 64_000 + b'\x02\x00' * 64_000 + b'\x03\x00' * 16_000)


class AudioTests(TestCase):
    def test_retry_skips_completed_segment_and_preserves_exact_offsets(self):
        raw, store = fixture_audio(), Checkpoints()
        first = Utterance(100, 600, 'intro')
        keyword = Utterance(250, 1700, 'Copper Lantern')
        last = Utterance(50, 110, 'end')
        provider = Mock(side_effect=[(first,), OSError('synthetic temporary failure')])
        with self.assertRaises(OSError):
            audio_chunks(SOURCE, raw, transcribe=provider, checkpoints=store, provider_version='mock-v1', segment_ms=4000)
        self.assertEqual(len(store.rows), 1)
        retry = Mock(side_effect=[(keyword, keyword), (last,)])
        items = audio_chunks(SOURCE, raw, transcribe=retry, checkpoints=store,
                            provider_version='mock-v1', segment_ms=4000)
        self.assertEqual(retry.call_count, 2)
        self.assertEqual([(c.text, c.citation.start_ms, c.citation.end_ms) for c in items],
                         [('intro', 100, 700), ('Copper Lantern', 4250, 5950), ('end', 8050, 8160)])
        self.assertEqual(len({c.key for c in items}), 3)
        never = Mock(side_effect=AssertionError('already checkpointed'))
        self.assertEqual(audio_chunks(SOURCE, raw, transcribe=never, checkpoints=store,
                                      provider_version='mock-v1', segment_ms=4000), items)
        self.assertEqual(pcm(audio_clip(raw, items[1].citation)), b'\x02\x00' * (1700 * 16))

    def test_mock_speech_request_is_keyless_bounded_and_returns_relative_phrases(self):
        segment = next(iter(segments(SOURCE, fixture_audio(), segment_ms=4000, provider_version='mock-v1')))
        post = Mock(return_value={'phrases': [{'text': 'Copper Lantern', 'offsetMilliseconds': 300,
                                               'durationMilliseconds': 800}]})
        speech = AzureSpeech('https://fixture.cognitiveservices.azure.com', lambda: 'test-token', post=post)
        self.assertEqual(speech.transcribe(segment.audio), (Utterance(300, 800, 'Copper Lantern'),))
        url, body, headers, _ = post.call_args.args
        self.assertIn('api-version=2025-10-15', url)
        self.assertEqual(headers['Authorization'], 'Bearer test-token')
        self.assertNotIn('Ocp-Apim-Subscription-Key', headers)
        self.assertIn(segment.audio, body)
        post.return_value = {'phrases': [{'text': 'bad', 'offsetMilliseconds': -1, 'durationMilliseconds': 10}]}
        with self.assertRaises(SpeechError):
            speech.transcribe(segment.audio)

    def test_audio_publication_answer_clip_playback_and_inflight_revocation(self):
        raw, transport = fixture_audio(), FakeCosmos()
        catalog = CosmosPublicationCatalog('https://example.documents.azure.com', SOURCE.tenant_id, SOURCE.source_id,
                                           lambda: 'fixture', request=transport.request)
        blob_data = {}
        version = '2026-12-18T14:00:00.0000000Z'

        def put(url, headers, content):
            self.assertEqual(headers['Content-Type'], 'audio/wav')
            self.assertEqual(headers['If-None-Match'], '*')
            blob_data[url] = content
            return 201, {'Content-MD5': b64encode(md5(content, usedforsecurity=False).digest()).decode(),
                         'x-ms-version-id': version, 'ETag': '"fixture"'}

        allowed = {'read': True}
        revoke_during = {'enabled': False}

        def get(url, headers, count):
            self.assertEqual(headers['If-Match'], '"fixture"')
            self.assertIn('versionid=', url)
            raw_clip = blob_data[url.split('?')[0]]
            self.assertEqual(len(raw_clip), count)
            if revoke_during['enabled']:
                allowed['read'] = False
            return 206, {'ETag': '"fixture"', 'Content-Range': f'bytes 0-{count - 1}/{count}',
                         'x-ms-version-id': version}, raw_clip

        blob_writer = AzureBlobWriter('https://fixture.blob.core.windows.net', 'derived', lambda: 'fixture', put=put)
        reader = AzureBlob('https://fixture.blob.core.windows.net', frozenset({'derived'}), lambda: 'fixture', get=get)
        evidence = []
        index = SyntheticIndex()

        def write(source, chunks, **kw):
            evidence.extend(chunks)
            return publish(source, chunks, dimensions=1, embedding_version='fixture-e1', index=index, **kw)

        ingest_audio(SOURCE, raw, transcribe=lambda _: (Utterance(0, 4481, 'The warm-up is Copper Lantern.'),),
                     checkpoints=Checkpoints(), provider_version='fixture-v1', catalog=catalog,
                     blob_writer=blob_writer, search_writer=SimpleNamespace(publish=write), embed=lambda rows: [[0.5] for _ in rows],
                     expected_revision=None)
        stored, = blob_data.values()
        self.assertGreater(len(stored), 65_536)  # Speech utterances are larger than ordinary text previews.
        self.assertEqual(pcm(stored), pcm(raw)[:4481 * 32])
        chunk, = evidence
        search = Mock()
        search.config = SimpleNamespace(dimensions=1, embedding_version='fixture-e1')
        search.retrieve.side_effect = lambda q, authorize, **_: SimpleNamespace(
            evidence=(chunk,) if authorize().permits(chunk) else ())
        search.find_evidence.return_value = chunk
        models = Mock()
        models.config = SimpleNamespace(dimensions=1)
        models.choose_quotes.return_value = [{'evidence_id': chunk.key, 'quote': 'Copper Lantern'}]
        tokens = Mock()
        tokens.authenticate.return_value = SimpleNamespace(tenant_id=SOURCE.tenant_id)
        app = document_app(tokens, allowed=lambda *_: allowed['read'], load_status=lambda *_: 'ready',
                           open_catalog=lambda *_: catalog, can_read=lambda *_: allowed['read'],
                           search=search, blob=reader, models=models)

        def call(path, message=None):
            body = json.dumps(message).encode() if message else b''
            headers = []
            env = {'PATH_INFO': path, 'REQUEST_METHOD': 'POST' if message else 'GET',
                   'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)),
                   'wsgi.input': BytesIO(body)}
            result = b''.join(app(env, lambda status, values: headers.append((status, dict(values)))))
            return headers[0][0], headers[0][1], result

        base = '/v1/collections/fixtures/sources/mock-audio'
        status, _, reply = call(base + '/answer', {'question': 'What is the spoken warm-up?'})
        self.assertEqual(status, '200 OK')
        claim, = json.loads(reply)['claims']
        self.assertEqual(claim['quote'], 'Copper Lantern')
        metadata = json.loads(call(claim['citation_url'])[2])
        self.assertEqual(metadata['locator'], {'start_ms': 0, 'end_ms': 4481})
        status, headers, playback = call(metadata['media_url'])
        self.assertEqual((status, headers['Content-Type'], playback), ('200 OK', 'audio/wav', stored))
        revoke_during['enabled'] = True
        self.assertEqual(call(metadata['media_url'])[0], '404 Not Found')

    def test_version_pinned_checkpoint_uses_create_only_and_keeps_first_winner(self):
        data, key, version = b'{"fixture":"transcript"}', 'b' * 64, '2026-12-18T14:00:00.0000000Z'
        request = Mock()
        unversioned, versioned = Mock(), Mock()
        request.get_blob_client.side_effect = lambda container, name, version_id: (
            unversioned if version_id is None else versioned)
        unversioned.upload_blob.side_effect = ResourceExistsError("fixture conflict")
        unversioned.get_blob_properties.return_value = SimpleNamespace(
            version_id=version, etag='"winner"', size=len(data), metadata={'sha256': sha256(data).hexdigest()})
        download = versioned.download_blob.return_value
        download.properties = SimpleNamespace(version_id=version, etag='"winner"')
        download.readall.return_value = data
        adapter = AzureAudioCheckpoints(request)
        self.assertEqual(adapter.save(key, b'another model result'), data)
        self.assertEqual(unversioned.upload_blob.call_args.kwargs['overwrite'], False)
        self.assertEqual(request.get_blob_client.call_args.kwargs['version_id'], version)
        self.assertEqual(versioned.download_blob.call_args.kwargs['etag'], '"winner"')
        download.readall.return_value = b'modified fixture content'
        with self.assertRaises(BlobError):
            adapter.load(key)

    def test_fails_closed_on_out_of_window_provider_offsets_and_wrong_riff(self):
        raw = fixture_audio()
        with self.assertRaises(ValueError):
            pcm(raw + b'extra')
        with self.assertRaises(ValueError):
            audio_chunks(SOURCE, raw, transcribe=lambda _: [Utterance(3900, 200, 'outside')],
                         checkpoints=Checkpoints(), provider_version='fixture', segment_ms=4000)
        with self.assertRaises(ValueError):
            audio_clip(raw, Citation(SOURCE, start_ms=8990, end_ms=9020))
