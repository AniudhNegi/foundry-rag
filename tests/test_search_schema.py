"""Offline Azure Search index shape checks."""

import unittest

from foundry_rag.search_schema import index_schema


class SearchSchemaTests(unittest.TestCase):
    def test_text_vector_scope_and_citation(self):
        schema = index_schema("chunks-local-v1", 384)
        fields = {f["name"]: f for f in schema["fields"]}
        self.assertTrue(fields["id"]["key"])
        self.assertTrue(fields["id"]["sortable"])
        for name in ("text", "title", "identifiers"):
            self.assertTrue(fields[name]["searchable"])
        for name in ("tenant_id", "source_version", "access_policy_id", "source_key", "modality"):
            self.assertTrue(fields[name]["filterable"])
        self.assertTrue(fields["locator_json"]["retrievable"])
        self.assertEqual(fields["vector"]["dimensions"], 384)
        self.assertFalse(fields["vector"]["filterable"])
        profile, = schema["vectorSearch"]["profiles"]
        self.assertEqual(fields["vector"]["vectorSearchProfile"], profile["name"])
        self.assertEqual(schema["vectorSearch"]["algorithms"][0]["name"], profile["algorithm"])

    def test_rejects_missing_or_invalid_dimensions_and_names(self):
        for bad in (0, -1, True, "384"):
            with self.subTest(dimension=bad), self.assertRaises(ValueError):
                index_schema("chunks-local-v1", bad)
        with self.assertRaises(ValueError):
            index_schema("Invalid_index", 384)
