import json
from unittest import TestCase

from scripts.t12_job_entry import emit_trace


class SmokeTelemetryTests(TestCase):
    connection = ("InstrumentationKey=00000000-0000-0000-0000-000000000123;"
                  "IngestionEndpoint=https://uksouth-0.in.applicationinsights.azure.com/")

    def test_trace_only_contains_synthetic_run_id_and_requires_acknowledgment(self):
        def accepted(request):
            self.assertEqual(request.full_url, "https://uksouth-0.in.applicationinsights.azure.com/v2/track")
            message, = json.loads(request.data)
            props = message["data"]["baseData"]["properties"]
            self.assertEqual(props, {"smokeRunId": "abc123", "fixture": "public-synthetic"})
            return {"itemsAccepted": 1}

        emit_trace(self.connection, "abc123", send=accepted)
        with self.assertRaisesRegex(RuntimeError, "acknowledge"):
            emit_trace(self.connection, "abc123", send=lambda _: {"itemsAccepted": 0})

    def test_never_sends_instrumentation_key_to_untrusted_host(self):
        with self.assertRaises(ValueError):
            emit_trace(self.connection.replace("uksouth-0.in.applicationinsights.azure.com", "untrusted.test"),
                       "abc123", send=lambda _: self.fail("should not send"))
