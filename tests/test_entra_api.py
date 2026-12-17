from datetime import datetime, timedelta, timezone
import json
from unittest import TestCase
from wsgiref.util import setup_testing_defaults

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

from foundry_rag.entra_api import EntraAccessTokens, status_app


class EntraApiTests(TestCase):
    tenant = "11111111-1111-1111-1111-111111111111"
    audience = "22222222-2222-2222-2222-222222222222"
    caller = "33333333-3333-3333-3333-333333333333"
    owner = "44444444-4444-4444-4444-444444444444"
    outsider = "55555555-5555-5555-5555-555555555555"

    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.tokens = EntraAccessTokens(
            self.tenant, self.audience, [self.caller], select_key=lambda _: self.key.public_key(),
        )
        self.checked = []
        self.enabled = True
        self.app = status_app(self.tokens, allowed=self.allowed, load=self.load)

    def allowed(self, principal, collection, source):
        return self.enabled and (principal.tenant_id, principal.object_id, collection, source) == (
            self.tenant, self.owner, "manuals", "guide",
        )

    def load(self, principal, collection, source):
        self.checked.append((principal, collection, source))
        return "ready"

    def token(self, key=None, **changes):
        now = datetime.now(timezone.utc)
        claims = {"iss": self.tokens.issuer, "aud": self.audience, "azp": self.caller,
                  "tid": self.tenant, "oid": self.owner, "ver": "2.0", "scp": "Sources.Read",
                  "nbf": now - timedelta(minutes=2), "iat": now - timedelta(minutes=2),
                  "exp": now + timedelta(minutes=5)}
        return "Bearer " + jwt.encode({**claims, **changes}, key or self.key, algorithm="RS256", headers={"kid": "synthetic-key"})

    def request(self, token, **extra):
        env = {"REQUEST_METHOD": "GET", "PATH_INFO": "/v1/collections/manuals/sources/guide/status",
               "HTTP_AUTHORIZATION": token, **extra}
        setup_testing_defaults(env)
        response = []
        result = self.app(env, lambda code, headers: response.append(code))
        return response[0], json.loads(b"".join(result))

    def test_verified_user_gets_only_status(self):
        self.assertEqual(self.request(self.token()), ("200 OK", {"source": "guide", "status": "ready"}))
        self.assertEqual(len(self.checked), 1)

    def test_issuer_signature_audience_client_scope_and_expiry_are_enforced(self):
        for token in (self.token(key=self.other), self.token(aud=self.outsider),
                      self.token(tid=self.outsider), self.token(iss="https://untrusted.test"),
                      self.token(azp=self.outsider), self.token(scp="Sources.Write"),
                      self.token(idtyp="app"), self.token(exp=0), self.token(nbf=2**33)):
            with self.subTest():
                self.assertEqual(self.request(token)[0], "401 Unauthorized")
        self.assertFalse(self.checked)

    def test_client_headers_or_signed_token_groups_do_not_expand_scope(self):
        self.assertEqual(self.request(self.token(oid=self.outsider, groups=[self.owner]),
                                      HTTP_X_GROUPS=self.owner)[0], "404 Not Found")
        self.assertFalse(self.checked)

    def test_revocation_during_read_drops_response(self):
        def change(*args):
            self.enabled = False
            return self.load(*args)

        self.app = status_app(self.tokens, allowed=self.allowed, load=change)
        self.assertEqual(self.request(self.token())[0], "404 Not Found")
        self.assertEqual(len(self.checked), 1)
