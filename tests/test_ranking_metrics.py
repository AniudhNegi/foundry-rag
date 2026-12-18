from math import log2
from unittest import TestCase

from foundry_rag.contracts import Chunk, Citation, Modality, SourceVersion
from foundry_rag.ranking_metrics import Target, aggregate, score


def pdf(source, page, ordinal=0):
    version = SourceVersion("tenant", source, "v1", "scope", Modality.PDF)
    return Chunk(Citation(version, page=page), ordinal, "local fixture", "test", "test")


class RankingMetrics(TestCase):
    def test_same_target_deduplication_and_abstention_denominator(self):
        one = Target("one", {"page": 3})
        two = Target("two", {"page": 9})
        a, duplicate, b = pdf("one", 3), pdf("one", 3, 1), pdf("two", 9)
        miss = pdf("one", 4)
        before = (miss, a, duplicate, b)
        after = (b, a, duplicate, miss)
        result = aggregate([("case", (one, two), {"fused": before, "reranked": after}),
                            ("negative", (), {"fused": after, "reranked": before})],
                           variants=("fused", "reranked"), cutoff=3)
        self.assertEqual((result["denominator"], result["excluded_abstentions"], result["k"]), (1, 1, 3))
        self.assertEqual(result["cases"][0]["scores"]["fused"]["gains_at"], [2])
        self.assertEqual(result["cases"][0]["scores"]["reranked"]["gains_at"], [1, 2])
        self.assertEqual(result["averages"]["fused"]["mrr"], 0.5)
        self.assertAlmostEqual(result["averages"]["fused"]["ndcg"], 1 / log2(3) / (1 + 1 / log2(3)))
        self.assertEqual(result["reranked_minus_fused"]["recall"], 0.5)
        self.assertIsNone(result["cases"][1]["scores"]["fused"])

    def test_coordinate_rules_for_code_image_and_media(self):
        old, new = "a" * 40, "b" * 40
        code = SourceVersion("tenant", "code", new, "scope", Modality.CODE)
        cite = Citation(code, path="src.py", commit=new, line_start=4, line_end=6)
        self.assertFalse(Target("code", {"path": "src.py", "commit": old, "lines": [2, 4]}).matches(cite))
        self.assertTrue(Target("code", {"path": "src.py", "commit": new, "lines": [2, 4]}).matches(cite))

        image = SourceVersion("tenant", "image", "v1", "scope", Modality.IMAGE)
        cite = Citation(image, box=(.1, .2, .3, .4), image_width=100, image_height=100, image_provenance="ocr")
        self.assertTrue(Target("image", {"bbox_xyxy": [15, 20, 25, 40]}).matches(cite))
        self.assertFalse(Target("image", {"bbox_xyxy": [25, 20, 45, 40]}).matches(cite))

        film = SourceVersion("tenant", "film", "v1", "scope", Modality.VIDEO)
        visual = Citation(film, start_ms=1100, end_ms=1400, frame_ms=1220, video_track="ocr")
        words = Citation(film, start_ms=1100, end_ms=1400, video_track="narration")
        self.assertTrue(Target("film", {"seconds": [1.2, 1.3]}, "visual").matches(visual))
        self.assertFalse(Target("film", {"seconds": [1.2, 1.3]}, "visual").matches(words))
        self.assertFalse(Target("film", {"seconds": [1.15, 1.22]}, "visual").matches(visual))
        self.assertTrue(Target("film", {"seconds": [1.2, 1.3]}, "narration").matches(words))
        self.assertFalse(Target("film", {"seconds": [.5, 1.1]}, "narration").matches(words))

    def test_one_chunk_cannot_fill_two_targets_and_ambiguous_match_is_reassigned(self):
        version = SourceVersion("tenant", "code", "a" * 40, "scope", Modality.CODE)
        targets = tuple(Target("code", {"path": "file.py", "commit": version.version, "lines": [n, n]})
                        for n in (2, 4))
        def hit(start, end, i):
            return Chunk(Citation(version, path="file.py", commit=version.version, line_start=start,
                                  line_end=end), i, "words", "fixture", "fixture")
        both, first = hit(2, 4, 0), hit(2, 2, 1)
        self.assertEqual(score(targets, (both,), k=2)["recall"], .5)
        self.assertEqual(score(targets, (both, first), k=2)["recall"], 1.0)
        self.assertEqual(score(targets, (both, both), k=2)["recall"], .5)

    def test_all_abstentions_are_not_a_zero_quality_score(self):
        report = aggregate([("negative", (), {"bm25": ()})], variants=("bm25",), cutoff=4)
        self.assertIsNone(report["averages"]["bm25"]["recall"])
        with self.assertRaises(ValueError):
            aggregate([("missing-variant", (), {})], variants=("bm25",), cutoff=4)
