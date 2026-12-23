import unittest

from foundry_rag.contracts import Chunk, Citation, Modality, SourceVersion
from foundry_rag.publication import PublicationError, PublicationNotVisible, publish


class MemoryIndex:
    def __init__(self):
        self.rows = {}
        self.fail_id = None
        self.calls = []

    def present_ids(self, key, version):
        return {
            k for k, row in self.rows.items()
            if row.chunk.citation.source.key == key and row.embedding_version == version
        }

    def upsert(self, rows):
        result = {}
        for row in rows:
            key = row.chunk.key
            self.calls.append(key)
            result[key] = key != self.fail_id
            if result[key]:
                self.rows[key] = row
        return result


class MemoryPublication:
    active = "v1"
    allowed = True

    def activate(self, source, expected_revision, expected_ids, embedding_version):
        if not self.allowed or self.active != expected_revision or not expected_ids:
            return False
        self.active = source.version
        return True


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.source = SourceVersion("tenant", "source", "v2", "acl", Modality.PDF)
        cite = Citation(self.source, page=1)
        self.chunks = [Chunk(cite, n, f"synthetic {n}", "ex1", "ch1") for n in range(3)]
        self.index = MemoryIndex()
        self.catalog = MemoryPublication()

    def run_publish(self, embed=lambda texts: [[0.1, 0.2] for _ in texts], **options):
        return publish(
            self.source, self.chunks, dimensions=2, embedding_version="fixture-v1",
            batch_size=2, embed=embed, index=self.index, publication=self.catalog,
            expected_revision="v1", **options,
        )

    def test_partial_upsert_keeps_old_pointer_then_replay_repairs(self):
        first, failed, last = [c.key for c in self.chunks]
        self.index.fail_id = failed
        with self.assertRaises(PublicationError):
            self.run_publish()
        self.assertEqual(self.catalog.active, "v1")
        self.assertEqual(set(self.index.rows), {first})
        self.index.fail_id = None
        self.assertEqual(self.run_publish(), {first, failed, last})
        self.assertEqual(self.catalog.active, "v2")
        self.assertEqual(self.index.calls.count(first), 1)

    def test_dimensions_and_revocation_fail_closed(self):
        with self.assertRaises(PublicationError):
            self.run_publish(lambda texts: [[0.1] for _ in texts])
        self.assertEqual(self.index.rows, {})
        self.catalog.allowed = False
        with self.assertRaises(PublicationError):
            self.run_publish()
        self.assertEqual(self.catalog.active, "v1")

    def test_acknowledged_write_can_lag_search_readback(self):
        present = self.index.present_ids
        lagged = set()

        def visibility(key, version):
            visible = present(key, version)
            if self.index.calls and not lagged:
                lagged.add(True)
                return set(list(sorted(visible))[:1])
            return visible

        self.index.present_ids = visibility
        with self.assertRaises(PublicationNotVisible):
            self.run_publish()
        self.assertEqual(self.catalog.active, "v1")
        self.assertEqual(len(self.index.rows), 3)
        self.assertEqual(len(self.index.calls), 3)

        def no_duplicate_embedding(_):
            self.fail("already verified chunks must not be re-embedded")

        self.assertEqual(self.run_publish(no_duplicate_embedding), {c.key for c in self.chunks})
        self.assertEqual(self.catalog.active, "v2")
        self.assertEqual(len(self.index.calls), 3)

    def test_unexpected_readback_id_is_terminal(self):
        present = self.index.present_ids

        def visibility(key, version):
            actual = present(key, version)
            return actual | {"unexpected"} if self.index.calls else actual

        self.index.present_ids = visibility
        with self.assertRaises(PublicationError) as caught:
            self.run_publish()
        self.assertNotIsInstance(caught.exception, PublicationNotVisible)
        self.assertEqual(self.catalog.active, "v1")

    def test_opt_in_delayed_visibility_repeats_only_verified_reads(self):
        present = self.index.present_ids
        sleeps = []
        embeddings = []
        reads = []
        def visibility(key, version):
            rows = present(key, version)
            reads.append(len(rows))
            return set() if self.index.calls and len(sleeps) < 2 else rows
        self.index.present_ids = visibility
        def embed(texts):
            embeddings.extend(texts)
            return [[0.1, 0.2] for _ in texts]
        self.assertEqual(self.run_publish(embed, visibility_delays=(1, 2, 4),
                                        visibility_wait=sleeps.append), {c.key for c in self.chunks})
        self.assertEqual(sleeps, [1, 2])
        self.assertEqual(len(reads), 4)
        self.assertEqual(self.index.calls, [c.key for c in self.chunks])
        self.assertEqual(embeddings, [c.text for c in self.chunks])
        self.assertEqual(self.catalog.active, "v2")

    def test_opt_in_visibility_exhaustion_never_promotes_or_rewrites(self):
        sleeps = []
        self.index.present_ids = lambda *_: set()
        with self.assertRaises(PublicationNotVisible):
            self.run_publish(visibility_delays=(1, 2, 4), visibility_wait=sleeps.append)
        self.assertEqual(sleeps, [1, 2, 4])
        self.assertEqual(self.index.calls, [c.key for c in self.chunks])
        self.assertEqual(self.catalog.active, "v1")

    def test_unexpected_row_after_lag_aborts_immediately(self):
        sleeps = []
        self.index.present_ids = lambda *_: {"unexpected"} if sleeps else set()
        with self.assertRaises(PublicationError) as error:
            self.run_publish(visibility_delays=(1, 2, 4), visibility_wait=sleeps.append)
        self.assertNotIsInstance(error.exception, PublicationNotVisible)
        self.assertEqual(sleeps, [1])
        self.assertEqual(self.index.calls, [c.key for c in self.chunks])
        self.assertEqual(self.catalog.active, "v1")

    def test_revoked_pointer_cannot_activate_after_visibility_catches_up(self):
        present = self.index.present_ids
        self.index.present_ids = lambda k,v: present(k,v) if not self.catalog.allowed else set()
        def revoked(_):
            self.catalog.allowed = False
        with self.assertRaisesRegex(PublicationError, "revoked"):
            self.run_publish(visibility_delays=(1,), visibility_wait=revoked)
        self.assertEqual(self.catalog.active, "v1")
        self.assertEqual(self.index.calls, [c.key for c in self.chunks])

    def test_invalid_poll_budget_rejected_before_writes(self):
        for delays in ([1], (0,), (31,), (1,1,1,1,1,1), (True,)):
            with self.assertRaisesRegex(ValueError, "bounded policy"):
                self.run_publish(visibility_delays=delays)
        self.assertEqual(self.index.calls, [])
