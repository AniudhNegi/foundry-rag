from datetime import datetime, timedelta, timezone
from functools import partial
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest
from foundry_rag import protected_api
from foundry_rag.source_access import CosmosSourceAccess
from foundry_rag.rerank import RerankConfig, Reranker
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
        result = self.app(env, lambda code, headers: (response.append(code), setattr(self, "headers", dict(headers))))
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

    def document_routes(self, reranker=None, trace_receipts=False):
        self.source = SourceVersion(self.tenant, "guide", "v1", "reader", Modality.PDF, SourceState.ACTIVE)
        self.chunk = Chunk(Citation(self.source, page=63), 0, "Document D | 1.29", "fixture", "v1")
        self.opened, self.reads, self.calls = [], [], []
        self.version_access = True
        self.published = True

        def open_catalog(tenant, collection, source):
            self.opened.append((tenant, collection, source))
            return SimpleNamespace(tenant_id=tenant, source_id=source,
                                   active_manifest=lambda: (self.source, "fixture", {self.chunk.key} if self.published else set()),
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
            search=self.search, blob=self.blob, models=self.models, reranker=reranker, trace_receipts=trace_receipts,
        )

    def post_question(self, token, body=b'{"question":"What is the score?"}', **extra):
        return self.request(token, REQUEST_METHOD="POST", PATH_INFO=self.base + "/answer",
                            CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/json",
                            **{"wsgi.input": BytesIO(body), **extra})

    def test_trace_header_only_authorized_successful_answer_in_opt_in(self):
        from foundry_rag.operations import observe_with
        events = []
        self.document_routes(trace_receipts=True)
        with observe_with(events.append):
            self.assertEqual(self.post_question(self.token())[0], "200 OK")
            trace = self.headers["X-Foundry-Query-Trace"]
            roots = [r for r in events if r.get("stage") == r.get("root_stage") == "query"]
            self.assertEqual([r["trace_id"] for r in roots], [trace])
            self.assertEqual(self.post_question(self.token())[0], "200 OK")
            self.assertNotEqual(self.headers["X-Foundry-Query-Trace"], trace)
            self.assertEqual(self.request(self.token())[0], "200 OK")
            self.assertNotIn("X-Foundry-Query-Trace", self.headers)
            self.assertEqual(self.post_question(self.token(oid=self.outsider))[0], "404 Not Found")
            self.assertNotIn("X-Foundry-Query-Trace", self.headers)
            self.assertEqual(self.post_question(self.token(), b'{}')[0], "400 Bad Request")
            self.assertNotIn("X-Foundry-Query-Trace", self.headers)
        self.document_routes()
        self.assertEqual(self.post_question(self.token())[0], "200 OK")
        self.assertNotIn("X-Foundry-Query-Trace", self.headers)

    def test_reranker_receives_only_authorized_published_evidence(self):
        scored = []
        outcomes = []

        def pairs(items, **config):
            scored.append((items, config))
            return [1.0]

        self.document_routes(Reranker(RerankConfig("synthetic-v1"), pairs,
                                     lambda *args: outcomes.append(args)))
        original = self.search.retrieve
        hidden = Chunk(Citation(self.source, page=62), 0, "Not published", "fixture", "v1")

        def retrieve(*args, **kwargs):
            result = original(*args, **kwargs)
            return SimpleNamespace(evidence=(hidden, *result.evidence))

        self.search.retrieve = retrieve
        code, body = self.post_question(self.token())
        self.assertEqual(code, "200 OK")
        self.assertEqual(body["claims"][0]["quote"], self.chunk.text)
        self.assertEqual(scored, [((("What is the score?", self.chunk.text),),
                                  {"model_version": "synthetic-v1", "timeout_seconds": 2.0})])
        self.assertEqual(outcomes, [("rerank", "ok")])

    def test_removed_evidence_never_returns_a_quote_or_citation(self):
        self.document_routes()
        original = self.models.choose_quotes

        def retract(**kwargs):
            self.published = False
            return original(**kwargs)

        self.models.choose_quotes = retract
        self.assertEqual(self.post_question(self.token()), ("200 OK", {"abstained": True, "claims": []}))
        self.assertEqual(self.request(self.token(), PATH_INFO=self.base + "/citations/" + self.chunk.key)[0],
                         "404 Not Found")
        self.assertFalse(self.reads)

    def test_reranker_timeout_is_a_redacted_error_and_skips_answer_model(self):
        outcomes = []

        def timeout(*args, **kwargs):
            raise TimeoutError("provider details must not reach the caller")

        self.document_routes(Reranker(RerankConfig("synthetic-v1"), timeout,
                                     lambda *args: outcomes.append(args)))
        self.assertEqual(self.post_question(self.token()),
                         ("503 Service Unavailable", {"error": "rerank_unavailable"}))
        self.assertEqual(self.calls, ["search"])
        self.assertEqual(outcomes, [("rerank", "failed")])

    def test_revocation_during_reranking_skips_answer_model(self):
        def score(*args, **kwargs):
            self.version_access = False
            return [1.0]

        self.document_routes(Reranker(RerankConfig("synthetic-v1"), score, lambda *_: None))
        self.assertEqual(self.post_question(self.token()),
                         ("200 OK", {"abstained": True, "claims": []}))
        self.assertEqual(self.calls, ["search"])

    def test_signed_caller_can_ask_and_open_exact_version_citation(self):
        self.document_routes()
        token = self.token()
        self.assertEqual(self.request(token)[1]["status"], "ready")
        code, answer = self.post_question(token)
        self.assertEqual(code, "200 OK")
        self.assertFalse(answer["abstained"])
        claim, = answer["claims"]
        self.assertEqual(claim["quote"], self.chunk.text)
        self.assertEqual((claim["locator"], claim["version"]), ({"page": 63}, "v1"))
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

    def cosmos_routes(self, reranker=None):
        self.document_routes()
        grant = digest("reader", self.tenant, "manuals", self.owner)
        source = digest("source", self.tenant, "guide")
        published = digest(self.tenant, "guide")
        citation = self.chunk.citation.key
        common = {"tenant": self.tenant, "collection": "manuals"}
        records = {
            ("sources", grant): {**common, "subject": self.owner, "policies": ["reader"]},
            ("sources", source): {**common, "source": "guide", "policy": "reader", "status": "ready"},
            ("publication", published): {
                "_etag": '"v1"', "revoked": False, "staged": None,
                "active": {"source": {"tenant_id": self.tenant, "source_id": "guide", "version": "v1",
                                      "access_policy_id": "reader", "modality": "pdf"},
                           "embeddingVersion": "fixture", "manifestIds": [self.chunk.key],
                           "previews": {citation: {"citation_key": citation, "container": "derived",
                                                   "name": "fixture.txt", "version_id": "2026-01-01T00:00:00Z",
                                                   "etag": '"v1"', "offset": 0, "length": len(self.chunk.text)}}},
            },
        }
        self.cosmos_reads = []
        self.cosmos_records = records

        def request(method, url, headers, data):
            key, = json.loads(headers["x-ms-documentdb-partitionkey"])
            container = url.split("/")[-3]
            self.assertEqual(url, f"https://fixture.documents.azure.com/dbs/foundry-operations/colls/{container}/docs/{key}")
            self.assertEqual((method, data, headers["x-ms-consistency-level"]), ("GET", None, "Strong"))
            self.cosmos_reads.append(container)
            row = records.get((container, key))
            return (404, None) if row is None else (200, {"id": key, "sourceKey": key, **row})

        settings = {"ENTRA_TENANT_ID": self.tenant, "ENTRA_API_CLIENT_ID": self.audience,
                    "ENTRA_ALLOWED_CLIENT_IDS": self.caller, "FOUNDRY_EMBEDDING_DIMENSIONS": "2",
                    "FOUNDRY_SEARCH_ENDPOINT": "https://fixture.search.windows.net", "FOUNDRY_SEARCH_INDEX": "fixture",
                    "FOUNDRY_OPENAI_ENDPOINT": "https://fixture.openai.azure.com", "FOUNDRY_EMBEDDING_VERSION": "fixture",
                    "FOUNDRY_EMBEDDING_DEPLOYMENT": "embed", "FOUNDRY_ANSWER_DEPLOYMENT": "answer",
                    "FOUNDRY_BLOB_ENDPOINT": "https://fixture.blob.core.windows.net",
                    "FOUNDRY_COSMOS_ENDPOINT": "https://fixture.documents.azure.com"}
        with (patch.object(protected_api, "AzureSearch", return_value=self.search),
              patch.object(protected_api, "FoundryModels", return_value=self.models),
              patch.object(protected_api, "AzureBlob", return_value=self.blob),
              patch.object(protected_api, "CosmosSourceAccess", partial(CosmosSourceAccess, request=request)),
              patch.object(protected_api, "container_apps_token_provider", return_value=lambda: "fixture")):
            self.app = protected_api.from_settings(settings, reranker=reranker)
        jwks = patch.object(jwt.PyJWKClient, "get_signing_key_from_jwt",
                            return_value=SimpleNamespace(key=self.key.public_key()))
        jwks.start()
        self.addCleanup(jwks.stop)
        return records[("sources", grant)], records[("sources", source)]

    def test_host_reads_authoritative_inventory_and_suppresses_revoked_preview(self):
        grant, binding = self.cosmos_routes()
        token = self.token()
        self.assertEqual(self.request(token), ("200 OK", {"source": "guide", "status": "ready"}))
        status, answer = self.post_question(token)
        self.assertEqual(status, "200 OK")
        claim, = answer["claims"]
        self.assertEqual(claim["quote"], self.chunk.text)
        path = claim["citation_url"]
        self.assertEqual(self.request(token, PATH_INFO=path)[1],
                         {"text": self.chunk.text, "locator": {"page": 63}, "version": "v1"})
        binding["status"] = "revoked"
        self.assertEqual(self.request(token, PATH_INFO=path)[0], "404 Not Found")
        self.assertEqual(len(self.reads), 1)
        binding["status"] = "ready"

        def revoke_while_reading(target):
            grant["policies"].clear()
            return self.chunk.text.encode()

        self.blob.read = revoke_while_reading
        self.assertEqual(self.request(token, PATH_INFO=path), ("404 Not Found", {"error": "source_not_found"}))

    def test_host_combines_fresh_version_authorization_without_caching(self):
        actual_document_app = protected_api.document_app
        def baseline(*args, **kwargs):
            kwargs["combined_version_authorize"] = None
            return actual_document_app(*args, **kwargs)
        with patch.object(protected_api, "document_app", side_effect=baseline):
            self.cosmos_routes()
        expected = self.post_question(self.token())
        baseline_reads = list(self.cosmos_reads)
        self.assertEqual(expected[0], "200 OK")
        self.assertTrue(expected[1]["claims"])

        grant, _ = self.cosmos_routes()
        self.assertEqual(self.post_question(self.token()), expected)
        reduced_reads = list(self.cosmos_reads)
        self.assertEqual(reduced_reads.count("publication"), baseline_reads.count("publication"))
        self.assertLess(reduced_reads.count("sources"), baseline_reads.count("sources"))
        # The reduction must be ONLY duplicate grant/binding reads, not
        # skipping publication snapshots or all current authorization reads.
        self.assertGreater(reduced_reads.count("sources"), 2)

        original = self.models.choose_quotes
        def revoke_during_generation(**kwargs):
            answer = original(**kwargs)
            grant["policies"].clear()
            return answer
        self.models.choose_quotes = revoke_during_generation
        self.assertEqual(self.post_question(self.token()), ("404 Not Found", {"error": "source_not_found"}))
        self.assertEqual(self.request(self.token(), PATH_INFO=expected[1]["claims"][0]["citation_url"])[0],
                         "404 Not Found")

    def test_combined_authorizer_keeps_all_rerank_scope_rechecks(self):
        ranker = Reranker(RerankConfig("synthetic-v1"), lambda pairs, **_: [1.0] * len(pairs),
                          lambda *_: None)
        actual_document_app = protected_api.document_app
        def baseline(*args, **kwargs):
            kwargs["combined_version_authorize"] = None
            return actual_document_app(*args, **kwargs)
        with patch.object(protected_api, "document_app", side_effect=baseline):
            self.cosmos_routes(reranker=ranker)
        expected = self.post_question(self.token())
        baseline = list(self.cosmos_reads)
        grant, _ = self.cosmos_routes(reranker=ranker)
        self.assertEqual(self.post_question(self.token()), expected)
        reduced = list(self.cosmos_reads)
        self.assertTrue(expected[1]["claims"])
        self.assertEqual(reduced.count("publication"), baseline.count("publication"))
        self.assertLess(reduced.count("sources"), baseline.count("sources"))

        def revoke_during_scoring(pairs, **_):
            grant["policies"].clear()
            return [1.0] * len(pairs)
        ranker = Reranker(RerankConfig("synthetic-v1"), revoke_during_scoring, lambda *_: None)
        grant, _ = self.cosmos_routes(reranker=ranker)
        self.assertEqual(self.post_question(self.token()), ("404 Not Found", {"error": "source_not_found"}))
        self.assertNotIn("X-Foundry-Query-Trace", self.headers)
        self.assertEqual(self.calls, ["search"])

    def test_combined_authorizer_drops_binding_and_active_version_changes(self):
        def change_policy_during_scoring(pairs, **_):
            binding["policy"] = "new-policy"
            grant["policies"] = ["new-policy"]
            return [1.0] * len(pairs)
        ranker = Reranker(RerankConfig("synthetic-v1"), change_policy_during_scoring, lambda *_: None)
        grant, binding = self.cosmos_routes(reranker=ranker)
        self.assertEqual(self.post_question(self.token()), ("200 OK", {"abstained": True, "claims": []}))
        self.assertEqual(self.calls, ["search"])
        self.assertEqual(self.request(self.token(), PATH_INFO=self.base+"/citations/"+self.chunk.key)[0],
                         "404 Not Found")

        self.cosmos_routes()
        original = self.models.choose_quotes
        def replace_active_version_during_generation(**kwargs):
            old_result = original(**kwargs)
            publication = self.cosmos_records[("publication", digest(self.tenant, "guide"))]
            changed = SourceVersion(self.tenant, "guide", "v2", "reader", Modality.PDF)
            new_chunk = Chunk(Citation(changed, page=63), 0, "new document", "fixture", "v1")
            publication["active"]["source"]["version"] = "v2"
            publication["active"]["manifestIds"] = [new_chunk.key]
            publication["active"]["previews"] = {}
            return old_result
        self.models.choose_quotes = replace_active_version_during_generation
        self.assertEqual(self.post_question(self.token()), ("200 OK", {"abstained": True, "claims": []}))
        self.assertEqual(self.request(self.token(), PATH_INFO=self.base+"/citations/"+self.chunk.key)[0],
                         "404 Not Found")

    def test_queued_source_becomes_ready_only_from_authoritative_publication(self):
        _, binding = self.cosmos_routes()
        binding["status"] = "queued"
        self.assertEqual(self.request(self.token()), ("200 OK", {"source": "guide", "status": "ready"}))
        binding["status"] = "failed"
        self.assertEqual(self.request(self.token()), ("200 OK", {"source": "guide", "status": "failed"}))

    def test_host_denies_wrong_binding_policy_or_reader_before_disclosing_evidence(self):
        grant, binding = self.cosmos_routes()
        token = self.token()
        denied = ("404 Not Found", {"error": "source_not_found"})
        self.assertEqual(self.post_question(self.token(oid=self.outsider, groups=["reader"])), denied)
        self.assertEqual(self.request(token, PATH_INFO=self.base.replace("manuals", "other") + "/status"), denied)
        for field, wrong in (("tenant", self.outsider), ("source", "other"), ("policy", "private"),
                             ("collection", "other"), ("status", "deleted")):
            previous, binding[field] = binding[field], wrong
            self.assertEqual(self.post_question(token), denied)
            binding[field] = previous
        self.assertNotIn("publication", self.cosmos_reads)
        self.assertFalse(self.calls)
        binding["policy"] = "new"
        grant["policies"] = ["new"]
        self.assertEqual(self.post_question(token), ("200 OK", {"abstained": True, "claims": []}))
        self.assertEqual(self.request(token, PATH_INFO=self.base + "/citations/" + self.chunk.key), denied)
        self.assertFalse(self.reads)

    def test_host_returns_redacted_unavailable_for_unverifiable_inventory(self):
        _, binding = self.cosmos_routes()
        binding["sourceKey"] = "invalid"
        expected = ("503 Service Unavailable", {"error": "source_unavailable"})
        self.assertEqual(self.request(self.token()), expected)
        self.assertEqual(self.post_question(self.token()), expected)
        self.assertFalse(self.calls)
