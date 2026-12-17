from hashlib import sha256
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
import json
from socket import create_connection

from foundry_rag.pdf_browser import MAX_UPLOAD, PdfSession, handler_for
from pdf_browser_fixture import make_pdf


class PdfBrowserTest(TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(PdfSession()))
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, *, body=None, content_type=None, origin=None, **extra):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        headers = dict(extra)
        if method == "POST":
            headers.update(Origin=origin or self.address, **{"Content-Type": content_type})
        try:
            conn.request(method, path, body, headers)
            result = conn.getresponse()
            return result.status, result.read().decode(), dict(result.getheaders())
        finally:
            conn.close()

    def upload(self, line):
        data = make_pdf(line)
        code, body, _ = self.request("POST", "/sources", body=data, content_type="application/pdf")
        self.assertEqual(code, 201, body)
        result = json.loads(body)
        self.assertEqual(result["state"], "Ready")
        self.assertEqual(result["version"], sha256(data).hexdigest())
        return result["version"]

    def ask(self, text):
        status, body, _ = self.request("POST", "/ask", body=json.dumps({"question": text}),
                                      content_type="application/json")
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_real_upload_answer_preview_and_replace(self):
        self.assertIsNone(self.ask("What is the Atlas cargo limit?")["answer"])
        version = self.upload("Atlas cargo limit: 47 crates <b>only</b>.")
        response = self.ask("What is the Atlas cargo limit?")
        self.assertEqual(response["version"], version)
        self.assertEqual(response["page"], 2)
        self.assertIn("47 crates", response["answer"])
        code, page, headers = self.request("GET", response["citation"])
        self.assertEqual(code, 200)
        self.assertIn("<h1>Page 2</h1>", page)
        self.assertIn(version, page)
        self.assertIn("47 crates &lt;b&gt;only&lt;/b&gt;", page)
        self.assertNotIn("<b>only</b>", page)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIsNone(self.ask("Who is the finance officer?")["answer"])
        new_version = self.upload("Atlas cargo limit: 91 crates.")
        self.assertNotEqual(new_version, version)
        self.assertEqual(self.request("GET", response["citation"])[0], 404)
        self.assertIn("91 crates", self.ask("What is the Atlas cargo limit?")["answer"])

    def test_larger_extraction_and_broad_question_return_versioned_evidence(self):
        data = make_pdf("placeholder")
        large_page = ("ordinary background text length for the local extraction test. " * 12 + "\n") * 415
        pages = [(1, large_page + "Graph RAG is useful when the question depends on relationships."),
                 (2, "Hybrid RAG combines keyword and vector search for mixed questions.")]
        with patch("foundry_rag.pdf_browser.layout_pages", return_value=iter(pages)):
            status, body, _ = self.request("POST", "/sources", body=data, content_type="application/pdf")
        self.assertEqual(status, 201, body)
        result = self.ask("explain different type of rag system and its usage")
        self.assertEqual(result["version"], sha256(data).hexdigest())
        self.assertEqual({row["page"] for row in result["excerpts"]}, {1, 2})
        for item in result["excerpts"]:
            status, body, _ = self.request("GET", item["citation"])
            self.assertEqual(status, 200)
            self.assertIn(item["quote"], body)

    def test_idle_browser_connection_does_not_block_requests(self):
        with create_connection(("127.0.0.1", self.server.server_port), timeout=2):
            status, body, _ = self.request("GET", "/source-state")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {"state": "Empty"})

    def test_cross_origin_invalid_host_and_bad_pdf(self):
        self.assertEqual(self.request("POST", "/sources", body=b"no", content_type="application/pdf",
                                      origin="https://not-local.example")[0], 403)
        self.assertEqual(self.request("GET", "/", Host="not-local.example")[0], 403)
        self.assertEqual(self.request("POST", "/sources", body=b"not pdf",
                                      content_type="application/pdf")[0], 422)
        self.assertEqual(self.request("POST", "/sources", body=b"x", content_type="application/pdf",
                                      **{"Content-Length": str(MAX_UPLOAD + 1)})[0], 413)
