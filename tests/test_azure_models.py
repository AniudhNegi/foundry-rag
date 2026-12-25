import json
from unittest import TestCase

from foundry_rag.answering import SYSTEM_RULE, answer
from foundry_rag.azure_models import FoundryConfig, FoundryError, FoundryModels
from foundry_rag.chunking import text_chunks
from foundry_rag.contracts import Modality, SourceState, SourceVersion
from foundry_rag.retrieval import Scope


class FoundryModelsTests(TestCase):
    config = FoundryConfig("https://dev-demo.openai.azure.com", "embed", "chat", 2)

    def test_embedding_records_are_reordered_to_match_input(self):
        def post(url, body, token, timeout):
            self.assertTrue(url.endswith("/openai/v1/embeddings"))
            self.assertEqual((body["dimensions"], body["input"], body["model"]), (2, ["A", "B"], "embed"))
            self.assertEqual((token, timeout), ("fake", 20))
            return {"data": [{"index": 1, "embedding": [1, 2]},
                             {"index": 0, "embedding": [3, 4]}]}

        models = FoundryModels(self.config, lambda: "fake", post_json=post)
        self.assertEqual(models.embed(["A", "B"]), [[3, 4], [1, 2]])

    def test_bad_embedding_shapes_fail_closed(self):
        for row in ({"index": 1, "embedding": [1, 2]}, {"index": 0, "embedding": [1]},
                    {"index": 0, "embedding": [True, 2]}, {"index": 0, "embedding": [float("nan"), 2]}):
            with self.subTest(row=row), self.assertRaises(FoundryError):
                models = FoundryModels(self.config, lambda: "fake",
                                       post_json=lambda *args: {"data": [row]})
                models.embed(["A"])

    def test_chat_keeps_evidence_untrusted_and_rejects_hallucinated_quote(self):
        source = SourceVersion("t", "note", "v1", "field", Modality.TEXT, SourceState.ACTIVE)
        chunk, = text_chunks(source, ["Alder"], limit=40, extractor_version="t", chunker_version="v1")
        scope = Scope("t", (source,))

        def post(url, body, token, timeout):
            self.assertTrue(url.endswith("/openai/v1/chat/completions"))
            system, user = body["messages"]
            self.assertIn(SYSTEM_RULE, system["content"])
            self.assertNotIn("Alder", system["content"])
            self.assertEqual(json.loads(user["content"])["evidence"][0]["untrusted_text"], "Alder")
            self.assertNotIn(': ', user["content"])
            self.assertEqual(body["max_completion_tokens"], 256)
            self.assertNotIn("tools", body)
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"quotes": [{"evidence_id": chunk.key, "quote": "invented"}]}
            )}}]}

        models = FoundryModels(self.config, lambda: "fake", post_json=post)
        self.assertTrue(answer("What?", (chunk,), authorize=lambda: scope,
                               choose_quotes=models.choose_quotes).abstained)

    def test_rejects_other_hosts_and_header_injection(self):
        for endpoint in ("http://dev.openai.azure.com", "https://dev.openai.azure.com.other.test",
                         "https://dev.openai.azure.com/path"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                FoundryConfig(endpoint, "embed", "chat", 2)
        models = FoundryModels(self.config, lambda: "fake\r\nsecret",
                               post_json=lambda *args: self.fail("transport should not run"))
        with self.assertRaises(FoundryError):
            models.embed(["A"])
