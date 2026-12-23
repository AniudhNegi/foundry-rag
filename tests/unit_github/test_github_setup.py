"""Generated App credentials go directly to pinned Vault versions; callback state cannot be replayed."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption
from foundry_rag.github_setup import Registration


class RegistrationTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / 'registration.json'
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
        self.secret = 'PRIVATE-CANARY-' + 'a' * 40
        self.calls = []
        self.fail_vault = False
        self.registration = Registration('https://fixturevault.vault.azure.net', self.output,
                                         request=self.request, azure_token=lambda: 'synthetic')

    def request(self, method, url, headers, body):
        self.calls.append((method, url))
        if method == 'POST':
            self.assertEqual(url, 'https://api.github.com/app-manifests/once-code/conversions')
            return {'id': 100, 'slug': 'foundry-test', 'pem': self.pem,
                    'webhook_secret': self.secret, 'client_secret': 'UNUSED-OAUTH-CANARY'}
        if self.fail_vault:
            raise RuntimeError('synthetic Vault outage')
        self.assertEqual(headers['Authorization'], 'Bearer synthetic')
        name = url.split('/secrets/')[1].split('?')[0]
        self.assertEqual(body['value'], self.pem if name == 'github-app-pem' else self.secret)
        return {'id': 'https://fixturevault.vault.azure.net/secrets/' + name + '/' + 'b' * 32}

    def test_one_use_callback_then_reference_only_metadata_and_no_plaintext_file(self):
        self.registration.exchange(self.registration.state, 'once-code')
        with self.assertRaises(ValueError):
            self.registration.exchange(self.registration.state, 'once-code')
        result = self.registration.persist()
        self.assertEqual(self.registration.phase, 'ready')
        self.assertIsNone(self.registration._credentials)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        stored = self.output.read_text()
        self.assertEqual(json.loads(stored), result)
        for value in (self.pem, self.secret, 'UNUSED-OAUTH-CANARY'):
            self.assertNotIn(value, stored)
        self.assertEqual(self.registration.persist(), result)
        self.assertEqual(len(self.calls), 3)

    def test_invalid_state_or_expiry_never_exchanges_and_failed_vault_write_keeps_memory_for_retry(self):
        with self.assertRaises(ValueError):
            self.registration.exchange('wrong-state', 'once-code')
        self.assertEqual(self.calls, [])
        self.registration.created -= 4000
        with self.assertRaises(ValueError):
            self.registration.exchange(self.registration.state, 'once-code')
        self.registration.created += 4000
        self.registration.exchange(self.registration.state, 'once-code')
        self.fail_vault = True
        with self.assertRaises(RuntimeError):
            self.registration.persist()
        self.assertFalse(self.output.exists())
        self.assertEqual(self.registration.phase, 'storing')
        self.fail_vault = False
        self.assertEqual(self.registration.persist()['app_id'], 100)

    def test_credential_destination_cannot_be_an_arbitrary_host(self):
        with self.assertRaises(ValueError):
            Registration('https://attacker.invalid', self.output)
