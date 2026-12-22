import json
from pathlib import Path
import runpy
import unittest


SEED = runpy.run_path(str(Path(__file__).resolve().parents[1] / "infra/t22-smoke/seed-synthetic.py"))["seed"]
SETTINGS = {
    "SMOKE_RUN_ID": "mock22",
    "FOUNDRY_SEARCH_ENDPOINT": "https://fdrt22-mock22.search.windows.net",
    "FOUNDRY_COSMOS_ENDPOINT": "https://fdrt22-mock22.documents.azure.com",
    "FOUNDRY_SEARCH_INDEX": "synthetic-t22",
    "FOUNDRY_EMBEDDING_DIMENSIONS": "1536",
    "ENTRA_TENANT_ID": "00000000-0000-0000-0000-000000000001",
    "SMOKE_SUBJECT_ID": "00000000-0000-0000-0000-000000000002",
}


class Fixture:
    def __init__(self):
        self.index = None
        self.rows = {}
        self.scopes = []

    def provider(self, settings, *, resource):
        self.scopes.append(resource)
        return lambda: "synthetic"

    def request(self, method, url, headers, body):
        if ".search.windows.net/" in url:
            if method == "PUT":
                assert headers["If-None-Match"] == "*"
                if self.index is not None:
                    return 412, None
                self.index = json.loads(body)
                return 201, self.index
            assert method == "GET"
            return 200, self.index
        assert "/colls/sources/docs" in url
        if method == "POST":
            row = json.loads(body)
            assert json.loads(headers["x-ms-documentdb-partitionkey"]) == [row["sourceKey"]]
            if row["id"] in self.rows:
                return 409, None
            self.rows[row["id"]] = row
            return 201, row
        assert method == "GET" and headers["x-ms-consistency-level"] == "Strong"
        return 200, self.rows[url.rsplit("/", 1)[-1]]


class SeedTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()

    def seed(self, settings=None):
        return SEED(settings or SETTINGS, request=self.fixture.request, provider=self.fixture.provider)

    def test_only_one_index_and_two_subject_grants_even_after_retry(self):
        self.assertEqual(self.seed(), self.seed())
        self.assertEqual(self.fixture.index["name"], "synthetic-t22")
        self.assertEqual(len(self.fixture.rows), 2)
        for row in self.fixture.rows.values():
            self.assertEqual(row["subject"], SETTINGS["SMOKE_SUBJECT_ID"])
            self.assertEqual(row["policies"], ["synthetic-t22"])

    def test_never_changes_an_existing_index_with_different_schema(self):
        self.fixture.index = {"name": "synthetic-t22", "fields": []}
        with self.assertRaisesRegex(RuntimeError, "conflicting synthetic Search schema"):
            self.seed()
        self.assertEqual(self.fixture.rows, {})

    def test_never_overwrites_a_conflicting_grant(self):
        self.seed()
        grant = next(iter(self.fixture.rows.values()))
        grant["policies"] = ["different"]
        with self.assertRaisesRegex(RuntimeError, "conflicting synthetic source grant"):
            self.seed()
        self.assertEqual(grant["policies"], ["different"])

    def test_t41_exact_operator_and_synthetic_git_grants(self):
        from hashlib import sha256
        from foundry_rag.github_snapshot import SnapshotPin
        from foundry_rag.repository_entitlements import grant_record
        pin = SnapshotPin(100, 200, 300, 69972736, SETTINGS["ENTRA_TENANT_ID"],
                          "synthetic-t22", "synthetic-t22", 1, "main", "1"*40)
        from dataclasses import asdict
        raw = json.dumps(asdict(pin))
        settings = SETTINGS | {"SMOKE_STAGE":"t40", "SMOKE_RUN_ID":"mockt41x",
            "FOUNDRY_SEARCH_ENDPOINT":"https://fdrt40-mockt41x.search.windows.net",
            "FOUNDRY_COSMOS_ENDPOINT":"https://fdrt40-mockt41x.documents.azure.com",
            "SMOKE_T41_RECOVERY_ENABLED":"1", "SMOKE_T41_GITHUB_APP_ID":"100",
            "SMOKE_T41_GITHUB_PIN":raw, "SMOKE_T41_GITHUB_PIN_SHA256":sha256(raw.encode()).hexdigest()}
        result = self.seed(settings)
        self.assertEqual(result["access_records"], 6)
        self.assertIn(grant_record(pin, SETTINGS["SMOKE_SUBJECT_ID"])["id"], self.fixture.rows)
        self.assertEqual(self.seed(settings), result)

    def test_t41_rejects_wrong_pin_before_data_plane(self):
        settings = SETTINGS | {"SMOKE_T41_RECOVERY_ENABLED":"1",
                                "SMOKE_T41_GITHUB_PIN":"{}", "SMOKE_T41_GITHUB_PIN_SHA256":"a"*64}
        with self.assertRaises(ValueError):
            self.seed(settings)
        self.assertEqual(self.fixture.scopes, [])
        self.assertEqual(self.fixture.rows, {})

    def test_unexpected_service_is_rejected_before_request_or_token(self):
        with self.assertRaises(ValueError):
            self.seed(SETTINGS | {"FOUNDRY_SEARCH_ENDPOINT": "https://other.search.windows.net"})
        self.assertEqual(self.fixture.scopes, [])


if __name__ == "__main__":
    unittest.main()
