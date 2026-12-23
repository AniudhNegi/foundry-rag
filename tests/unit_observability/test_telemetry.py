import json
import queue
import unittest

from foundry_rag.telemetry import start


class TelemetryTests(unittest.TestCase):
    def test_queue_propagation_and_allowlist(self):
        source = start("queue", "a" * 64, 0)
        sensitive = ["private text", "fake-key", "https://example.test/private?sig=fake"]
        carrier = {**source.inject_queue(), "baggage": sensitive[1]}
        broker = queue.Queue()
        broker.put(json.dumps({"metadata": carrier, "body": sensitive}))
        received = json.loads(broker.get())
        worker = start("extract", "a" * 64, 2, received["metadata"]).finish("retry")
        producer = source.finish("ok")
        self.assertEqual(worker["trace_id"], producer["trace_id"])
        self.assertEqual(worker["parent_span_id"], producer["span_id"])
        self.assertNotEqual(worker["span_id"], producer["span_id"])
        self.assertEqual((worker["stage"], worker["attempt"], worker["outcome"]),
                         ("extract", 2, "retry"))
        self.assertGreaterEqual(worker["duration_ms"], 0)
        for value in sensitive:
            self.assertNotIn(value, json.dumps(worker))

    def test_invalid_metadata_does_not_become_trace_context(self):
        malformed = {"traceparent": "00-" + "0" * 32 + "-" + "a" * 16 + "-00"}
        record = start("index", "f" * 64, 0, malformed).finish("ok")
        self.assertIsNone(record["parent_span_id"])
        with self.assertRaises(ValueError):
            start("index", "private/file.pdf", 0)
