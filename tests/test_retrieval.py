import unittest

from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion
from foundry_rag.retrieval import Scope, hybrid_retrieve


def make_chunk(name, *, state=SourceState.ACTIVE, tenant="team", version="v2", policy="group"):
    source = SourceVersion(tenant, name, version, policy, Modality.PDF, state)
    return Chunk(Citation(source, page=1), 0, name, "fixture", "v1")


class RetrievalTests(unittest.TestCase):
    def test_shared_filter_and_permissions_before_fusion(self):
        a, b, c = [make_chunk(name) for name in ("first", "both", "last")]
        stale = make_chunk("first", version="v1")
        cross_tenant = make_chunk("private", tenant="other")
        forged_policy = make_chunk("both", policy="denied")
        scope = Scope("team", tuple(ch.citation.source for ch in (a, b, c)))
        calls = []

        def branch(items):
            def lookup(query, where, limit):
                calls.append((query, where, limit))
                return items
            return lookup

        found = hybrid_retrieve(
            "failure retry", authorize=lambda: scope,
            bm25=branch([stale, a, b, b]), dense=branch([cross_tenant, forged_policy, c, b]),
        )
        self.assertEqual(calls[0], calls[1])
        self.assertIn("tenant_id eq 'team'", calls[0][1])
        self.assertEqual(found.evidence[0], b)
        self.assertEqual(found.bm25_ids, (a.key, b.key))
        self.assertEqual(found.dense_ids, (c.key, b.key))

    def test_revocation_during_branch_calls(self):
        doc = make_chunk("revoked")
        snapshots = iter([Scope("team", (doc.citation.source,)), Scope("team", ())])
        found = hybrid_retrieve(
            "explain", authorize=lambda: next(snapshots),
            bm25=lambda *args: [doc], dense=lambda *args: [doc],
        )
        self.assertEqual(found.evidence, ())
        self.assertEqual(found.bm25_ids, ())

    def test_no_scope_never_calls_the_index(self):
        def forbidden(*args):
            self.fail("search must not be called with no authorized sources")

        result = hybrid_retrieve(
            "anything", authorize=lambda: Scope("team", ()), bm25=forbidden, dense=forbidden,
        )
        self.assertEqual(result.evidence, ())
