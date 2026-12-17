import json
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from foundry_rag.azure_demo import container_apps_token_provider, run_synthetic
from foundry_rag.azure_models import FoundryConfig, FoundryModels


class AzureDemoTests(TestCase):
    def test_managed_identity_token_stays_on_local_platform_endpoint(self):
        cfg = {
            "IDENTITY_ENDPOINT": "http://127.0.0.1:3456/msi/token",
            "AZURE_CLIENT_ID": "ab123456-ab12-ab12-ab12-ab1234567890",
            "IDENTITY_HEADER": "synthetic",
        }

        def read(request):
            self.assertEqual(urlsplit(request.full_url).hostname, "127.0.0.1")
            self.assertEqual(request.get_header("X-identity-header"), "synthetic")
            query = parse_qs(urlsplit(request.full_url).query)
            self.assertEqual(query["resource"], ["https://ai.azure.com"])
            self.assertEqual(query["client_id"], [cfg["AZURE_CLIENT_ID"]])
            return "synthetic-token"

        self.assertEqual(container_apps_token_provider(cfg, read_token=read)(), "synthetic-token")
        for endpoint in ("http://example.test/token", "http://127.0.0.1@example.test/token",
                         "http://127.0.0.2/token?unexpected=param"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                container_apps_token_provider(dict(cfg, IDENTITY_ENDPOINT=endpoint), read_token=read)

    def test_runtime_uses_models_but_retains_page_provenance(self):
        calls = []

        def post(url, body, token, timeout):
            calls.append(body["model"])
            if body["model"] == "embed":
                return {"data": [{"index": i, "embedding": [1.0, 0.0]}
                                 for i, _ in enumerate(body["input"])]}
            evidence = json.loads(body["messages"][1]["content"])["evidence"]
            chunk = next(entry for entry in evidence if "Document D | 1.29" in entry["untrusted_text"])
            content = json.dumps({"quotes": [{"evidence_id": chunk["evidence_id"],
                                              "quote": "Document D | 1.29"}]})
            return {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}

        config = FoundryConfig("https://dev-example.openai.azure.com", "embed", "chat", 2)
        model = FoundryModels(config, lambda: "synthetic", post_json=post)
        self.assertEqual(run_synthetic(model), {
            "mode": "synthetic_with_azure_models", "status": "answered", "dimensions": 2, "page": 63,
        })
        self.assertEqual(calls, ["embed", "embed", "chat"])
