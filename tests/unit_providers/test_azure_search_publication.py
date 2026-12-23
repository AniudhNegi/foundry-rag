"""Replay and fail-closed tests for the worker-side Azure Search protocol."""

import unittest
from unittest.mock import Mock, patch

from foundry_rag.azure_search import SearchConfig, SearchError
from foundry_rag.azure_search_publication import AzureSearchPublisher
from foundry_rag.contracts import Chunk, Citation, Modality, SourceVersion
from foundry_rag.publication import PublicationError


class AzureSearchPublicationTests(unittest.TestCase):
    def setUp(self):
        self.source = SourceVersion("tenant", "source", "v2", "acl", Modality.PDF)
        self.chunks = [Chunk(Citation(self.source, page=i), i, f"fixture {i}", "ex", "ch")
                       for i in range(1, 4)]
        self.rows = {}
        self.active = "v1"
        self.failure = None
        self.write_ids = []
        self.read_skips = []
        self.search = AzureSearchPublisher(
            SearchConfig("https://fixture.search.windows.net", "chunks-v1", 2, "emb-v1"),
            lambda: "worker-token", post_json=self.post,
        )

    def post(self, url, body, token, timeout):
        self.assertEqual(token, "worker-token")
        self.assertEqual(timeout, 20)
        self.assertTrue(url.startswith("https://fixture.search.windows.net/indexes('chunks-v1')/docs/"))
        self.assertTrue(url.endswith("?api-version=2025-09-01"))
        if "/search.index?" in url:
            statuses = []
            for row in body["value"]:
                key = row["id"]
                self.write_ids.append(key)
                valid = key != self.failure
                if valid:
                    self.assertEqual(row["@search.action"], "upload")
                    self.assertEqual(row["vector"], [0.1, 0.2])
                    self.rows[key] = row.copy()
                statuses.append({"key": key, "status": valid, "statusCode": 201 if valid else 503})
            return {"value": list(reversed(statuses))}
        self.assertIn("/search.post.search?", url)
        self.assertEqual(body["filter"], f"source_key eq '{self.source.key}'")
        self.assertEqual(body["orderby"], "id asc")
        self.assertEqual(body["minimumCoverage"], 100)
        skip = body["skip"]
        self.read_skips.append(skip)
        fields = body["select"].split(",")
        ids = sorted(self.rows)[skip:skip + body["top"]]
        return {"value": [{field: self.rows[key].get(field) for field in fields} for key in ids]}

    def activate(self, source, expected_revision, expected_ids, embedding_version):
        self.assertEqual(source, self.source)
        self.assertEqual(expected_ids, set(self.rows))
        self.assertEqual(embedding_version, "emb-v1")
        if self.active != expected_revision:
            return False
        self.active = source.version
        return True

    def run_publish(self):
        return self.search.publish(
            self.source, self.chunks, batch_size=2,
            embed=lambda texts: [[0.1, 0.2] for _ in texts],
            publication=self, expected_revision="v1",
        )

    def test_partial_write_keeps_old_version_and_replay_repairs_only_missing(self):
        first, second, third = (chunk.key for chunk in self.chunks)
        self.failure = second
        with self.assertRaises(PublicationError):
            self.run_publish()
        self.assertEqual(self.active, "v1")
        self.assertEqual(set(self.rows), {first})
        self.failure = None
        with patch("foundry_rag.azure_search_publication._PAGE", 2):
            self.assertEqual(self.run_publish(), {first, second, third})
        self.assertIn(2, self.read_skips)
        self.assertEqual(self.write_ids, [first, second, second, third])
        self.assertEqual(self.active, "v2")

    def test_existing_wrong_acl_hash_or_text_never_activates(self):
        self.failure = self.chunks[1].key
        with self.assertRaises(PublicationError):
            self.run_publish()
        key = self.chunks[0].key
        original = self.rows[key].copy()
        for field in ("access_policy_id", "source_version", "embedding_version", "content_hash", "text"):
            with self.subTest(field=field):
                self.rows[key] = {**original, field: "wrong"}
                with self.assertRaisesRegex(SearchError, "staged manifest"):
                    self.run_publish()
                self.assertEqual(self.active, "v1")
        self.assertEqual(len(self.write_ids), 2)

    def test_bad_acknowledgment_cannot_activate(self):
        post = self.post

        def duplicate(url, body, token, timeout):
            response = post(url, body, token, timeout)
            if "/search.index?" in url:
                response["value"][0] = response["value"][1]
            return response

        self.search.post_json = duplicate
        with self.assertRaisesRegex(SearchError, "invalid document results"):
            self.run_publish()
        self.assertEqual(self.active, "v1")

    def test_unexpected_id_or_incomplete_page_blocks_publication(self):
        self.rows["unexpected"] = {}
        with self.assertRaisesRegex(SearchError, "unexpected or duplicate row"):
            self.run_publish()
        self.search.post_json = lambda *args: {"value": [], "@odata.nextLink": "https://untrusted.test"}
        with self.assertRaisesRegex(SearchError, "complete verification page"):
            self.run_publish()
        self.assertEqual(self.active, "v1")
        self.assertFalse(self.write_ids)

    def test_write_ack_without_visible_records_does_not_activate(self):
        def delayed_read(url, body, token, timeout):
            return {"value": []} if "/search.post.search?" in url else self.post(url, body, token, timeout)

        self.search.post_json = delayed_read
        with self.assertRaisesRegex(PublicationError, "do not match"):
            self.run_publish()
        self.assertEqual(self.active, "v1")

    def test_poll_visibility_rechecks_gated_search_token_before_reads(self):
        original = self.post
        sleeps = []
        tokens = []
        def token():
            tokens.append(True)
            if sleeps:
                raise RuntimeError("recovery maintenance cutoff reached")
            return "worker-token"
        def lag(url, body, token, timeout):
            response = original(url, body, token, timeout)
            if "/search.post.search?" in url:
                return {"value": []}
            return response
        self.search.get_token = token
        self.search.post_json = lag
        self.search.visibility_delays = (1,2)
        self.search.visibility_wait = sleeps.append
        with self.assertRaisesRegex(SearchError, "acquire an Entra token"):
            self.run_publish()
        self.assertEqual(sleeps, [1])
        self.assertEqual(len(tokens), 5)  # baseline + 2 writes + read + guarded retry
        self.assertEqual(self.write_ids, [c.key for c in self.chunks])
        self.assertEqual(self.active, "v1")
    def test_code_visibility_wait_is_read_only_and_keeps_the_publication_cas(self):
        self.source = SourceVersion("tenant", "source", "a" * 40, "acl", Modality.CODE)
        self.chunks = [Chunk(Citation(self.source, path="fixture.py", commit=self.source.version,
                                      line_start=1, line_end=1), 1, "fixture", "ex", "ch")]
        key = self.chunks[0].key
        for mode in ("visible", "stale", "never-visible", "mismatch"):
            with self.subTest(mode=mode):
                self.active, self.rows, self.write_ids, self.read_skips = "v1", {}, [], []

                def read_view(url, body, token, timeout):
                    page = self.post(url, body, token, timeout)
                    if "/search.post.search?" in url:
                        if mode == "never-visible" or len(self.read_skips) == 2:
                            return {"value": []}
                        if mode == "mismatch" and len(self.read_skips) == 3:
                            page["value"][0]["access_policy_id"] = "wrong"
                    return page

                def wait(_):
                    if mode == "stale":
                        self.active = "concurrent"

                self.search.post_json = read_view
                sleeper = Mock(side_effect=wait)
                self.search.visibility_wait = sleeper
                if mode == "visible":
                    self.assertEqual(self.run_publish(), {key})
                    self.assertEqual(self.active, self.source.version)
                else:
                    with self.assertRaises((PublicationError, SearchError)):
                        self.run_publish()
                    self.assertEqual(self.active, "concurrent" if mode == "stale" else "v1")
                self.assertEqual([c.args[0] for c in sleeper.call_args_list],
                                 [1, 2, 4, 8] if mode == "never-visible" else [1])
                self.assertEqual(self.write_ids, [key])
