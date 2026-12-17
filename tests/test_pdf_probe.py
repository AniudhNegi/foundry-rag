"""Use synthetic layout strings; CI needs neither the workbook nor a PDF dependency."""

from unittest import TestCase

from foundry_rag.contracts import Modality, SourceState, SourceVersion
from foundry_rag.pdf_probe import layout_pages, lookup


class Page:
    def __init__(self, text):
        self.text = text

    def extract_text(self, *, extraction_mode):
        assert extraction_mode == "layout"
        return self.text


class Reader:
    def __init__(self, *pages):
        self.pages = tuple(Page(text) for text in pages)


class PdfProbeTests(TestCase):
    source = SourceVersion("t", "manual", "v1", "policy", Modality.PDF, SourceState.ACTIVE)
    header = "Item  Units  Rating"
    row = "B  12  0.75"

    def run_lookup(self, reader, **kwargs):
        return lookup(reader, source=self.source, extractor_version="test",
                      key_column="item", key="b", value_column="rating", **kwargs)

    def test_cross_range_citation_and_stable_id(self):
        reader = Reader("", "ignored text", f"{self.header}\n\n{self.row}", "")
        result = self.run_lookup(reader, batch_size=2)
        self.assertEqual((result["value"], result["page"], result["pages_scanned"]),
                         ("0.75", 3, 4))
        self.assertEqual(result["evidence_id"], self.run_lookup(reader)["evidence_id"])

    def test_header_cannot_cross_page_or_prose_boundary(self):
        reader = Reader(self.header, self.row, f"{self.header}\nOther passage\n{self.row}")
        result = self.run_lookup(reader)
        self.assertEqual(result["status"], "insufficient_or_ambiguous_evidence")
        self.assertNotIn("value", result)

    def test_multiple_matching_rows_abstain(self):
        table = f"{self.header}\n{self.row}"
        result = self.run_lookup(Reader(table, table))
        self.assertEqual(result["status"], "insufficient_or_ambiguous_evidence")

    def test_revoked_preview_cannot_resolve_page(self):
        result = self.run_lookup(Reader(f"{self.header}\n{self.row}"), revoke_preview=True)
        self.assertIsNone(result["page"])
        self.assertEqual(result["preview_status"], "denied")

    def test_invalid_range_size(self):
        with self.assertRaises(ValueError):
            list(layout_pages(Reader("abc"), 65))
