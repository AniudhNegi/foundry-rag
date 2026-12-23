"""T41 local cross-modality rehearsal; provider transports are synthetic, never Azure."""
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from hashlib import md5
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest import TestCase

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from foundry_rag.audio_ingestion import audio_clip, wave_bytes
from foundry_rag.azure_blob import AzureBlob
from foundry_rag.azure_blob_writer import AzureBlobWriter
from foundry_rag.azure_search import AzureSearch, SearchConfig
from foundry_rag.azure_search_publication import AzureSearchPublisher
from foundry_rag.contracts import Chunk, Citation, Modality, SourceVersion, digest
from foundry_rag.cosmos_publication import CosmosPublicationCatalog
from foundry_rag.document_flow import ingest_document
from foundry_rag.entra_api import EntraAccessTokens, document_app
from foundry_rag.operations import observe_with
from test_cosmos_publication import FakeCosmos
from test_t41_verify_smoke import preview_trace, successful_tree


TENANT = "11111111-1111-1111-1111-111111111111"
AUDIENCE = "22222222-2222-2222-2222-222222222222"
CLIENT = "33333333-3333-3333-3333-333333333333"
OWNER = "44444444-4444-4444-4444-444444444444"
OUTSIDER = "55555555-5555-5555-5555-555555555555"
BLOB_VERSION = "2026-12-22T12:00:00.0000000Z"


def fixtures():
    """Explicit extraction-level fixtures; not a replacement for actual media ingestion."""
    for modality, fields in (
        (Modality.PDF, {"page": 2}),
        (Modality.TEXT, {"line_start": 3, "line_end": 4}),
        (Modality.CODE, {"path": "src/generated.py", "commit": "a" * 40,
                         "line_start": 5, "line_end": 6}),
        (Modality.IMAGE, {"box": (.1, .2, .4, .5), "image_width": 1000,
                          "image_height": 600, "image_provenance": "ocr"}),
        (Modality.AUDIO, {"start_ms": 250, "end_ms": 750}),
        (Modality.VIDEO, {"start_ms": 1000, "end_ms": 2000,
                          "video_track": "ocr", "frame_ms": 1500}),
    ):
        source = SourceVersion(TENANT, f"t41-{modality.value}",
                               "a" * 40 if modality is Modality.CODE else "v1", "reader", modality)
        citation = Citation(source, **fields)
        chunk = Chunk(citation, 0, f"Fixture {modality.value} value is 42.", "fixture-e", "fixture-c")
        yield source, chunk, json.loads(json.dumps(fields))


