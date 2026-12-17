from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from wsgiref.util import setup_testing_defaults

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion
from foundry_rag.entra_api import EntraAccessTokens, document_app, status_app


class EntraApiTests(TestCase):
    base = "/v1/collections/manuals/sources/guide"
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

    def document_routes(self):
        self.source = SourceVersion(self.tenant, "guide", "v1", "reader", Modality.PDF, SourceState.ACTIVE)
        self.chunk = Chunk(Citation(self.source, page=63), 0, "Document D | 1.29", "fixture", "v1")
        self.opened, self.reads, self.calls = [], [], []
        self.version_access = True

        def open_catalog(tenant, collection, source):
            self.opened.append((tenant, collection, source))
            return SimpleNamespace(tenant_id=tenant, source_id=source,
                                   active_manifest=lambda: (self.source, "fixture", {self.chunk.key}),
                                   lookup_preview=lambda _: "version-pinned-target")

        def retrieve(question, *, authorize, embed_query):
            self.calls.append("search")
            if authorize().permits(self.chunk):
                embed_query(question)
                return SimpleNamespace(evidence=(self.chunk,))
            return SimpleNamespace(evidence=())

        def choose_quotes(*, evidence, **kwargs):
            self.calls.append(evidence)
            return [{"evidence_id": self.chunk.key, "quote": self.chunk.text}]

        def read(target):
            self.reads.append(target)
            return self.chunk.text.encode()

        config = SimpleNamespace(dimensions=2, embedding_version="fixture")
        self.search = SimpleNamespace(config=config, retrieve=retrieve,
                                      find_evidence=lambda key, scope: self.chunk)
        self.blob = SimpleNamespace(read=read)
        self.models = SimpleNamespace(config=config, embed=lambda _: [[0.1, 0.2]], choose_quotes=choose_quotes)
        self.app = document_app(
            self.tokens, allowed=self.allowed, load_status=self.load, open_catalog=open_catalog,
            can_read=lambda principal, collection, version: self.version_access and version == self.source,
            search=self.search, blob=self.blob, models=self.models,
        )

    def post_question(self, token, body=b'{"question":"What is the score?"}', **extra):
        return self.request(token, REQUEST_METHOD="POST", PATH_INFO=self.base + "/answer",
                            CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/json",
                            **{"wsgi.input": BytesIO(body), **extra})

    def test_signed_caller_can_ask_and_open_exact_version_citation(self):
        self.document_routes()
        token = self.token()
        self.assertEqual(self.request(token)[1]["status"], "ready")
        code, answer = self.post_question(token)
        self.assertEqual(code, "200 OK")
        self.assertFalse(answer["abstained"])
        claim, = answer["claims"]
        self.assertEqual(claim["quote"], self.chunk.text)
        self.assertEqual(self.request(token, PATH_INFO=claim["citation_url"]),
                         ("200 OK", {"locator": {"page": 63}, "version": "v1", "text": self.chunk.text}))
        self.assertEqual(self.opened, [(self.tenant, "manuals", "guide")] * 2)
        self.assertEqual(self.reads, ["version-pinned-target"])

    def test_denied_requests_never_open_catalog_or_providers(self):
        self.document_routes()
        path = self.base + "/citations/" + self.chunk.key
        self.assertEqual(self.post_question(self.token(aud=self.outsider))[0], "401 Unauthorized")
        outsider = self.token(oid=self.outsider, groups=[self.owner])
        self.assertEqual(self.post_question(outsider, HTTP_X_GROUPS=self.owner)[0], "404 Not Found")
        self.assertEqual(self.request(outsider, PATH_INFO=path)[0], "404 Not Found")
        self.assertFalse(self.opened)
        self.assertFalse(self.calls)
        self.assertFalse(self.reads)

    def test_revocation_during_generation_and_preview_suppresses_content(self):
        self.document_routes()
        token = self.token()
        path = self.base + "/citations/" + self.chunk.key
        original = self.models.choose_quotes

        def revoke_during_model(**kwargs):
            self.enabled = False
            return original(**kwargs)

        self.models.choose_quotes = revoke_during_model
        self.assertEqual(self.post_question(token), ("404 Not Found", {"error": "source_not_found"}))
        self.enabled = True

        def revoke_during_preview(target):
            self.reads.append(target)
            self.version_access = False
            return self.chunk.text.encode()

        self.blob.read = revoke_during_preview
        self.assertEqual(self.request(token, PATH_INFO=path), ("404 Not Found", {"error": "source_not_found"}))
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(self.request(token, PATH_INFO=path)[0], "404 Not Found")
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(self.post_question(token), ("200 OK", {"abstained": True, "claims": []}))

    def test_malformed_bodies_do_not_reach_catalog(self):
        self.document_routes()
        token = self.token()
        for body in (b'{}', b'["question","value"]', b'{"question":"x","question":"y"}',
                     b'{"question":"\ud800"}', b'{"question":"' + b'x' * 17_000 + b'"}'):
            self.assertEqual(self.post_question(token, body)[0], "400 Bad Request")
        self.assertFalse(self.opened)
