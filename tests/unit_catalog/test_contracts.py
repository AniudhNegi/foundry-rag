"""Synthetic contract checks with no fixture corpus or cloud services."""

from dataclasses import replace
import unittest

from foundry_rag.contracts import (
    Chunk, Citation, IngestionJob, JobState, Modality, SourceState, SourceVersion,
)


class ContractTests(unittest.TestCase):
    def source(self, modality=Modality.PDF):
        return SourceVersion("tenant-a", "source-a", "v1", "acl-a", modality)

    def test_six_modality_locators(self):
        examples = {
            Modality.PDF: {"page": 63},
            Modality.TEXT: {"line_start": 4, "line_end": 8},
            Modality.CODE: {
                "path": "src/retry.py", "commit": "a" * 40,
                "line_start": 1, "line_end": 2,
            },
            Modality.IMAGE: {"box": (0, 0.1, 1, 0.9)},
            Modality.AUDIO: {"start_ms": 0, "end_ms": 250},
            Modality.VIDEO: {"start_ms": 100, "end_ms": 300},
        }
        for modality, coords in examples.items():
            with self.subTest(modality=modality):
                cite = Citation(self.source(modality), **coords)
                self.assertEqual(cite.key, Citation(self.source(modality), **coords).key)
                self.assertEqual(len(Chunk(cite, 0, "Synthetic", "ex1", "ch1").key), 64)

    def test_rejects_invalid_or_cross_modality_coordinates(self):
        invalid = (
            (Modality.PDF, {"page": 0}),
            (Modality.PDF, {"page": True}),
            (Modality.TEXT, {"line_start": 3, "line_end": 2}),
            (Modality.CODE, {
                "path": "../file.py", "commit": "a" * 40, "line_start": 1, "line_end": 2,
            }),
            (Modality.CODE, {
                "path": "file.py", "commit": "main", "line_start": 1, "line_end": 2,
            }),
            (Modality.IMAGE, {"box": (0, 0, float("nan"), 1)}),
            (Modality.AUDIO, {"start_ms": 5, "end_ms": 5}),
            (Modality.VIDEO, {"page": 1}),
        )
        for modality, coords in invalid:
            with self.subTest(modality=modality, coords=coords), self.assertRaises(ValueError):
                Citation(self.source(modality), **coords)

    def test_replay_ids_and_source_isolation(self):
        source = self.source()
        job = IngestionJob(source, "pipeline1")
        self.assertEqual(job.key, replace(job, attempt=2, state=JobState.EMBEDDING).key)
        chunk = Chunk(Citation(source, page=1), 0, "Synthetic", "ex1", "ch1")
        self.assertEqual(chunk.key, replace(chunk, embedding_deployment="new").key)
        for alternate in (replace(source, version="v2"), replace(source, tenant_id="tenant-b")):
            self.assertNotEqual(chunk.key, replace(chunk, citation=Citation(alternate, page=1)).key)
        self.assertNotEqual(chunk.key, replace(chunk, text="Changed").key)

    def test_required_policy_and_terminal_revocation(self):
        source = self.source()
        with self.assertRaises(ValueError):
            replace(source, access_policy_id="")
        self.assertTrue(source.can_transition_to(SourceState.ACTIVE))
        revoked = replace(source, state=SourceState.REVOKED)
        self.assertFalse(revoked.can_transition_to(SourceState.ACTIVE))
        self.assertTrue(revoked.can_transition_to(SourceState.DELETED))
        self.assertFalse(replace(source, state=SourceState.DELETED).can_transition_to(
            SourceState.ACTIVE
        ))
