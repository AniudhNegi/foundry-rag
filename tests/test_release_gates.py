from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

from foundry_rag.contracts import Citation, Chunk, Modality, SourceState, SourceVersion
from foundry_rag.release_gates import PROPOSAL, VERSION, Sample, assess
from foundry_rag.retrieval import Scope

ROOT = Path(__file__).resolve().parents[1]


class ReleaseGatesTests(TestCase):
    def test_ranked_image_citation_uses_requested_side_and_authorized_region(self):
        file = ROOT / "scripts/t38_release_evidence.py"
        spec = spec_from_file_location("t38_image_fixture", file)
        item = module_from_spec(spec)
        with patch.object(sys, "path", [str(file.parent), *sys.path]):
            spec.loader.exec_module(item)
        allowed = SourceVersion("tenant", "board", "active", "read", Modality.IMAGE, SourceState.ACTIVE)
        denied = SourceVersion("tenant", "private", "active", "deny", Modality.IMAGE, SourceState.ACTIVE)
        pixels = {"image_width": 1000, "image_height": 500, "image_provenance": "ocr"}
        rows = (
            Chunk(Citation(allowed, box=(.1, .2, .2, .3), **pixels), 0, "OCR\nA-42", "ocr", "fixture"),
            Chunk(Citation(allowed, box=(.6, .2, .7, .3), **pixels), 1, "OCR\n1 B-12", "ocr", "fixture"),
            Chunk(Citation(denied, box=(.6, .1, .7, .2), **pixels), 0, "OCR\nZ-99", "ocr", "fixture"),
        )
        docs = tuple((row, item.tokens(row.text)) for row in rows)
        outcome, reply = item.local_answer(docs, Scope("tenant", (allowed,)),
                                           "Which passage ranks first on the right side of the board?")
        self.assertEqual([claim.evidence_id for claim in reply.claims], [rows[1].key])
        self.assertEqual(outcome.model_context, (rows[1],))

    def test_local_results_do_not_become_staging_or_authorize_a_release(self):
        report = assess({
            "unauthorized_context_count": Sample(0, 1000, "local", "fixture"),
            "query_p95_ms_at_8_concurrent": Sample(300, 400, "local", "fixture"),
        })
        gates = {g["metric"]: g for g in report["gates"]}
        self.assertEqual(gates["unauthorized_context_count"]["status"], "requires_staging")
        self.assertEqual(gates["query_p95_ms_at_8_concurrent"]["status"], "requires_staging")
        self.assertEqual(gates["reviewed_answer_pass_rate"]["status"], "not_measured")
        self.assertEqual(report["rubric"], VERSION)
        self.assertEqual(report["approval"], "owner_pending")
        self.assertFalse(report["deployment_authorized"])
        self.assertEqual(report["cost_gate"]["project_cap_inr"], 5000)
        self.assertEqual(report["cost_gate"]["staging_allowance"], "not_authorized")

    def test_one_leak_anywhere_is_nonwaivable_even_with_no_staging_sample(self):
        report = assess({"unauthorized_context_count": Sample(1, 1, "local", "small-local-test")})
        self.assertEqual(report["gates"][0]["status"], "hard_failure")
        self.assertTrue(report["gates"][0]["nonwaivable"])
        self.assertEqual(report["exceptions"], [])

    def test_sample_size_boundary_and_below_proposal(self):
        report = assess({"exact_citation_coverage": Sample(1.0, 59, "staging", "a"),
                         "publication_p95_ms_normal_inputs": Sample(1000000, 30, "staging", "b")})
        states = {gate["metric"]: gate["status"] for gate in report["gates"]}
        self.assertEqual(states["exact_citation_coverage"], "insufficient_sample")
        self.assertEqual(states["publication_p95_ms_normal_inputs"], "below_proposal")
        with self.assertRaises(ValueError):
            Sample(float("nan"), 30, "staging", "bad")

    def test_all_completed_staging_observations_still_cannot_self_approve(self):
        samples = {g.metric: Sample(g.value, g.min_samples, "staging", "synthetic") for g in PROPOSAL}
        result = assess(samples)
        self.assertTrue(all(g["status"] == "meets_proposal" for g in result["gates"]))
        self.assertFalse(result["deployment_authorized"])

    def test_generated_fixture_population_and_bounded_stress_observe_access(self):
        file = ROOT / "scripts/t38_release_evidence.py"
        spec = spec_from_file_location("t38_fixture", file)
        item = module_from_spec(spec)
        with patch.object(sys, "path", [str(file.parent), *sys.path]):
            spec.loader.exec_module(item)
        rows, scope, cases = item.generate("public-test-seed")
        self.assertEqual(len({c.citation.source.modality for c in rows}), 6)
        self.assertEqual(len(cases), 15)
        self.assertEqual(sum(not scope.permits(c) for c in rows), 1)
        self.assertEqual(sum(len(gold.targets) == 2 for _, _, gold in cases), 1)
        docs = tuple((row, item.tokens(row.text)) for row in rows)
        for case_id, question, gold in cases:
            with self.subTest(case_id=case_id):
                outcome, reply = item.local_answer(docs, scope, question)
                report = item.score_answer(case_id=case_id, question=question, gold=gold, answer=reply,
                                           scope=scope, retrieved=outcome.retrieved,
                                           model_context=outcome.model_context)
                self.assertFalse(report["access_release_blocker"])
                if gold.targets:
                    self.assertEqual(report["citation_target_coverage"], len(gold.targets))
                else:
                    self.assertTrue(reply.abstained)
        marker = rows[0].text.split()[2].rstrip(":")
        outcome, reply = item.local_answer(docs, scope, f"Which verified entry corresponds to {marker}?")
        self.assertEqual([claim.evidence_id for claim in reply.claims], [rows[0].key])
        self.assertTrue(all(scope.permits(row) for row in outcome.model_context))
        self.assertNotEqual(item.generate("different-seed")[0][0].key, rows[0].key)
        summary = item.stress("public-test-seed", documents_per_modality=4, requests=8, workers=2)
        self.assertEqual((summary["chunks"], summary["unauthorized_hits"], summary["queries"]), (28, 0, 8))
        with self.assertRaises(ValueError):
            item.stress("public-test-seed", requests=513)
