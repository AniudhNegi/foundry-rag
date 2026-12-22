"""Serve the synthetic browser on localhost and relay authorized synthetic T22 API routes."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import os
import hashlib
import http.client
import ipaddress
import json
from importlib.resources import files
import re
import socket
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from .browser_flow import _HEADERS, _HTML
from .entra_api import guid


_HOST = "localhost:8765"
_COLLECTION = "/v1/collections/synthetic-t22"
_SOURCE = _COLLECTION + r"/sources/[a-f0-9]{64}"
_UPLOAD = _COLLECTION + "/uploads"
_READ = re.compile(_SOURCE + r"/(?:status|citations/[a-f0-9]{64})")
_ASK = re.compile(_SOURCE + "/answer")
_BEARER = re.compile(r"Bearer [A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_MAX_RESPONSE = 2 * 1024 * 1024


class PrivateConnection(http.client.HTTPSConnection):
    def __init__(self, host, ip):
        if not re.fullmatch(r"fdrt22-[a-z0-9]{6,12}-api\.[a-z0-9.-]+\.azurecontainerapps\.io", host):
            raise ValueError("expected the exact temporary Container Apps API hostname")
        if ipaddress.ip_address(ip) not in ipaddress.ip_network("10.53.0.0/26"):
            raise ValueError("expected a private IP in the disposable app subnet")
        super().__init__(host, timeout=30)
        self.ip = ip

    def connect(self):
        # Connect through the VPN to the fixed IP, but verify TLS for the
        # Container Apps hostname; no DNS or host-file change is required.
        sock = socket.create_connection((self.ip, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def reply(start, status, body=b"", kind="application/json"):
    headers = [(k, v.replace("connect-src 'self';",
                             "connect-src 'self' https://login.microsoftonline.com;")
                if k == "Content-Security-Policy" else v) for k, v in _HEADERS]
    start(status, headers + [("Content-Type", kind), ("Content-Length", str(len(body)))])
    return [body]


def app(tenant, client, audience, connect=None, *, synthetic_fixture=None, synthetic_cutoff=None, synthetic_receipt=None):
    tenant, client, audience = map(guid, (tenant, client, audience))
    source = files(__package__)
    fixture_pin = None if synthetic_fixture is None else hashlib.sha256(synthetic_fixture).digest()
    guarded = synthetic_cutoff is not None or synthetic_receipt is not None
    if guarded:
        if (fixture_pin is None or synthetic_cutoff is None or synthetic_cutoff.tzinfo is None
                or synthetic_receipt is None or connect is None):
            raise ValueError("Guarded synthetic uploads require a fixture, cutoff, receipt and connection")
        synthetic_receipt = Path(synthetic_receipt)
        if not synthetic_receipt.is_absolute():
            raise ValueError("Expected an absolute upload receipt path")
    signin = source.joinpath("t22_signin.js").read_bytes()
    flow = source.joinpath("foundry_flow.js").read_bytes()
    html = _HTML.replace(
        b"Local developer test. Use short-lived test tokens. This page does not sign in to Entra.",
        b"Synthetic T22 test. Use only the generated test PDF.",
    )
    html = html.replace(b'<button type="button" id="failures" data-enabled="1">Check failures</button>\n', b"")
    html = html.replace(b'<div id="failure-list" aria-live="polite"></div>\n', b"")
    start = html.index(b'<section aria-labelledby="session">')
    end = html.index(b"</section>", start) + len(b"</section>")
    html = html[:start] + (
        f'<section id="t22-signin" data-tenant="{tenant}" data-client="{client}" data-audience="{audience}">'
        '<h2>Test session</h2><button type="button" id="signin">Sign in to Entra</button>'
        '<p id="signin-status" role="status">Not signed in.</p>'
        '<input type="hidden" id="read"><input type="hidden" id="write"></section>'
    ).encode() + html[end:]
    html = html.replace(b'id="collection"', b'id="collection" value="synthetic-t22" readonly')
    html = html.replace(b'<script src="/assets/foundry-flow.js"', b'<script src="/assets/t22-signin.js" defer></script>'
                        b'<script src="/assets/foundry-flow.js"')
    if connect is None:
        html = html.replace(
            b"Synthetic T22 test. Use only the generated test PDF.",
            b"Sign-in check only. Upload and status checks are disabled until the private Azure API is connected.",
        ).replace(b'id="upload">', b'id="upload" disabled>').replace(
            b'id="check">', b'id="check" disabled>',
        ).replace(b"Choose a source or upload a PDF.", b"Sign in to verify your Entra session.")
    if fixture_pin is not None:
        html = html.replace(
            b"Synthetic T22 test. Use only the generated test PDF.",
            b'Synthetic T40 staging test. Use the <a href="/synthetic-fixture.pdf" download>generated PDF</a>.',
        )
    if guarded:
        html = html.replace(b'<label>PDF <input type="file" id="file" accept=".pdf,application/pdf"></label>\n', b"")
        html = html.replace(b'>Upload PDF</button>', b'>Upload built-in synthetic PDF</button>')
        original = b'    const file = el("file").files[0];'
        assert flow.count(original) == 1
        flow = flow.replace(original, b"""
    const response = await fetch("/synthetic-fixture.pdf", {credentials: "omit", redirect: "error", cache: "no-store"});
    if (!response.ok || response.headers.get("Content-Type") !== "application/pdf") {
        throw new Error("Generated synthetic PDF unavailable.");
    }
    const blob = await response.blob();
    const file = new File([blob], "synthetic-fixture.pdf", {type: "application/pdf"});
