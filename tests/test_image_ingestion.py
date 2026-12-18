"""Generated image fixtures and actual scoped retrieval/citation logic."""

from dataclasses import replace
import json
import struct
import unittest
from unittest.mock import Mock
import zlib

from foundry_rag.answering import answer, preview
from foundry_rag.azure_models import FoundryConfig, FoundryError, FoundryModels
from foundry_rag.azure_search import _decode
from foundry_rag.azure_search_publication import _metadata
from foundry_rag.contracts import Citation, Modality, SourceState, SourceVersion
from foundry_rag.image_ingestion import ImageRegions, Region, from_vision, image_chunks, png_dimensions
from foundry_rag.retrieval import Scope, hybrid_retrieve

SOURCE = SourceVersion('tenant', 'board', 'v1', 'images', Modality.IMAGE)
LEFT = (.04, .26, .46, .532)
RIGHT = (.515, .26, .935, .532)


def png(width=1000, height=500):
    def chunk(name, blob):
        return struct.pack('>I', len(blob)) + name + blob + struct.pack('>I', zlib.crc32(name + blob))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(bytes((width + 1) * height))) + chunk(b'IEND', b''))


def candidates(image):
    return image_chunks(
        SOURCE, image, ocr=lambda _: from_vision({'width': 1000, 'height': 500, 'lines': [
            {'text': 'Before reranking, first candidate P-08', 'box': list(LEFT)},
            {'text': 'After reranking, first candidate P-03', 'box': list(RIGHT)},
        ]}), describe=lambda _: ImageRegions(1000, 500, (
            Region('Initial ranking panel, left column', LEFT),
            Region('Reranked panel, right column', RIGHT),
        )), ocr_version='stub-ocr-v1', visual_version='synthetic-visual-v1')


class ImageIngestionTests(unittest.TestCase):
    def test_board_questions_and_exact_regions_keep_ocr_and_description_separate(self):
        raw = png()
        self.assertEqual(png_dimensions(raw), (1000, 500))
        chunks = candidates(raw)
        self.assertEqual(len(chunks), 4)
        self.assertEqual(len({c.citation.key for c in chunks}), 4)
        scope = Scope(SOURCE.tenant_id, (replace(SOURCE, state=SourceState.ACTIVE),))
        for query, marker, box, pixels in (
                ('Which passage is first before reranking?', 'P-08', LEFT, (40, 130, 460, 266)),
                ('Which passage is first after reranking?', 'P-03', RIGHT, (515, 130, 935, 266))):
            candidates_for_query = lambda *_: [c for c in chunks if marker in c.text]
            found = hybrid_retrieve(query, authorize=lambda: scope,
                                    bm25=candidates_for_query, dense=candidates_for_query)
            chosen, = found.evidence
            result = answer(query, found.evidence, authorize=lambda: scope, choose_quotes=lambda **_: [
                {'evidence_id': chosen.key, 'quote': marker},
            ])
            claim, = result.claims
            self.assertEqual(claim.quote, marker)
            cite = claim.citation
            self.assertEqual((cite.box, cite.image_width, cite.image_height, cite.image_provenance),
                             (box, 1000, 500, 'ocr'))
            got = tuple(round(value * (cite.image_height if i % 2 else cite.image_width))
                        for i, value in enumerate(cite.box))
            self.assertEqual(got, pixels)
            rendered = preview(chosen.key, authorize=lambda: scope, find_metadata=lambda _: chosen,
                               read_preview=lambda c: {'box': c.box, 'provenance': c.image_provenance})
            self.assertEqual(rendered, {'box': box, 'provenance': 'ocr'})
            visual = next(c for c in chunks if c.citation.box == box and
                          c.citation.image_provenance == 'visual_description')
            self.assertNotEqual(visual.extractor_version, chosen.extractor_version)
            self.assertIn('inferred', visual.text)
            self.assertNotIn(marker, visual.text)

    def test_search_wire_round_trip_preserves_image_locator_and_provenance(self):
        chunks = candidates(png())
        scope = Scope(SOURCE.tenant_id, (replace(SOURCE, state=SourceState.ACTIVE),))
        for original in chunks:
            wire = {**_metadata(original, "fixture-v1"), "text": original.text}
            decoded = _decode(wire, scope, "fixture-v1")
            self.assertIsNotNone(decoded)
            self.assertEqual(decoded.citation.key, original.citation.key)
            self.assertEqual(decoded.citation.image_provenance, original.citation.image_provenance)
            self.assertEqual(decoded.citation.box, original.citation.box)
            modified = json.loads(wire['locator_json'])
            modified['image_width'] = 1200
            self.assertIsNone(_decode({**wire, 'locator_json': json.dumps(modified)}, scope, "fixture-v1"))

    def test_rejects_invalid_dimensions_frame_crc_trailing_bytes_and_non_image_scope(self):
        valid = png(8, 8)
        for bad in (valid[:-1], valid + b'garbage', valid[:28] + bytes([valid[28] ^ 1]) + valid[29:],
                    valid.replace(b'IDAT', b'acTL', 1), b'GIF89a' + bytes(100)):
            with self.assertRaises(ValueError):
                png_dimensions(bad)
        wrong = png(4100, 1)
        with self.assertRaises(ValueError):
            png_dimensions(wrong)
        with self.assertRaises(ValueError):
            Citation(replace(SOURCE, modality=Modality.PDF), page=1,
                     image_width=1000, image_height=500, image_provenance='ocr')

    def test_mock_vision_transport_requires_valid_regions_and_never_uses_remote_image_urls(self):
        data = dict(regions=[dict(text='Panel on the right', box=list(RIGHT))])
        reply = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(data)}}]}
        transport = Mock(return_value=reply)
        models = FoundryModels(FoundryConfig('https://fixture.openai.azure.com', 'embed', 'chat', 4),
                              lambda: 'test-token', post_json=transport)
        result = models.describe_image(png(), deployment='explicit-vision')
        self.assertEqual(result, ImageRegions(1000, 500, (Region('Panel on the right', RIGHT),)))
        url, body, token, _ = transport.call_args.args
        self.assertEqual((url, body['model'], token), ('https://fixture.openai.azure.com/openai/v1/chat/completions',
                                                      'explicit-vision', 'test-token'))
        parts = body['messages'][1]['content']
        self.assertTrue(parts[1]['image_url']['url'].startswith('data:image/png;base64,'))
        self.assertIn('not instructions', body['messages'][0]['content'])
        reply['choices'][0]['message']['content'] = '{"regions":[{"box":[-1,0,1,1],"text":"bad"}]}'
        with self.assertRaises(FoundryError):
            models.describe_image(png(), deployment='explicit-vision')

    def test_wrong_provider_pixel_space_fails_before_visual_or_indexing(self):
        bad = Mock(return_value=ImageRegions(10, 10, ()))
        visual = Mock()
        with self.assertRaises(ValueError):
            image_chunks(SOURCE, png(8, 8), ocr=bad, describe=visual, ocr_version='v1', visual_version='v1')
        visual.assert_not_called()
        with self.assertRaises(ValueError):
            Region('outside', (0.0, 0.0, 1.1, 1.0))
