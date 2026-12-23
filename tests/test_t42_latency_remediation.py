"""Local fake provider tests: no network, no staging latency claim."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import time
import unittest

from foundry_rag.azure_demo import _IdentityLease, container_apps_token_provider
from foundry_rag.azure_models import FoundryConfig, FoundryError, FoundryModels
from foundry_rag.operations import observe_with, operation

_SETTINGS = {"IDENTITY_ENDPOINT": "http://127.0.0.1/token", "IDENTITY_HEADER": "fixture",
             "AZURE_CLIENT_ID": "ab123456-ab12-ab12-ab12-ab1234567890"}


class Remediation(unittest.TestCase):
    def test_one_refresh_for_eight_concurrent_clients_and_no_shared_audience(self):
        now = [1000]
        ticks = [10]
        attempts = []
        lock = Lock()

        def read(req):
            with lock:
                attempts.append(req.full_url)
            time.sleep(.005)
            return _IdentityLease("fake-platform-token", 2000)

        opts = dict(read_token=read, wall_clock=lambda: now[0], monotonic=lambda: ticks[0])
        cosmos = container_apps_token_provider(_SETTINGS, resource="https://cosmos.azure.com", **opts)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: [cosmos() for i in range(10)], range(8)))
        self.assertEqual(results, [["fake-platform-token"] * 10] * 8)
        self.assertEqual(len(attempts), 1)
        search = container_apps_token_provider(_SETTINGS, resource="https://search.azure.com", **opts)
        self.assertEqual(search(), "fake-platform-token")
        self.assertEqual(len(attempts), 2)
        self.assertNotEqual(attempts[0], attempts[1])
        ticks[0] = 131
        self.assertEqual(cosmos(), "fake-platform-token")
        self.assertEqual(len(attempts), 3)

    def test_short_expiry_and_failed_refresh_never_use_stale(self):
        now = [1000]
        values = iter([_IdentityLease("first", 1500),
                       OSError("not logged"),
                       _IdentityLease("short", "1129"),
                       _IdentityLease("expired", 1000)])
        def read(_req):
            val = next(values)
            if isinstance(val, Exception):
                raise val
            return val
        provider = container_apps_token_provider(_SETTINGS, read_token=read,
                                                 wall_clock=lambda: now[0],
                                                 monotonic=lambda: now[0])
        self.assertEqual(provider(), "first")
        now[0] = 1121
        with self.assertRaisesRegex(FoundryError, "identity token request failed"):
            provider()
        self.assertEqual(provider(), "short")  # only 8 seconds left, never cached
        with self.assertRaises(FoundryError):
            provider()

    def test_opaque_return_compatibility_and_provider_status_only(self):
        requests = []
        opaque = container_apps_token_provider(_SETTINGS, read_token=lambda _: requests.append(1) or "opaque")
        self.assertEqual(opaque(), opaque())
        self.assertEqual(len(requests), 2)
        def reject(*_args):
            raise FoundryError("provider response private query content", status=429, retry_after=7)
        models = FoundryModels(FoundryConfig("https://fixture.openai.azure.com", "embed", "chat", 2),
                               lambda: "fake-token", post_json=reject)
        spans = []
        with observe_with(spans.append):
            with self.assertRaises(FoundryError):
                with operation("generate"):
                    models._call("chat/completions", {"model": "chat"})
        self.assertEqual(spans[0]["provider_status"], 429)
        self.assertEqual(spans[0]["provider_retry_after_s"], 7)
        self.assertEqual(spans[0]["reason_code"], "throttled")
        self.assertNotIn("private query", str(spans))
        self.assertNotIn("fake-token", str(spans))