class T41MultimodalTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.tokens = EntraAccessTokens(TENANT, AUDIENCE, (CLIENT,), select_key=lambda _: cls.key.public_key())

    def token(self, caller=OWNER):
        now = datetime.now(timezone.utc)
        claims = {"iss": self.tokens.issuer, "aud": AUDIENCE, "azp": CLIENT, "tid": TENANT,
                  "oid": caller, "ver": "2.0", "scp": "Sources.Read",
                  "nbf": now - timedelta(minutes=1), "iat": now - timedelta(minutes=1),
                  "exp": now + timedelta(minutes=5)}
        return "Bearer " + jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "synthetic"})

    def test_six_modalities_publish_answer_preview_and_revoke_with_traces(self):
        cases = []
        for source, chunk, fields in fixtures():
            with self.subTest(modality=source.modality.value):
                cases.append(self.exercise(source, chunk, fields))
        self.assertEqual(len(cases), 6)
        if shutil.which("node"):
            import foundry_rag.browser_flow as flow
            subprocess.run(["node", str(Path(__file__).with_name("t41_multimodal_browser.cjs")),
                            str(Path(flow.__file__).with_name("foundry_flow.js"))],
                           input=json.dumps(cases), text=True, check=True, timeout=10)
        else:
            self.skipTest("Node is required for the six-modality browser script replay")
        self.t41_evidence = [{"modality": c["modality"], "expected_source_version": c["answer"]["claims"][0]["version"],
                              "observed_outcome": "published_answered_previewed_revoked_browser_replayed",
                              "traces": c["traces"]} for c in cases]

    def exercise(self, source, chunk, fields):
        catalog = CosmosPublicationCatalog("https://example.documents.azure.com", TENANT, source.source_id,
                                            lambda: "fixture", request=FakeCosmos().request)
        blobs, rows, traces, model_calls = {}, {}, [], []
        enabled = {"read": True}
        endpoint = "https://demostorage.blob.core.windows.net"
        raw_audio = wave_bytes(b"\x01\x00" * 16_000)

        def put(url, headers, data):
            self.assertEqual(headers["If-None-Match"], "*")
            self.assertNotIn(url, blobs)
            blobs[url] = data
            return 201, {"Content-MD5": b64encode(md5(data, usedforsecurity=False).digest()).decode(),
                         "ETag": '"fixture"', "x-ms-version-id": BLOB_VERSION}

        def get(url, headers, length):
            self.assertEqual(headers["If-Match"], '"fixture"')
            self.assertIn("versionid=", url)
            data = blobs[url.split("?", 1)[0]]
            self.assertEqual(length, len(data))
            return 206, {"Content-Range": f"bytes 0-{length - 1}/{length}", "ETag": '"fixture"'}, data

        def search_transport(url, body, token, timeout):
            if "/search.index?" in url:
                self.assertEqual(token, "write")
                row, = body["value"]
                rows[row["id"]] = row
                return {"value": [{"key": row["id"], "status": True, "statusCode": 201}]}
            self.assertIn(f"source_key eq '{source.key}'", body["filter"])
            if token == "read":
                self.assertIn(f"tenant_id eq '{TENANT}'", body["filter"])
                self.assertIn("access_policy_id eq 'reader'", body["filter"])
            return {"value": list(rows.values())}

        writer = AzureBlobWriter(endpoint, "derived", lambda: "write", put=put)
        blob = AzureBlob(endpoint, frozenset({"derived"}), lambda: "read", get=get)
        config = SearchConfig("https://fixture.search.windows.net", "chunks-dev", 2, "fixture-model")
        search_writer = AzureSearchPublisher(config, lambda: "write", post_json=search_transport)
        search = AzureSearch(config, lambda: "read", post_json=search_transport)

        def quotes(*, evidence, **kwargs):
            model_calls.append(evidence)
            item, = evidence
            self.assertEqual(item["evidence_id"], chunk.key)
            return [{"evidence_id": chunk.key, "quote": chunk.text}]

        models = SimpleNamespace(config=config, embed=lambda parts: [[.1, .2] for _ in parts], choose_quotes=quotes)
        app = document_app(self.tokens, allowed=lambda principal, *_: principal.object_id == OWNER and enabled["read"],
                           load_status=lambda *_: "ready", open_catalog=lambda *_: catalog,
                           can_read=lambda *_: enabled["read"], search=search, blob=blob, models=models,
                           reranker=SimpleNamespace(rank=lambda _, chunks, __: [SimpleNamespace(chunk=c) for c in chunks]),
                           trace_receipts=True)
        base = f"/v1/collections/fixtures/sources/{source.source_id}"

        def request(path, data=None, caller=OWNER):
            payload = json.dumps(data).encode() if data is not None else b""
            response = []
            env = {"PATH_INFO": path, "REQUEST_METHOD": "POST" if data is not None else "GET",
                   "HTTP_AUTHORIZATION": self.token(caller), "CONTENT_TYPE": "application/json",
                   "CONTENT_LENGTH": str(len(payload)), "wsgi.input": BytesIO(payload)}
            out = b"".join(app(env, lambda status, headers: response.append((status, dict(headers)))))
            return response[0], out

        with observe_with(traces.append):
            self.assertEqual(ingest_document(source, [chunk], catalog=catalog, blob_writer=writer,
                                             search_writer=search_writer, embed=models.embed, expected_revision=None,
                                             audio_preview=(lambda c: audio_clip(raw_audio, c))
                                             if source.modality is Modality.AUDIO else None), {chunk.key})
            self.assertEqual(request(base + "/status")[0][0], "200 OK")
            status, payload = request(base + "/answer", {"question": "What is the fixture value?"})
            self.assertEqual(status[0], "200 OK")
            self.assertIsNotNone(successful_tree(traces, "query", digest("operator-query", TENANT, source.source_id),
                                                {"query", "retrieve", "embed", "rerank", "generate"},
                                                receipt=status[1]["X-Foundry-Query-Trace"]))
            self.assertIsNotNone(successful_tree(traces, "publish", source.key, {"publish", "embed", "index"}))
            claim, = json.loads(payload)["claims"]
            self.assertEqual((claim["quote"], claim["version"], claim["locator"]),
                             (chunk.text, source.version, fields))
            status, payload = request(claim["citation_url"])
            self.assertEqual(status[0], "200 OK")
            preview_span = traces[-1]
            self.assertEqual(preview_span["stage"], "preview")
            observation = dict(stream="local", method="GET", path=claim["citation_url"], status=200,
                               isolated_complete_slice=True, start_utc_ms=1, end_utc_ms=4, access_utc_ms=3)
            self.assertEqual(preview_trace([{**preview_span, "stream": "local", "observed_utc_ms": 2}],
                                           observation, claim["citation_url"]), preview_span["trace_id"])
            preview = json.loads(payload)
            self.assertEqual((preview["version"], preview["locator"]), (source.version, fields))
            audio = None
            if source.modality is Modality.AUDIO:
                status, audio = request(preview["media_url"])
                self.assertEqual(status[1]["Content-Type"], "audio/wav")
                self.assertEqual(audio, audio_clip(raw_audio, chunk.citation))
            else:
                self.assertEqual(preview["text"], chunk.text)
            self.assertEqual(request(claim["citation_url"], caller=OUTSIDER)[0][0], "404 Not Found")
            enabled["read"] = False
            self.assertEqual(request(base + "/answer", {"question": "value?"})[0][0], "404 Not Found")
            self.assertEqual(request(claim["citation_url"])[0][0], "404 Not Found")
            if source.modality is Modality.AUDIO:
                self.assertEqual(request(preview["media_url"])[0][0], "404 Not Found")
        self.assertEqual(len(model_calls), 1, "denied calls must not reach generation")
        self.assertTrue(any(row["stage"] == "publish" and row["version_key"] == source.key
                            and row["outcome"] == "ok" for row in traces))
        for stage in ("embed", "index", "query", "retrieve", "generate", "preview"):
            self.assertTrue(any(row["stage"] == stage and row["outcome"] == "ok" for row in traces), stage)
        self.assertTrue(all("trace_id" in row and "span_id" in row for row in traces))
        return {"modality": source.modality.value, "source": source.source_id,
                "answer": {"claims": [claim]}, "preview": preview,
                "audio": b64encode(audio).decode() if audio is not None else None,
                "traces": [{"trace_id": row["trace_id"], "stage": row["stage"],
                            "version_key": row["version_key"], "outcome": row["outcome"]} for row in traces]}
