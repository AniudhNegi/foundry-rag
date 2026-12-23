"""Loopback-only App manifest callback: move generated credentials directly into Key Vault."""

import argparse
from datetime import datetime, timedelta, timezone
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import html
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from threading import Lock, Thread
import time
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.serialization import load_pem_private_key
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from .github.github_app import app_manifest, positive_id, secret_reference, transport


class Registration:
    """Keep the unpersisted credential values only in memory; output contains references only."""

    def __init__(self, vault_url, output, *, request=transport, azure_token=None):
        if not re.fullmatch(r'https://[a-z][a-z0-9-]{1,22}[a-z0-9]\.vault\.azure\.net', vault_url):
            raise ValueError('expected Azure Key Vault endpoint')
        self.vault_url, self.output = vault_url, Path(output)
        self.request, self.azure_token = request, azure_token or self._azure_token
        self.state = secrets.token_urlsafe(32)
        self.created = time.monotonic()
        self.lock = Lock()
        self.phase = 'waiting'
        self._credentials = None
        self.metadata = None

    @staticmethod
    def _azure_token():
        raw = subprocess.check_output(['az', 'account', 'get-access-token', '--resource',
                                       'https://vault.azure.net', '-o', 'json'], stderr=subprocess.DEVNULL)
        return json.loads(raw)['accessToken']

    def exchange(self, state, code):
        with self.lock:
            if (self.phase != 'waiting' or time.monotonic() - self.created > 3600
                    or not isinstance(state, str) or not hmac.compare_digest(state, self.state)
                    or not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', code)):
                raise ValueError('invalid or expired registration callback')
            row = self.request('POST', 'https://api.github.com/app-manifests/' + code + '/conversions',
                               {'Accept': 'application/vnd.github+json', 'User-Agent': 'foundry-rag-t26',
                                'X-GitHub-Api-Version': '2026-03-10', 'Content-Type': 'application/json'}, {})
            app_id = positive_id(row['id'])
            key = load_pem_private_key(row['pem'].encode(), password=None)
            if (not isinstance(key, RSAPrivateKey) or key.key_size < 2048
                    or not isinstance(row['webhook_secret'], str) or not 32 <= len(row['webhook_secret']) <= 512
                    or not re.fullmatch(r'[a-z0-9-]{1,100}', row['slug'])):
                raise ValueError('unexpected App credential response')
            self.metadata = {'app_id': app_id, 'slug': row['slug']}
            self._credentials = {'github-app-pem': row['pem'], 'github-webhook': row['webhook_secret']}
            self.phase = 'storing'

    def persist(self):
        with self.lock:
            if self.phase == 'ready':
                return self.metadata
            if self.phase != 'storing' or self._credentials is None:
                raise ValueError('no registration credentials pending')
            refs = {}
            for name, value in self._credentials.items():
                row = self.request('PUT', self.vault_url + '/secrets/' + name + '?api-version=2025-07-01',
                    {'Authorization': 'Bearer ' + self.azure_token(), 'Content-Type': 'application/json'},
                    {'value': value, 'attributes': {'enabled': True}})
                reference = secret_reference(row['id'])
                if not reference.startswith(self.vault_url + '/secrets/' + name + '/'):
                    raise ValueError('unexpected secret acknowledgement')
                refs[name] = reference
            result = {**self.metadata, 'private_key_secret_reference': refs['github-app-pem'],
                      'webhook_secret_references': [refs['github-webhook']]}
            self.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as stream:
                json.dump(result, stream)
                stream.flush()
                os.fsync(stream.fileno())
            self.metadata = result
            self._credentials = None
            self.phase = 'ready'
            return result


def serve(registration, name, webhook_url, port):
    manifest = app_manifest(name, webhook_url)
    manifest['redirect_url'] = f'http://localhost:{port}/github/callback'

    def persist_background():
        for _ in range(40):
            try:
                result = registration.persist()
                print(json.dumps({'phase': 'ready', 'app_id': result['app_id'], 'slug': result['slug']}), flush=True)
                return
            except Exception:
                print('{"phase":"storing","reason":"Vault acknowledgement pending"}', flush=True)
                time.sleep(10)
        print('{"phase":"storing","reason":"retry locally before closing this process"}', flush=True)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Callback query contains a one-use code. Never log URLs or request headers.

        def page(self, content, status=200):
            raw = ('<!doctype html><html><body>' + content + '</body></html>').encode()
            self.send_response(status)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'none'; form-action https://github.com; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.headers.get('Host') not in {f'localhost:{port}', f'127.0.0.1:{port}'}:
                return self.page('Invalid host', 400)
            location = urlsplit(self.path)
            if location.path == '/github/callback':
                try:
                    query = parse_qs(location.query, strict_parsing=True)
                    if set(query) != {'state', 'code'} or any(len(v) != 1 for v in query.values()):
                        raise ValueError
                    registration.exchange(query['state'][0], query['code'][0])
                    Thread(target=persist_background, daemon=True).start()
                    self.send_response(303)
                    self.send_header('Location', '/status')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.end_headers()
                    return
                except Exception:
                    return self.page('Registration was not confirmed. Check local status; no credentials are displayed.', 400)
            if location.path == '/status':
                if registration.phase == 'ready':
                    return self.page('<h1>App credentials stored in Key Vault</h1><p>Continue with selected-repository installation.</p>')
                return self.page('<meta http-equiv="refresh" content="3"><h1>Storing App credentials securely</h1><p>Keep this local process running.</p>')
            if location.path != '/' or registration.phase != 'waiting':
                return self.page('Not found', 404)
            return self.page('<h1>Register read-only Foundry GitHub App</h1><p>Contents and metadata: read only. No OAuth user token.</p>'
                '<form method="post" action="https://github.com/settings/apps/new?state=' + registration.state + '">'
                '<input type="hidden" name="manifest" value="' + html.escape(json.dumps(manifest), quote=True) + '">'
                '<button type="submit">Continue to GitHub</button></form>')

    server = HTTPServer(('127.0.0.1', port), Handler)
    print(json.dumps({'phase': 'waiting', 'local_url': f'http://localhost:{port}/'}), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--name', required=True)
    parser.add_argument('--webhook-url', required=True)
    parser.add_argument('--vault-url', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--port', type=int, default=8767)
    args = parser.parse_args()
    registration = Registration(args.vault_url, args.output)
    serve(registration, args.name, args.webhook_url, args.port)


if __name__ == '__main__':
    main()
