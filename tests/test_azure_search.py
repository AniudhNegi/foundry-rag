from dataclasses import replace
import json
from unittest import TestCase

from foundry_rag.azure_search import AzureSearch, SearchConfig, SearchError
from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion
from foundry_rag.retrieval import Scope


class AzureSearchTests(TestCase):
    config = SearchConfig("https://dev-example.search.windows.net", "chunks-dev", 2, "embedding-v1")
    source = SourceVersion("tenant", "source", "v1", "team's-policy", Modality.PDF, SourceState.ACTIVE)
    scope = Scope("tenant", (source,))

    def row(self):
        chunk = Chunk(Citation(self.source, page=3), 0, "Synthetic source value",
                      "fixture", "v1")
        return {
            "tenant_id": "tenant", "source_id": "source", "source_key": self.source.key,
            "source_version": "v1", "access_policy_id": "team's-policy", "modality": "pdf",
            "id": chunk.key, "text": chunk.text, "content_hash": chunk.content_hash,
            "extractor_version": "fixture", "chunker_version": "v1", "ordinal": 0,
            "embedding_version": "embedding-v1", "locator_json": json.dumps({"page": 3}),
        }

    def test_same_scope_on_both_branches_and_vector_prefilter(self):
        payloads = []

        def post(url, body, token, timeout):
            self.assertIn("/indexes('chunks-dev')/docs/search.post.search?api-version=", url)
            self.assertEqual(token, "synthetic-token")
            payloads.append(body)
            return {"value": [self.row()]}

        client = AzureSearch(self.config, lambda: "synthetic-token", post_json=post)
        result = client.retrieve("lookup", authorize=lambda: self.scope, embed_query=lambda q: [1, 2])
        self.assertEqual(len(result.evidence), 1)
        self.assertEqual(result.evidence[0].citation.page, 3)
        lexical, dense = payloads
        self.assertEqual(lexical["search"], "lookup")
        self.assertEqual(lexical["filter"], dense["filter"])
        self.assertIn("team''s-policy", dense["filter"])
        self.assertIn("embedding_version eq 'embedding-v1'", dense["filter"])
        self.assertEqual(dense["vectorFilterMode"], "preFilter")
        self.assertNotIn("search", dense)
        self.assertNotIn("vector", dense["select"].split(","))

    def test_rejects_tampered_stale_or_cross_tenant_rows(self):
        rows = [dict(self.row(), **invalid) for invalid in (
            {"locator_json": '{"page":9}'}, {"source_version": "old"}, {"tenant_id": "other"},
            {"text": "altered"}, {"embedding_version": "obsolete"}, {"locator_json": '{"weird":3}'},
        )]
        client = AzureSearch(self.config, lambda: "synthetic",
                             post_json=lambda *args: {"value": rows})
        result = client.retrieve("lookup", authorize=lambda: self.scope, embed_query=lambda q: [1, 2])
        self.assertEqual(result.evidence, ())

    def test_revocation_and_empty_scope_fail_closed(self):
        client = AzureSearch(self.config, lambda: "synthetic", post_json=lambda *a: {"value": [self.row()]})
        next_version = replace(self.source, version="v2")
        snapshots = iter((self.scope, Scope("tenant", (next_version,))))
        result = client.retrieve("lookup", authorize=lambda: next(snapshots), embed_query=lambda q: [1, 2])
        self.assertEqual((result.evidence, result.bm25_ids, result.dense_ids), ((), (), ()))
        none = AzureSearch(self.config, lambda: self.fail("unexpected token request"))
        self.assertFalse(none.retrieve("lookup", authorize=lambda: Scope("tenant", ()),
                                       embed_query=lambda q: self.fail("unexpected embed")).evidence)

    def test_provider_error_does_not_retry_without_access_filter(self):
        sent = []

        def post(url, body, token, timeout):
            sent.append(body)
            raise SearchError("Search returned HTTP 403", status=403)

        client = AzureSearch(self.config, lambda: "synthetic", post_json=post)
        with self.assertRaises(SearchError):
            client.retrieve("lookup", authorize=lambda: self.scope,
                            embed_query=lambda q: self.fail("unexpected embed"))
        self.assertEqual(len(sent), 1)
        self.assertIn("filter", sent[0])
