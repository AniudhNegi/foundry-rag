from unittest import TestCase

from foundry_rag.contracts import Modality, SourceVersion
from foundry_rag.pdf_structure import layout_chunks, structured_blocks


class _Page:
    def __init__(self, text):
        self.text = text

    def extract_text(self, *, extraction_mode):
        assert extraction_mode == "layout"
        return self.text


class _Reader:
    pages = (
        _Page("# Station readings\nInitial status"),
        _Page("Station       Count  Result\n\nWest          4      Clear\nEast          8      Snow"),
        _Page("Figure 2: Station map\nObservation notes"),
    )


class PdfStructureTests(TestCase):
    def test_original_page_and_context_are_preserved(self):
        blocks = list(structured_blocks(
            (i, page.text) for i, page in enumerate(_Reader.pages, 1)
        ))
        table = [b for b in blocks if b.table_header]
        self.assertEqual(
            [(b.page, b.section, b.table_header, b.text) for b in table],
            [(2, "Station readings", "Station | Count | Result", "West | 4 | Clear"),
             (2, "Station readings", "Station | Count | Result", "East | 8 | Snow")],
        )
        figure, = [b for b in blocks if b.figure_ref]
        self.assertEqual((figure.page, figure.figure_ref), (3, "Figure 2: Station map"))
        self.assertTrue(any(b.text == "Observation notes" for b in blocks))

    def test_rows_are_indivisible_and_replay_ids_ignore_batch_size(self):
        src = SourceVersion("tenant", "src", "v1", "scope", Modality.PDF)

        def chunks(batch):
            return list(layout_chunks(src, _Reader(), limit=75, extractor_version="layout",
                                      chunker_version="v1", batch_size=batch))

        result = chunks(1)
        self.assertEqual([c.key for c in result], [c.key for c in chunks(3)])
        matches = [c for c in result if "East | 8 | Snow" in c.text]
        self.assertEqual(len(matches), 1)
        self.assertIn("Station | Count | Result", matches[0].text)
        self.assertEqual(matches[0].citation.page, 2)
        self.assertTrue(all(c.citation.source.access_policy_id == "scope" for c in result))

    def test_unaligned_or_cross_page_columns_stay_text(self):
        lines = [(1, "Left        Right"), (2, "One         Two\nPlain text")]
        blocks = list(structured_blocks(lines))
        self.assertEqual([b.text for b in blocks], ["Left        Right", "One         Two", "Plain text"])
        self.assertTrue(all(not b.table_header for b in blocks))

    def test_invalid_or_duplicate_page_number(self):
        for pages in ([(0, "invalid")], [(4, "one"), (4, "duplicate")]):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                list(structured_blocks(pages))
