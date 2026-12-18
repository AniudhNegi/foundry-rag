"""Exercise the relay through a real local terminal and verified HTTPS without Azure."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import pty
import select
import shlex
import shutil
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from foundry_rag.t22_console import ConsoleConnection, _REMOTE, start_shell


class LocalTerminal:
    def __init__(self, certificate, host):
        self.master, slave = pty.openpty()
        self.process = subprocess.Popen(["sh"], stdin=slave, stdout=slave, stderr=slave,
                                        env={**os.environ, "SSL_CERT_FILE": str(certificate)})
        os.close(slave)
        self.frames = [b"\x01Connecting...", b"\x01Successfully connected to container: local"]
        self.captured = bytearray()
        self.ready = False
        program = _REMOTE.replace("HOST", repr(host))
        start_shell(self, "stty -echo; exec python3 -u -c " + shlex.quote(program) + "\n")

    def send(self, frame):
        if frame[:2] == b"\x00\x00":
            if self.ready and len(frame) > 1026:
                raise OSError("hosted terminal input frame exceeds supported size")
            payload = memoryview(frame[2:])
            while payload:
                count = os.write(self.master, payload)
                payload = payload[count:]

    def recv(self):
        if self.frames:
            return self.frames.pop(0)
        ready, _, _ = select.select([self.master], [], [], 8)
        if not ready:
            raise OSError("local terminal timed out")
        content = os.read(self.master, 16384)
        self.captured.extend(content)
        if b"T22READY\n" in content.replace(b"\r\n", b"\n"):
            self.ready = True
        return b"\x00\x01" + content

    def disconnect(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        os.close(self.master)


@unittest.skipUnless(shutil.which("openssl"), "local HTTPS issuer requires OpenSSL")
class LocalTransportTests(unittest.TestCase):
    def test_real_terminal_tls_and_credential_echo_suppression(self):
        upload = b"%PDF-synthetic\n" + b"x" * 32768
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer synthetic-credential":
                    self.send_error(401)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"status":"ready"}')

            def do_POST(self):
                if (self.headers.get("Authorization") != "Bearer synthetic-credential"
                        or self.rfile.read(int(self.headers["Content-Length"])) != upload):
                    self.send_error(400)
                    return
                self.send_response(201)
                self.end_headers()
                self.wfile.write(b'{"status":"uploaded"}')

            def log_message(self, *_):
                pass

        with TemporaryDirectory() as folder:
            certificate, key = Path(folder) / "cert.pem", Path(folder) / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-keyout", str(key), "-out", str(certificate), "-subj", "/CN=localhost",
                            "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
            with HTTPServer(("127.0.0.1", 0), Handler) as server:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(certificate, key)
                server.socket = context.wrap_socket(server.socket, server_side=True)
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                terminal = LocalTerminal(certificate, f"127.0.0.1:{server.server_port}")
                relay = ConsoleConnection("fdrt22-mock22-api.test.uksouth.azurecontainerapps.io",
                                          "fdrt22-mock22-worker", connect=lambda *_: terminal)
                try:
                    relay.request("GET", "/v1/collections/synthetic-t22/sources/" + "0" * 64 + "/status",
                                  headers={"Authorization": "Bearer synthetic-credential"})
                    response = relay.getresponse()
                    self.assertEqual((response.status, response.read()), (200, b'{"status":"ready"}'))
                    self.assertNotIn(b"synthetic-credential", terminal.captured)
                finally:
                    relay.close()
                terminal = LocalTerminal(certificate, f"127.0.0.1:{server.server_port}")
                relay = ConsoleConnection("fdrt22-mock22-api.test.uksouth.azurecontainerapps.io",
                                          "fdrt22-mock22-worker", connect=lambda *_: terminal)
                try:
                    relay.request("POST", "/v1/collections/synthetic-t22/uploads", body=upload,
                                  headers={"Authorization": "Bearer synthetic-credential",
                                           "Content-Type": "application/pdf"})
                    response = relay.getresponse()
                    self.assertEqual((response.status, response.read()), (201, b'{"status":"uploaded"}'))
                    self.assertNotIn(b"synthetic-credential", terminal.captured)
                finally:
                    relay.close()
                    server.shutdown()
                    thread.join(timeout=5)
