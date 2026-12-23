from contextlib import redirect_stderr
from io import StringIO
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from foundry_rag.azure_demo import container_apps_token_provider
from foundry_rag.azure_smoke import from_settings, main


class AzureSmokeTests(TestCase):
    def test_live_command_requires_explicit_opt_in(self):
        with patch("foundry_rag.azure_smoke.from_settings") as invoked, redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit):
                main(["--run-id", "abcdef"])
            invoked.assert_not_called()

    def test_run_id_and_separate_identity_required_before_any_network(self):
        with patch("foundry_rag.azure_smoke._post_json") as invoked:
            with self.assertRaises(ValueError):
                from_settings({}, "../wrong")
            with self.assertRaises(ValueError):
                from_settings({"AZURE_CLIENT_ID": "same", "SMOKE_QUERY_CLIENT_ID": "same"}, "abcdef")
            invoked.assert_not_called()

    def test_identity_accepts_only_fixed_service_audiences(self):
        settings = {"IDENTITY_ENDPOINT": "http://127.0.0.1/token", "IDENTITY_HEADER": "fixture",
                    "AZURE_CLIENT_ID": "ab123456-ab12-ab12-ab12-ab1234567890"}
        for audience in ("https://storage.azure.com/", "https://search.azure.com", "https://cosmos.azure.com"):
            def fake(request):
                self.assertEqual(parse_qs(urlsplit(request.full_url).query)["resource"], [audience])
                return "fixture"

            self.assertEqual(container_apps_token_provider(settings, resource=audience,
                                                            read_token=fake)(), "fixture")
        with self.assertRaises(ValueError):
            container_apps_token_provider(settings, resource="https://untrusted.test")
