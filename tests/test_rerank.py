import unittest

from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion
from foundry_rag.rerank import RerankConfig, RerankUnavailable, rerank
from foundry_rag.retrieval import Scope


class RerankTests(unittest.TestCase):
    def chunk(self, name):
        src = SourceVersion("tenant", name, "v1", "acl", Modality.PDF, SourceState.ACTIVE)
        return Chunk(Citation(src, page=1), 0, name, "fixture", "v1")

    def test_scores_only_authorized_pairs_and_orders_results(self):
        a, b, restricted = [self.chunk(name) for name in ("first", "second", "restricted")]
        scope = Scope("tenant", (a.citation.source, b.citation.source))
        outcomes = []

        def scorer(pairs, **config):
            self.assertEqual(pairs, (("query", "first"), ("query", "second")))
            self.assertEqual(config["model_version"], "fixture")
            return [0.2, 0.7]

        found = rerank(
            "query", [a, restricted, b], config=RerankConfig("fixture"), authorize=lambda: scope,
            score_pairs=scorer, report=lambda *args: outcomes.append(args),
        )
        self.assertEqual([(r.chunk.key, r.score) for r in found], [(b.key, 0.7), (a.key, 0.2)])
        self.assertEqual(outcomes, [("rerank", "ok")])

    def test_timeout_is_explicit_and_redacted(self):
        doc = self.chunk("secret")
        scope = Scope("tenant", (doc.citation.source,))
        outcomes = []

        def scorer(*args, **kwargs):
            raise TimeoutError("private payload must not escape")

        with self.assertRaisesRegex(RerankUnavailable, "^cross-encoder timed out$"):
            rerank(
                "query", [doc], config=RerankConfig("fixture"), authorize=lambda: scope,
                score_pairs=scorer, report=lambda *args: outcomes.append(args),
            )
        self.assertEqual(outcomes, [("rerank", "failed")])
