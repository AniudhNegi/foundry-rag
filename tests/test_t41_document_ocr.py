"""No network: verify asynchronous, pinned OCR receipt and exact PNG coordinates."""
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.azure_document_ocr import AzureDocumentOCR, OCRError
from test_image_ingestion import png

SCOPE = "a" * 64
URL = "https://fixture.cognitiveservices.azure.com/documentintelligence/documentModels/prebuilt-read/analyzeResults/11111111-1111-1111-1111-111111111111?api-version=2024-11-30"
PAYLOAD = {"status": "succeeded", "analyzeResult": {"apiVersion": "2024-11-30", "modelId": "prebuilt-read",
           "pages": [{"pageNumber": 1, "unit": "pixel", "width": 1000, "height": 500,
                     "lines": [{"content": "Fixture 42", "polygon": [100, 100, 300, 100, 300, 200, 100, 200]}]}]}}


class OCRTests(TestCase):
    def store(self):
        from types import SimpleNamespace
        data = {}
        return SimpleNamespace(load=data.get, save=lambda k, v: data.setdefault(k, v))

    def test_resume_same_operation_and_exact_pixel_space(self):
        wire = Mock(side_effect=[(202, {"Operation-Location": URL}, None),
                                 (200, {"Retry-After": "4"}, {"status": "running"}), (200, {}, PAYLOAD)])
        ocr = AzureDocumentOCR("https://fixture.cognitiveservices.azure.com", lambda: "synthetic", self.store(), wire=wire)
        with self.assertRaises(OCRError) as error:
            ocr.read(png(), source_scope=SCOPE)
        self.assertTrue(error.exception.transient)
        self.assertEqual(error.exception.retry_after, 4)
        result = ocr.read(png(), source_scope=SCOPE)
        self.assertEqual((result.width, result.height), (1000, 500))
        row, = result.regions
        self.assertEqual((row.text, row.box), ("Fixture 42", (.1, .2, .3, .4)))
        self.assertEqual([c.args[0] for c in wire.call_args_list], ["POST", "GET", "GET"])
        self.assertTrue(all(c.args[2] == "synthetic" for c in wire.call_args_list))

    def test_rejects_untrusted_operation_and_never_resubmits_ambiguous(self):
        for attack in (URL.replace("fixture.cognitiveservices.azure.com", "outside.example"),
                       URL + "&secret=other", URL.replace("prebuilt-read", "custom-model")):
            wire = Mock(return_value=(202, {"Operation-Location": attack}, None))
            ocr = AzureDocumentOCR("https://fixture.cognitiveservices.azure.com", lambda: "synthetic", self.store(), wire=wire)
            with self.assertRaises(OCRError):
                ocr.read(png(), source_scope=SCOPE)
            with self.assertRaises(OCRError):
                ocr.read(png(), source_scope=SCOPE)
            self.assertEqual(wire.call_count, 1)
        wire = Mock(side_effect=OCRError("timeout", transient=True))
        ocr = AzureDocumentOCR("https://fixture.cognitiveservices.azure.com", lambda: "synthetic", self.store(), wire=wire)
        with self.assertRaises(OCRError):
            ocr.read(png(), source_scope=SCOPE)
        with self.assertRaises(OCRError):
            ocr.read(png(), source_scope=SCOPE)
        self.assertEqual(wire.call_count, 1)

    def test_checkpointed_visual_keeps_first_result_and_distinct_provenance(self):
        from foundry_rag.contracts import SourceVersion, Modality
        from foundry_rag.image_ingestion import checkpointed_visual, ImageRegions, Region
        source = SourceVersion("tenant", "synthetic", "v1", "reader", Modality.IMAGE)
        provider = Mock(return_value=ImageRegions(1000, 500, (Region("Visual only", (0., 0., 1., 1.)),)))
        cache = self.store()
        first = checkpointed_visual(source, png(), provider=provider, provider_version="v1", checkpoints=cache)
        second = checkpointed_visual(source, png(), provider=provider, provider_version="v1", checkpoints=cache)
        self.assertEqual(first, second)
        self.assertEqual(provider.call_count, 1)
