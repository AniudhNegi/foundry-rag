"""Cryptographic App JWT, narrowed tokens and pinned Key Vault transport with generated keys."""

from copy import deepcopy
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
import ssl
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.request import HTTPSHandler

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption
import jwt

from foundry_rag.github_app import (
    GitHubApp, GitHubDenied, GitHubUnavailable, VaultSecrets, app_manifest, github_opener, transport,
)


class GitHubTransportTests(TestCase):
    def test_pinned_bundle_loads_even_without_usable_os_trust(self):
        root = Path(__file__).resolve().parents[2]
        pin = f'certifi=={version("certifi")}'
        self.assertIn(pin, (root / 'requirements-entra.txt').read_text().splitlines())
        self.assertTrue(any(line.startswith(pin + ' --hash=sha256:') for line in
                            (root / 'infra/t40-staging/functions-linux.lock').read_text().splitlines()))
        with patch.dict('os.environ', {'SSL_CERT_FILE': '/missing-ca.pem', 'SSL_CERT_DIR': '/missing-ca-dir'}):
            handler, = [h for h in github_opener().handlers if isinstance(h, HTTPSHandler)]
        self.assertEqual(handler._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(handler._context.check_hostname)
        self.assertGreater(handler._context.cert_store_stats()['x509_ca'], 23)

    def test_github_uses_pinned_trust_and_key_vault_keeps_platform_trust(self):
        with patch('foundry_rag.github_app.github_opener') as github, patch('foundry_rag.github_app.build_opener') as platform:
            for opener in (github, platform):
                opener.return_value.open.return_value.__enter__.return_value.read.return_value = b'{}'
            self.assertEqual(transport('GET', 'https://api.github.com/app', {}), {})
            self.assertEqual(transport('GET', 'https://fixturevault.vault.azure.net/', {}), {})
            github.assert_called_once_with()
            platform.assert_called_once()
            self.assertEqual(github.return_value.open.call_args.args[0].host, 'api.github.com')
            self.assertEqual(platform.return_value.open.call_args.args[0].host, 'fixturevault.vault.azure.net')

    def test_missing_bundle_fails_closed_without_falling_back_to_platform(self):
        with patch('foundry_rag.github_app.certifi.where', return_value='/missing-ca.pem'), \
                patch('foundry_rag.github_app.build_opener') as platform:
            with self.assertRaisesRegex(GitHubUnavailable, 'credential request unavailable'):
                transport('GET', 'https://api.github.com/app', {})
            platform.assert_not_called()


class GitHubAppTests(TestCase):
    def setUp(self):
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.pem = self.private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
        self.ref = 'https://fixturevault.vault.azure.net/secrets/app-pem/' + 'a' * 32
        self.now = 1800000000
        self.vault_calls = []
        self.calls = []
        self.app_details = {'id': 100, 'permissions': {'contents': 'read', 'metadata': 'read'}}
        self.installation = {'id': 200, 'app_id': 100, 'account': {'id': 400}, 'suspended_at': None,
                             'repository_selection': 'selected', 'permissions': {'contents': 'read', 'metadata': 'read'}}
        self.token_response = {'token': 'ghs_' + 'x' * 40, 'permissions': {'contents': 'read', 'metadata': 'read'},
                               'repositories': [{'id': 300}],
                               'expires_at': datetime.fromtimestamp(self.now + 3500, timezone.utc).isoformat()}
        def vault_request(method, url, headers):
            self.vault_calls.append((method, url, headers))
            return {'id': self.ref, 'value': self.pem, 'attributes': {'enabled': True}}
        self.vault_request = Mock(side_effect=vault_request)
        self.vault = VaultSecrets(lambda: 'synthetic-azure-token', request=self.vault_request)
        self.app = GitHubApp(100, self.vault, self.ref, request=self.request, clock=lambda: self.now)

    def request(self, method, url, headers, body=None):
        self.calls.append((method, url, headers, body))
        self.assertEqual(headers['X-GitHub-Api-Version'], '2026-03-10')
        claims = jwt.decode(headers['Authorization'].split(' ', 1)[1], self.private.public_key(),
                            algorithms=['RS256'], options={'verify_exp': False, 'verify_iat': False})
        self.assertEqual(claims, {'iat': self.now - 60, 'exp': self.now + 540, 'iss': '100'})
        self.assertEqual(claims['exp'] - claims['iat'], 600)
        if url == 'https://api.github.com/app':
            return deepcopy(self.app_details)
        if url == 'https://api.github.com/app/installations/200':
            return deepcopy(self.installation)
        self.assertEqual((method, url), ('POST', 'https://api.github.com/app/installations/200/access_tokens'))
        self.assertEqual(body, {'repository_ids': [300], 'permissions': {'contents': 'read', 'metadata': 'read'}})
        return deepcopy(self.token_response)

    def test_private_key_only_from_pinned_vault_version_and_token_narrowed_to_one_repo(self):
        self.assertEqual(self.app.installation_token(200, 300, 400), self.token_response['token'])
        self.assertEqual(len(self.vault_calls), 1)
        method, url, headers = self.vault_calls[0]
        self.assertEqual((method, url), ('GET', self.ref + '?api-version=2025-07-01'))
        self.assertEqual(headers, {'Authorization': 'Bearer synthetic-azure-token'})
        self.assertEqual(len(self.calls), 3)
        self.assertNotIn(self.pem, repr(self.app.__dict__))

    def test_stateless_installation_tokens_are_supported_without_relaxing_header_safety(self):
        token = 'ghs_100_' + 'fixture-header.payload.' + 'signature-_' * 55
        self.token_response['token'] = token
        self.assertEqual(self.app.installation_token(200, 300, 400), token)
        for invalid in (token + '\r\nInjected: yes', 'x' * 4097, ''):
            self.token_response['token'] = invalid
            with self.assertRaises(GitHubDenied):
                self.app.installation_token(200, 300, 400)

    def test_broad_permissions_all_repositories_suspension_or_wrong_identity_fail_closed(self):
        for mutation in ({'repository_selection': 'all'}, {'suspended_at': '2026-12-01T00:00:00Z'},
                         {'app_id': 101}, {'permissions': {'contents': 'write', 'metadata': 'read'}}):
            original = self.installation
            self.installation = {**original, **mutation}
            with self.assertRaises(GitHubDenied):
                self.app.installation_token(200, 300, 400)
            self.assertFalse(any(c[0] == 'POST' for c in self.calls))
            self.installation = original
            self.calls.clear()
        self.app_details['permissions']['issues'] = 'read'
        with self.assertRaises(GitHubDenied):
            self.app.installation_token(200, 300, 400)

    def test_overbroad_or_expired_token_response_is_not_returned(self):
        original = deepcopy(self.token_response)
        for mutation in ({'repositories': [{'id': 300}, {'id': 301}]},
                         {'permissions': {'contents': 'write', 'metadata': 'read'}},
                         {'expires_at': '2020-01-01T00:00:00Z'},
                         {'expires_at': '2028-01-15T08:58:20'}):
            self.token_response = {**original, **mutation}
            with self.assertRaises(GitHubDenied):
                self.app.installation_token(200, 300, 400)

    def test_secret_reference_validation_prevents_arbitrary_fetch_and_redacts_errors(self):
        for reference in ('https://attacker.invalid/secrets/x/' + 'a' * 32,
                          self.ref + '?redirect=1', self.ref.rsplit('/', 1)[0], 'file:///tmp/key.pem'):
            with self.assertRaises(ValueError):
                self.vault.read(reference)
        self.assertEqual(self.vault_request.call_count, 0)
        self.vault_request.side_effect = RuntimeError('PRIVATE-CANARY ' + self.pem)
        with self.assertRaises(GitHubUnavailable) as captured:
            self.app.installation_token(200, 300, 400)
        self.assertEqual(str(captured.exception), 'GitHub App signing unavailable')
        self.assertNotIn('PRIVATE-CANARY', str(captured.exception))
        self.assertTrue(captured.exception.__suppress_context__)

    def test_disabled_secret_or_mismatched_returned_version_is_denied(self):
        for row in ({'id': self.ref, 'value': self.pem, 'attributes': {'enabled': False}},
                    {'id': self.ref + '1', 'value': self.pem, 'attributes': {'enabled': True}},
                    {'id': self.ref, 'value': self.pem, 'attributes': {'enabled': True, 'exp': 1}}):
            vault = VaultSecrets(lambda: 'synthetic', request=lambda *args: row)
            with self.assertRaises(GitHubUnavailable):
                vault.read(self.ref)

    def test_manifest_has_only_contents_metadata_read_and_no_oauth(self):
        manifest = app_manifest('Foundry RAG development', 'https://webhook.example.org/hooks/github')
        self.assertEqual(manifest['default_permissions'], {'contents': 'read', 'metadata': 'read'})
        self.assertEqual(manifest['default_events'], ['push'])
        self.assertFalse(manifest['public'])
        self.assertFalse(manifest['request_oauth_on_install'])
        for endpoint in ('http://host/hooks/github', 'https://user:pass@host/hooks/github',
                         'https://host/hooks/github?token=x', 'https://host/../hooks/github'):
            with self.assertRaises(ValueError):
                app_manifest('Foundry', endpoint)
