"""Run one dependency-free local development process."""

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .demo import DemoSession


PORTS = {"api": 8000, "worker": 8001, "web": 8002}


def handler_for(service):
    session = DemoSession() if service == "api" else None

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/healthz":
                self.respond(200, {"status": "ok", "service": service})
            elif session is not None and path.startswith("/v1/demo/citations/"):
                evidence_id = path.removeprefix("/v1/demo/citations/")
                locator = session.resolve(evidence_id)
                if locator is None:
                    self.respond(404, {"error": "not_found"})
                else:
                    self.respond(200, {"mode": "synthetic", **locator})
            elif service == "web" and path == "/":
                body = b"<!doctype html><title>Foundry RAG</title><h1>Foundry RAG</h1>"
                self.respond(200, body, "text/html; charset=utf-8")
            else:
                self.respond(404, {"error": "not_found"})

        def do_POST(self):
            if session is None or urlsplit(self.path).path != "/v1/demo/query":
                self.respond(404, {"error": "not_found"})
                return
            if self.headers.get_content_type() != "application/json":
                self.respond(415, {"error": "expected_application_json"})
                return
            lengths = self.headers.get_all("Content-Length", [])
            if (len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()
                    or len(lengths[0]) > 4 or self.headers.get("Transfer-Encoding")):
                self.respond(400, {"error": "invalid_content_length"})
                return
            size = int(lengths[0])
            if not 1 <= size <= 8192:
                self.respond(413, {"error": "invalid_body_size"})
                return
            self.connection.settimeout(5)
            try:
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError("incomplete body")
                request = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError, TimeoutError):
                self.respond(400, {"error": "invalid_json"})
                return
            if (not isinstance(request, dict) or set(request) != {"question"}
                    or not isinstance(request["question"], str)
                    or not 1 <= len(request["question"].strip()) <= 2048):
                self.respond(400, {"error": "invalid_question"})
                return
            outcome = session.query(request["question"].strip())
            claims = [{"quote": claim.quote, "citation": f"/v1/demo/citations/{claim.evidence_id}"}
                      for claim in outcome.claims]
            self.respond(200, {"mode": "synthetic", "claims": claims,
                               "status": "insufficient_evidence" if outcome.abstained else "answered"})

        def respond(self, status, data, content_type="application/json"):
            body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=PORTS)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()
    raw_port = args.port if args.port is not None else os.getenv(
        f"FOUNDRY_{args.service.upper()}_PORT", str(PORTS[args.service])
    )
    try:
        port = int(raw_port)
        if not 0 <= port <= 65535:
            raise ValueError
    except ValueError:
        parser.error("port must be an integer from 0 to 65535")
    with ThreadingHTTPServer(("127.0.0.1", port), handler_for(args.service)) as server:
        print(f"{args.service} listening on 127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
