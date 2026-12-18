"""Exercise the opt-in WSGI shell and browser code without Azure."""

from pathlib import Path
import shutil
import subprocess
import unittest

import foundry_rag.browser_flow as flow


class BrowserFlowTests(unittest.TestCase):
    def test_serves_ui_and_preserves_protected_api_requests(self):
        def api(env, respond):
            self.assertEqual(env["HTTP_AUTHORIZATION"], "Bearer fixture")
            respond("401 Unauthorized", [])
            return [b"protected"]

        app = flow.browser_flow(api)
        observed = []

        def respond(code, headers):
            observed.append((code, dict(headers)))

        page = b"".join(app({"PATH_INFO": "/", "REQUEST_METHOD": "GET"}, respond))
        self.assertIn(b"/assets/foundry-flow.js", page)
        self.assertEqual(observed[-1][1]["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", observed[-1][1]["Content-Security-Policy"])
        body = app({"PATH_INFO": "/assets/foundry-flow.js", "REQUEST_METHOD": "HEAD"}, respond)
        self.assertEqual(body, [])
        self.assertIn("javascript", observed[-1][1]["Content-Type"])
        blocked = app({"PATH_INFO": "/v1/collections/a/sources/b/status", "REQUEST_METHOD": "GET",
                       "HTTP_AUTHORIZATION": "Bearer fixture"}, respond)
        self.assertEqual((observed[-1][0], blocked), ("401 Unauthorized", [b"protected"]))

    @unittest.skipUnless(shutil.which("node"), "Node is required for the browser script fixture")
    def test_browser_script_upload_status_answer_and_citation(self):
        subprocess.run(
            ["node", str(Path(__file__).with_name("browser_flow_fixture.cjs")),
             str(Path(flow.__file__).with_name("foundry_flow.js"))],
            check=True, timeout=10,
        )

    @unittest.skipUnless(shutil.which("node"), "Node is required for the browser script fixture")
    def test_sources_failure_panel_and_operator_replay(self):
        subprocess.run(
            ["node", str(Path(__file__).with_name("failure_flow_fixture.cjs")),
             str(Path(flow.__file__).with_name("foundry_flow.js"))], check=True, timeout=10,
        )
        page = b"".join(flow.browser_flow(lambda *_: [], failures=True)(
            {"PATH_INFO": "/", "REQUEST_METHOD": "GET"}, lambda *_: None))
        self.assertIn(b'id="failures"', page)
