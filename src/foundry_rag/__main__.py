"""Run one dependency-free local development process."""

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

PORTS = {"api": 8000, "worker": 8001, "web": 8002}


def handler_for(service):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/healthz":
                self.respond(200, {"status": "ok", "service": service})
            elif service == "web" and path == "/":
                body = b"<!doctype html><title>Foundry RAG</title><h1>Foundry RAG</h1>"
                self.respond(200, body, "text/html; charset=utf-8")
            else:
                self.respond(404, {"error": "not_found"})

        def respond(self, status, data, content_type="application/json"):
            body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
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
