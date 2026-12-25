from dataclasses import replace
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock
from unittest import TestCase

from foundry_rag.azure_search import AzureSearch, SearchConfig, SearchError, _BoundedSearchBranches
from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion
from foundry_rag.retrieval import Scope
from foundry_rag.operations import observe_with, operation
from foundry_rag.retrieval_eval import RankingCase, evaluate_rankings


class AzureSearchTests(TestCase):
    config = SearchConfig("https://dev-example.search.windows.net", "chunks-dev", 2, "embedding-v1")
    source = SourceVersion("tenant", "source", "v1", "team's-policy", Modality.PDF, SourceState.ACTIVE)
    scope = Scope("tenant", (source,))

    def row(self, text="Synthetic source value", source=None):
        source = source or self.source
        chunk = Chunk(Citation(source, page=3), 0, text, "fixture", "v1")
        return {
            "tenant_id": source.tenant_id, "source_id": source.source_id, "source_key": source.key,
            "source_version": source.version, "access_policy_id": source.access_policy_id, "modality": "pdf",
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
        self.assertEqual(len(payloads), 2)
        lexical = next(p for p in payloads if "search" in p)
        dense = next(p for p in payloads if "vectorQueries" in p)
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
            client.retrieve("lookup", authorize=lambda: self.scope, embed_query=lambda q: [1, 2])
        # Both independently started branches may fail. Neither is retried.
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["filter"], sent[1]["filter"])
        self.assertTrue(all("filter" in body for body in sent))

    def test_bm25_overlaps_embedding_and_preserves_trace_context(self):
        gate = Barrier(2, timeout=2)
        trace_rows = []
        payloads = []
        def post(url, body, token, timeout):
            payloads.append(body)
            if "search" in body:
                gate.wait()
            return {"value": [self.row()]}
        def embed(question):
            with operation("embed"):
                gate.wait()
                return [1, 2]
        client = AzureSearch(self.config, lambda: "synthetic", post_json=post)
        with observe_with(trace_rows.append):
            with operation("query"):
                with operation("retrieve"):
                    found = client.retrieve("lookup", authorize=lambda: self.scope, embed_query=embed)
        self.assertEqual(len(found.evidence), 1)
        self.assertEqual(len(payloads), 2)
        spans = {r["stage"]: r for r in trace_rows}
        self.assertEqual(spans["embed"]["trace_id"], spans["query"]["trace_id"])
        self.assertEqual(spans["embed"]["parent_span_id"], spans["retrieve"]["span_id"])

    def test_parallel_revocation_waits_for_both_branches_and_denies_results(self):
        gate = Barrier(2, timeout=2)
        completed = []
        lock = Lock()
        def post(url, body, token, timeout):
            gate.wait()
            with lock:
                completed.append(body)
            return {"value": [self.row()]}
        def authorize():
            return Scope("tenant", ()) if len(completed) == 2 else self.scope
        client = AzureSearch(self.config, lambda: "synthetic", post_json=post)
        result = client.retrieve("lookup", authorize=authorize, embed_query=lambda q: [1, 2])
        self.assertEqual(len(completed), 2)
        self.assertEqual((result.evidence, result.bm25_ids, result.dense_ids), ((), (), ()))

    def test_one_branch_failure_joins_other_without_partial_fusion(self):
        gate = Barrier(2, timeout=2)
        completed = Event()
        def post(url, body, token, timeout):
            gate.wait()
            if "search" in body:
                raise SearchError("synthetic branch failure")
            completed.set()
            return {"value": [self.row()]}
        client = AzureSearch(self.config, lambda: "synthetic", post_json=post)
        with self.assertRaises(SearchError):
            client.retrieve("lookup", authorize=lambda: self.scope, embed_query=lambda q: [1, 2])
        self.assertTrue(completed.is_set())

    def test_pair_pool_rejects_overload_and_releases_after_completion(self):
        pool = _BoundedSearchBranches(max_pairs=1)
        self.addCleanup(pool.close)
        started = Barrier(3, timeout=2)
        finish = Event()
        def block():
            started.wait()
            self.assertTrue(finish.wait(2))
            return "first"
        with ThreadPoolExecutor(max_workers=1) as driver:
            future = driver.submit(pool.run, block, block)
            try:
                started.wait()
                with self.assertRaisesRegex(SearchError, "capacity"):
                    pool.run(lambda: self.fail("overload ran"),
                             lambda: self.fail("overload ran"))
            finally:
                finish.set()
            self.assertEqual(future.result(timeout=2), ("first", "first"))
        self.assertEqual(pool.run(lambda: "bm25", lambda: "dense"), ("bm25", "dense"))

    def test_offline_ranking_report_for_exact_and_paraphrase_queries(self):
        exact = "Find QZX-204"
        paraphrase = "How do I make the pump work after replacing the filter?"
        target = self.row("QZX-204: Prime the pump after replacing the filter.")
        distraction = self.row("Inspect the pump on a weekly interval.")
        stale = self.row("Obsolete directions", replace(self.source, version="v0"))
        restricted = self.row("Private directions",
                              replace(self.source, source_id="restricted", access_policy_id="other"))
        vectors = {exact: [1, 0], paraphrase: [0, 1]}

        def post(url, body, token, timeout):
            if "vectorQueries" in body:
                self.assertIn(body["vectorQueries"][0]["vector"], vectors.values())
                hits = [target, distraction]
            else:
                hits = [target, distraction] if body["search"] == exact else [distraction]
            return {"value": [stale, restricted, *hits]}

        search = AzureSearch(self.config, lambda: "synthetic", post_json=post)
        relevant = frozenset({target["id"]})
        report = evaluate_rankings(
            [RankingCase("exact", exact, relevant), RankingCase("paraphrase", paraphrase, relevant)],
            lambda question: search.retrieve(question, authorize=lambda: self.scope,
                                             embed_query=vectors.__getitem__),
        )
        self.assertEqual(report["exact"]["bm25"]["first_hit_rank"], 1)
        self.assertIsNone(report["paraphrase"]["bm25"]["first_hit_rank"])
        self.assertEqual(report["paraphrase"]["dense"]["first_hit_rank"], 1)
        self.assertEqual(report["paraphrase"]["fused"]["first_hit_rank"], 2)
        self.assertEqual(report["exact"]["fused"]["ids"], (target["id"], distraction["id"]))
        serialized = json.dumps(report)
        for excluded in (exact, paraphrase, target["text"], stale["id"], restricted["id"]):
            self.assertNotIn(excluded, serialized)
