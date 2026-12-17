"""Request spans preserve response bytes and exclude sensitive request and response content."""

import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("t22_runtime", Path(__file__).parents[1] / "infra/t22-smoke/protected-runtime.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class RuntimeTraceTests(unittest.TestCase):
    def test_response_preserved_and_trace_contains_only_allowed_metadata(self):
        records, headers = [], []
        def api(env, begin):
            begin("200 OK", [("Content-Type", "application/json")])
            return [b'{"quote":"private excerpt"}']
        app = runtime.traced(api, records.append)
        env = {"PATH_INFO": "/v1/collections/synthetic-t22/sources/source/answer",
               "HTTP_AUTHORIZATION": "Bearer private-token", "QUERY_STRING": "private-question"}
        body = b"".join(app(env, lambda *args: headers.extend(args[1])))
        self.assertIn(b"private excerpt", body)
        self.assertTrue(any(key == "traceparent" for key, _ in headers))
        record, = records
        self.assertEqual(record["outcome"], "ok")
        self.assertEqual(set(record), {"trace_id", "span_id", "parent_span_id", "stage",
                                      "version_key", "attempt", "duration_ms", "outcome"})
        self.assertNotIn("private", str(records))
        self.assertNotIn("source/answer", str(records))

    def test_denial_and_failure_spans(self):
        records = []
        def denied(env, begin):
            begin("403 Forbidden", [])
            return [b'{}']
        list(runtime.traced(denied, records.append)({}, lambda *args: None))
        def failure(env, begin):
            raise RuntimeError("private provider detail")
        with self.assertRaises(RuntimeError):
            list(runtime.traced(failure, records.append)({}, lambda *args: None))
        self.assertEqual([row["outcome"] for row in records], ["denied", "failed"])
        self.assertNotIn("private", str(records))

    def test_response_close_failure_is_logged_as_failed(self):
        records = []
        class Body:
            def __iter__(self):
                return iter([b"{}"])
            def close(self):
                raise RuntimeError("synthetic close failure")
        def api(env, begin):
            begin("200 OK", [])
            return Body()
        with self.assertRaises(RuntimeError):
            list(runtime.traced(api, records.append)({}, lambda *args: None))
        self.assertEqual(records[0]["outcome"], "failed")