""")
        flow = flow.replace(b'let readySource = null;', b'let readySource = null;\nlet syntheticUploadAttempted = false;')
        flow = flow.replace(b'el("upload").addEventListener("click", () => run(async () => {',
                            b'el("upload").addEventListener("click", () => run(async () => {\n'
                            b'    if (syntheticUploadAttempted) throw new Error("Upload already attempted. Check status; do not retry.");\n'
                            b'    if (!window.foundryGetAccessToken?.()) throw new Error("Sign in to Entra before uploading.");\n'
                            b'    syntheticUploadAttempted = true;')
        flow = flow.replace(b'if (response.status === 401)', b'if (response.status === 409) throw new Error("Synthetic upload refused. Do not retry; check with the operator.");\n        if (response.status === 401)')
        flow = flow.replace(b'el("ask").disabled = !readySource;',
                            b'el("ask").disabled = !readySource;\n        el("upload").disabled = syntheticUploadAttempted;')
    routes = {"/": (html, "text/html; charset=utf-8"), "/auth/callback": (html, "text/html; charset=utf-8"),
              "/assets/t22-signin.js": (signin, "text/javascript; charset=utf-8"),
              "/assets/foundry-flow.js": (flow, "text/javascript; charset=utf-8")}

    if fixture_pin is not None:
        routes["/synthetic-fixture.pdf"] = (synthetic_fixture, "application/pdf")

    def serve(env, start_response):
        if env.get("HTTP_HOST") != _HOST or env.get("HTTP_ORIGIN") not in (None, "http://" + _HOST):
            return reply(start_response, "403 Forbidden", b'{"error":"invalid test origin"}')
        path, method = env.get("PATH_INFO", ""), env.get("REQUEST_METHOD")
        if path in routes and method == "GET":
            return reply(start_response, "200 OK", *routes[path])
        if env.get("HTTP_SEC_FETCH_SITE") == "cross-site":
            return reply(start_response, "403 Forbidden", b'{"error":"invalid test origin"}')
        if env.get("QUERY_STRING") or not (
            method == "GET" and _READ.fullmatch(path) or method == "POST" and
                (path == _UPLOAD or _ASK.fullmatch(path))
        ):
            return reply(start_response, "404 Not Found", b'{"error":"unknown test route"}')
        token = env.get("HTTP_AUTHORIZATION", "")
        if len(token) > 8192 or not _BEARER.fullmatch(token):
            return reply(start_response, "401 Unauthorized", b'{"error":"test token required"}')
        if connect is None:
            return reply(start_response, "503 Service Unavailable", b'{"error":"private API not connected"}')
        payload = None
        headers = {"Authorization": token}
        if method == "POST":
            cap, kind = (12 * 1024 * 1024, "application/pdf") if path == _UPLOAD else (16_384, "application/json")
            try:
                size = int(env.get("CONTENT_LENGTH", ""))
            except ValueError:
                size = 0
            if not 0 < size <= cap or env.get("CONTENT_TYPE") != kind:
                return reply(start_response, "400 Bad Request", b'{"error":"invalid test body"}')
            payload = env["wsgi.input"].read(size)
            if len(payload) != size:
                return reply(start_response, "400 Bad Request", b'{"error":"incomplete test body"}')
            if path == _UPLOAD and fixture_pin is not None and hashlib.sha256(payload).digest() != fixture_pin:
                return reply(start_response, "403 Forbidden", b'{"error":"T40 only accepts the generated test PDF"}')
            if path == _UPLOAD and guarded:
                if datetime.now(timezone.utc) >= synthetic_cutoff:
                    return reply(start_response, "409 Conflict", b'{"error":"synthetic upload cutoff passed"}')
                # Claim exactly one attempt across concurrent requests and process restarts.
                # Do not release this claim after an ambiguous upstream response.
                try:
                    descriptor = os.open(synthetic_receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(descriptor, "wb") as receipt:
                        receipt.write(fixture_pin.hex().encode("ascii"))
                except FileExistsError:
                    return reply(start_response, "409 Conflict", b'{"error":"synthetic upload already attempted"}')
                except OSError:
                    return reply(start_response, "503 Service Unavailable", b'{"error":"synthetic upload receipt unavailable"}')
                if datetime.now(timezone.utc) >= synthetic_cutoff:
                    return reply(start_response, "409 Conflict", b'{"error":"synthetic upload cutoff passed"}')
            headers["Content-Type"] = kind
        conn = None
        try:
            conn = connect()
            if path == _UPLOAD and guarded and datetime.now(timezone.utc) >= synthetic_cutoff:
                return reply(start_response, "409 Conflict", b'{"error":"synthetic upload cutoff passed"}')
            conn.request(method, path, body=payload, headers=headers)
            result = conn.getresponse()
            body = result.read(_MAX_RESPONSE + 1)
            if (len(body) > _MAX_RESPONSE or result.status not in
                    (200, 201, 202, 400, 401, 403, 404, 409, 413, 415, 429, 503)):
                raise ValueError("unexpected API response")
            json.loads(body)
            return reply(start_response, f"{result.status} {http.client.responses[result.status]}", body)
        except (OSError, ValueError, http.client.HTTPException):
            return reply(start_response, "502 Bad Gateway", b'{"error":"private API unavailable"}')
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    # Closing the transport must not replace a response or leak
                    # provider details after its headers have already been sent.
                    pass

    return serve


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *_):
        # Never log the callback URL or authorization code.
        pass


class LocalServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--client", required=True)
    parser.add_argument("--audience", required=True)
    parser.add_argument("--api-host")
    parser.add_argument("--api-ip")
    parser.add_argument("--console-worker")
    args = parser.parse_args()
    if args.console_worker:
        if not args.api_host or args.api_ip:
            parser.error("--console-worker requires --api-host")
        from .t22_console import ConsoleConnection
        ConsoleConnection(args.api_host, args.console_worker).close()
        connect = lambda: ConsoleConnection(args.api_host, args.console_worker)
    elif args.api_host or args.api_ip:
        if not args.api_host or not args.api_ip:
            parser.error("--api-host and --api-ip must be provided together")
        PrivateConnection(args.api_host, args.api_ip).close()
        connect = lambda: PrivateConnection(args.api_host, args.api_ip)
    else:
        connect = None
    with make_server("127.0.0.1", 8765, app(args.tenant, args.client, args.audience, connect),
                     server_class=LocalServer, handler_class=QuietHandler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
