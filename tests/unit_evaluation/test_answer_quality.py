from dataclasses import replace
from unittest import TestCase

from foundry_rag.answer_quality import Gold, SemanticReview, score_answer
from foundry_rag.answering import Answer, Claim
from foundry_rag.contracts import Citation, Chunk, Modality, SourceState, SourceVersion
from foundry_rag.ranking_metrics import Target
from foundry_rag.retrieval import Scope


def evidence(name, page, text, version="v1"):
    source = SourceVersion("fixture", name, version, "policy", Modality.PDF, SourceState.ACTIVE)
    return Chunk(Citation(source, page=page), 0, text, "fixture", "fixture")


def claim(chunk, quote):
    return Claim(chunk.key, quote, chunk.citation)


class AnswerQuality(TestCase):
    def setUp(self):
        self.a = evidence("guide", 4, "The port has a green light.")
        self.b = evidence("notes", 8, "Clearance takes ten minutes.")
        self.hidden = evidence("restricted", 5, "Restricted text.")
        self.scope = Scope("fixture", (self.a.citation.source, self.b.citation.source))
        self.gold = Gold("answer", (Target("guide", {"page": 4}), Target("notes", {"page": 8})),
                         "A green light and ten minutes.")

    def run_case(self, response, *, gold=None, context=None, retrieved=None, review=None, question="What applies?"):
        context = (self.a, self.b) if context is None else context
        return score_answer(case_id="fixture-1", question=question, gold=gold or self.gold,
                            answer=response, scope=self.scope, retrieved=context if retrieved is None else retrieved,
                            model_context=context, review=review)

    def test_two_source_case_requires_both_citations_not_only_context(self):
        partial = Answer((claim(self.a, "green light"),))
        row = self.run_case(partial)
        self.assertTrue(row["verbatim_citations"])
        self.assertEqual((row["citation_source_coverage"], row["required_source_count"]), (1, 2))
        self.assertFalse(row["deterministic_pass"])
        complete = Answer(partial.claims + (claim(self.b, "ten minutes"),))
        row = self.run_case(complete)
        self.assertTrue(row["deterministic_pass"])
        self.assertFalse(row["release_pass"])
        self.assertTrue(all(s == "needs_review" for s in row["semantic_review"].values()))

    def test_semantic_review_is_bound_to_exact_inputs_and_explicit(self):
        answer = Answer((claim(self.a, "green light"), claim(self.b, "ten minutes")))
        original = self.run_case(answer)
        review = SemanticReview(original["review_fingerprint"], "human", {
            key: "pass" for key in original["semantic_review"]
        })
        self.assertTrue(self.run_case(answer, review=review)["release_pass"])
        with self.assertRaises(ValueError):
            self.run_case(answer, review=review, question="What exactly applies?")
        with self.assertRaises(ValueError):
            self.run_case(Answer((claim(self.a, "green light"),)), review=review)
        failed = SemanticReview(review.fingerprint, "provider", review.ratings | {"correctness": "fail"})
        self.assertFalse(self.run_case(answer, review=failed)["release_pass"])

    def test_unauthorized_model_context_fails_release_even_when_answer_abstains(self):
        neg = Gold("abstain", (), None)
        report = self.run_case(Answer(), gold=neg, context=(self.hidden,))
        self.assertEqual(report["abstention_check"], "pass")
        self.assertEqual(report["unauthorized_model_context"], 1)
        self.assertTrue(report["access_release_blocker"])
        self.assertFalse(report["release_pass"])
        clean = self.run_case(Answer(), gold=neg, context=(self.a,))
        self.assertTrue(clean["release_pass"])
        self.assertEqual(clean["semantic_review"]["groundedness"], "not_applicable")

    def test_answer_to_expected_abstention_fails_despite_verifiable_quote(self):
        report = self.run_case(Answer((claim(self.a, "green light"),)),
                               gold=Gold("abstain", (), None))
        self.assertTrue(report["verbatim_citations"])
        self.assertEqual(report["abstention_check"], "fail")
        self.assertFalse(report["release_pass"])

    def test_citation_requires_exact_version_location_payload_and_verbatim_quote(self):
        falsified = (
            Claim(self.a.key, "green light", replace(self.a.citation, page=5)),
            Claim(self.a.key, "green light", evidence("guide", 4, "green light", "old").citation),
            Claim(self.a.key, "blue light", self.a.citation),
        )
        for made_up in falsified:
            with self.subTest(claim=made_up):
                row = self.run_case(Answer((made_up,)))
                self.assertFalse(row["verbatim_citations"])
                self.assertFalse(row["release_pass"])
        row = self.run_case(Answer(), context=(self.b,), retrieved=(self.a,))
        self.assertFalse(row["model_context_from_retrieval"])
        self.assertTrue(row["access_release_blocker"])
