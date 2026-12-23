"""Synthetic table rows and line numbers; no private fixtures."""

import unittest

from foundry_rag.chunking import PdfBlock, pdf_chunks, text_chunks
from foundry_rag.contracts import Modality, SourceVersion


class ChunkingTests(unittest.TestCase):
    def source(self, modality, policy="acl-a"):
        return SourceVersion("tenant-a", "source-a", "v1", policy, modality)

    def test_table_row_and_headers_survive_bounded_chunks(self):
        source = self.source(Modality.PDF)
        rows = [
            PdfBlock(63, "BM25 scores", "A | 0.49", "Document | Score"),
            PdfBlock(63, "BM25 scores", "D | 1.29", "Document | Score"),
            PdfBlock(64, "Summary", "Next page"),
        ]
        opts = dict(limit=45, extractor_version="fixture", chunker_version="v1")
        first = list(pdf_chunks(source, rows, **opts))
        second = list(pdf_chunks(source, rows, **opts))
        self.assertEqual([c.key for c in first], [c.key for c in second])
        winner = next(c for c in first if "D | 1.29" in c.text)
        self.assertEqual(winner.citation.page, 63)
        self.assertIn("Document | Score", winner.text)
        self.assertEqual(winner.citation.source.access_policy_id, "acl-a")
        self.assertEqual(first[-1].citation.page, 64)
        self.assertEqual(first[-1].key, next(pdf_chunks(source, rows[2:], **opts)).key)

    def test_streams_physical_text_coordinates(self):
        source = self.source(Modality.TEXT, "acl-restricted")
        opts = dict(limit=10, extractor_version="text", chunker_version="v1")
        lines = ["\n", "alpha\n", "beta\n", "gamma\n"]
        first, second = text_chunks(source, iter(lines), **opts)
        self.assertEqual(first.text, "alpha\nbeta")
        self.assertEqual((first.citation.line_start, first.citation.line_end), (2, 3))
        self.assertEqual(second.citation.line_start, 4)
        self.assertEqual(second.citation.source.access_policy_id, "acl-restricted")
        self.assertEqual(first.key, next(text_chunks(source, iter(lines), **opts)).key)

    def test_fails_closed_instead_of_cutting_evidence(self):
        opts = dict(limit=3, extractor_version="fixture", chunker_version="v1")
        with self.assertRaises(ValueError):
            list(pdf_chunks(self.source(Modality.PDF), [PdfBlock(1, "", "long row")], **opts))
        with self.assertRaises(ValueError):
            list(text_chunks(self.source(Modality.TEXT), ["01234\n"], **opts))
