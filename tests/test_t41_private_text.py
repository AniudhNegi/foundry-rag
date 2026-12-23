"""Synthetic tests for the opt-in hosted text path; no Azure calls."""
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.blob_ingress import Enrollment, source_id, upload_routes
from foundry_rag.browser_flow import browser_flow
from foundry_rag.contracts import Modality
from foundry_rag.durable_pdf_worker import queue_refs
from foundry_rag.private_formats import AUDIO, DEFAULT, IMAGE, VIDEO, admitted, from_name, image_configuration, speech_configuration, video_configuration, text_lines
from foundry_rag.audio_ingestion import wave_bytes
from test_image_ingestion import png

PROFILE = frozenset({"pdf", "txt"})
TENANT = "11111111-1111-1111-1111-111111111111"
ENTRY = Enrollment(TENANT, "manuals", "manuals/", "reader")


class PrivateTextTests(TestCase):
    def test_current_release_rejects_video_before_reading_body_or_accessing_storage(self):
        profile = admitted({"FOUNDRY_T41_PRIVATE_BLOB_FORMATS": "pdf,txt,wav,png"})
        tokens = Mock()
        tokens.authenticate.return_value.tenant_id = TENANT
        access = Mock()
        access.can_upload.return_value = True
        storage, stream = Mock(), Mock()
        app = browser_flow(upload_routes(None, tokens, access, storage, (ENTRY,),
                                         private_pdf=True, private_formats=profile),
                           private_formats=profile)
        start = Mock()
        page = b"".join(app({"PATH_INFO": "/", "REQUEST_METHOD": "GET"}, start))
        self.assertIn(b'data-formats="pdf,txt,wav,png"', page)
        self.assertNotIn(b"video/mp4", page)
        event = {"PATH_INFO": "/v1/collections/manuals/uploads", "REQUEST_METHOD": "POST",
                 "CONTENT_TYPE": "Video/MP4; charset=binary", "CONTENT_LENGTH": "50",
                 "wsgi.input": stream}
        result = b"".join(app(event, start))
        self.assertEqual(start.call_args.args[0], "415 Unsupported Media Type")
        self.assertEqual(json.loads(result), {"error_code": "unsupported_video"})
        stream.read.assert_not_called()
        self.assertEqual(storage.mock_calls, [])
        access.can_upload.return_value = False
        app(event, start)
        self.assertEqual(start.call_args.args[0], "403 Forbidden")
        stream.read.assert_not_called()
        self.assertEqual(storage.mock_calls, [])

    def test_profile_is_explicit_and_rejects_unimplemented_types(self):
        self.assertEqual(admitted({}), DEFAULT)
        self.assertEqual(admitted({"FOUNDRY_T41_PRIVATE_BLOB_FORMATS": "pdf,txt"}), PROFILE)
        self.assertEqual(admitted({"FOUNDRY_T41_PRIVATE_BLOB_FORMATS": "pdf,txt,wav"}), AUDIO)
        for invalid in ("txt", "pdf,wav", "pdf,png", "pdf,mp4", "pdf,txt,txt", ""):
            with self.assertRaises(ValueError):
                admitted({"FOUNDRY_T41_PRIVATE_BLOB_FORMATS": invalid})
        name = ENTRY.prefix + "a" * 32 + ".txt"
        self.assertIsNone(from_name(name, DEFAULT, prefix=ENTRY.prefix))
        self.assertIs(from_name(name, PROFILE, prefix=ENTRY.prefix), Modality.TEXT)
        self.assertIsNone(from_name(name, PROFILE, prefix="outside/"))
        self.assertIsNone(from_name(ENTRY.prefix + "../" + "a" * 32 + ".txt", PROFILE))
        self.assertEqual(text_lines(b"\xef\xbb\xbfFirst\r\nSecond\rThird\n"), ["First", "Second", "Third", ""])
        for raw in (b"\xff", b"\x00bad", b"   ", b"x" * (2 * 1024 * 1024 + 1)):
            with self.assertRaises(ValueError):
                text_lines(raw)

    def test_audio_worker_requires_explicit_pinned_speech_configuration(self):
        self.assertIsNone(speech_configuration({}))
        profile = {"FOUNDRY_T41_PRIVATE_BLOB_FORMATS": "pdf,txt,wav"}
        with self.assertRaises(ValueError):
            speech_configuration(profile)
        safe = {**profile, "FOUNDRY_SPEECH_ENDPOINT": "https://fixture.cognitiveservices.azure.com",
                "FOUNDRY_SPEECH_PROVIDER_VERSION": "speech-2025-10-15", "FOUNDRY_SPEECH_LOCALE": "en-US"}
        self.assertEqual(speech_configuration(safe), (safe["FOUNDRY_SPEECH_ENDPOINT"], "speech-2025-10-15", "en-US"))
        for endpoint in ("https://untrusted.example.com", "http://fixture.cognitiveservices.azure.com"):
            with self.assertRaises(ValueError):
                speech_configuration({**safe, "FOUNDRY_SPEECH_ENDPOINT": endpoint})

    def test_image_worker_requires_pinned_ocr_and_vision(self):
        profile = {"FOUNDRY_T41_PRIVATE_BLOB_FORMATS": "pdf,txt,wav,png"}
        self.assertEqual(admitted(profile), IMAGE)
        with self.assertRaises(ValueError):
            image_configuration(profile)
        safe = {**profile, "FOUNDRY_OCR_ENDPOINT": "https://fixture.cognitiveservices.azure.com",
                "FOUNDRY_VISION_DEPLOYMENT": "test-vision", "FOUNDRY_VISION_PROVIDER_VERSION": "fixture-v1"}
        self.assertEqual(image_configuration(safe), (safe["FOUNDRY_OCR_ENDPOINT"], "test-vision", "fixture-v1"))

    def test_video_worker_requires_exact_provider_account(self):
        from test_t41_video_indexer import RESOURCE, ACCOUNT
        profile = {"FOUNDRY_T41_PRIVATE_BLOB_FORMATS": "pdf,txt,wav,png,mp4"}
        self.assertEqual(admitted(profile), VIDEO)
        with self.assertRaises(ValueError):
            video_configuration(profile)
        safe = {**profile, "FOUNDRY_VIDEO_INDEXER_RESOURCE_ID": RESOURCE,
                "FOUNDRY_VIDEO_INDEXER_ACCOUNT_ID": ACCOUNT, "FOUNDRY_VIDEO_INDEXER_LOCATION": "uksouth",
                "FOUNDRY_VIDEO_INDEXER_PROVIDER_VERSION": "arm-2025-04-01"}
        self.assertEqual(video_configuration(safe), (RESOURCE, ACCOUNT, "uksouth", "arm-2025-04-01"))
        with self.assertRaises(ValueError):
            video_configuration({**safe, "FOUNDRY_VIDEO_INDEXER_PROVIDER_VERSION": "arm-2024-04-01"})

    def test_private_upload_default_denial_and_double_authorization_create_only(self):
        writes, permissions = [], []
        allow = [True]
        tokens = SimpleNamespace(authenticate=lambda _: SimpleNamespace(tenant_id=TENANT))

        def can_upload(*_):
            permissions.append(1)
            return allow[0]

        def client(container, name):
            return SimpleNamespace(upload_blob=lambda body, **kwargs: writes.append((container, name, body, kwargs)))

        service = SimpleNamespace(account_name="fixture", get_blob_client=client)
        access = SimpleNamespace(can_upload=can_upload)

        def call(formats, raw, media="text/plain", length=None):
            app = upload_routes(None, tokens, access, service, (ENTRY,), private_pdf=True, private_formats=formats)
            env = {"PATH_INFO": "/v1/collections/manuals/uploads", "REQUEST_METHOD": "POST",
                   "CONTENT_TYPE": media, "CONTENT_LENGTH": str(len(raw) if length is None else length),
                   "wsgi.input": BytesIO(raw)}
            code = []
            body = b"".join(app(env, lambda status, _: code.append(status)))
            return code[0], json.loads(body)

        self.assertEqual(call(DEFAULT, b"text")[0], "415 Unsupported Media Type")
        self.assertEqual(call(PROFILE, b"\xff")[0], "400 Bad Request")
        self.assertEqual(call(PROFILE, b"text", length=2 * 1024 * 1024 + 1)[0], "413 Content Too Large")
        self.assertEqual(call(PROFILE, b"text", media="audio/wav")[0], "415 Unsupported Media Type")
        allow[0] = False
        self.assertEqual(call(PROFILE, b"text")[0], "403 Forbidden")
        self.assertEqual(writes, [])
        allow[0] = True
        permissions.clear()
        status, body = call(PROFILE, b"One\nTwo")
        self.assertEqual(status, "201 Created")
        self.assertEqual(len(permissions), 2)
        container, name, raw, options = writes[0]
        self.assertEqual((container, raw, options), ("inputs", b"One\nTwo", {"overwrite": False}))
        self.assertEqual(body, {"source": source_id(service.account_name, name)})
        self.assertRegex(name, r"^manuals/[a-f0-9]{32}\.txt$")
        app = browser_flow(lambda *_: [], private_formats=PROFILE)
        page = b"".join(app({"PATH_INFO": "/", "REQUEST_METHOD": "GET"}, lambda *_: None))
        self.assertIn(b'data-formats="pdf,txt"', page)
        self.assertEqual(call(PROFILE, wave_bytes(b"\x01\x00" * 160), media="audio/wav")[0], "415 Unsupported Media Type")
        self.assertEqual(call(AUDIO, b"not PCM", media="audio/wav")[0], "400 Bad Request")
        status, result = call(AUDIO, wave_bytes(b"\x01\x00" * 160), media="audio/wav")
        self.assertEqual(status, "201 Created")
        self.assertRegex(writes[-1][1], r"^manuals/[a-f0-9]{32}\.wav$")
        self.assertEqual(result, {"source": source_id(service.account_name, writes[-1][1])})
        self.assertEqual(call(AUDIO, png(), media="image/png")[0], "415 Unsupported Media Type")
        self.assertEqual(call(IMAGE, b"not PNG", media="image/png")[0], "400 Bad Request")
        status, result = call(IMAGE, png(), media="image/png")
        self.assertEqual(status, "201 Created")
        self.assertRegex(writes[-1][1], r"^manuals/[a-f0-9]{32}\.png$")
        self.assertEqual(result, {"source": source_id(service.account_name, writes[-1][1])})
        fixture_mp4 = b"\0\0\0\x18ftypmp42synthetic"
        self.assertEqual(call(IMAGE, fixture_mp4, media="video/mp4")[0], "415 Unsupported Media Type")
        self.assertEqual(call(VIDEO, b"not MP4", media="video/mp4")[0], "400 Bad Request")
        status, result = call(VIDEO, fixture_mp4, media="video/mp4")
        self.assertEqual(status, "201 Created")
        self.assertRegex(writes[-1][1], r"^manuals/[a-f0-9]{32}\.mp4$")
        self.assertEqual(result, {"source": source_id(service.account_name, writes[-1][1])})

    def test_queue_only_dispatches_admitted_opaque_name_and_exact_version(self):
        name = ENTRY.prefix + "a" * 32 + ".txt"
        base = "https://fixture.blob.core.windows.net/inputs"
        container = SimpleNamespace(url=base, list_blobs=lambda **_: [
            SimpleNamespace(name=name, etag='"other"', version_id="v2"),
            SimpleNamespace(name=name, etag='"old"', version_id="v1"),
        ])
        blobs = SimpleNamespace(account_name="fixture", get_container_client=lambda _: container)
        records = {}
        store = SimpleNamespace(create=lambda coll, row: records.setdefault((coll, row["id"]), row))
        delivery = json.dumps({"eventType": "Microsoft.Storage.BlobCreated",
                               "subject": "/blobServices/default/containers/inputs/blobs/" + name,
                               "data": {"url": base + "/" + name, "eTag": "old"}}).encode()
        opts = {"blobs": blobs, "entries": (ENTRY,), "store": store, "pipeline": "v1"}
        self.assertEqual(queue_refs(delivery, **opts), ())
        ref, = queue_refs(delivery, **opts, private_formats=PROFILE)
        self.assertEqual(queue_refs(delivery, **opts, private_formats=PROFILE), (ref,))
        self.assertEqual(records[("jobs", ref.job_id)]["version"], "v1")
        self.assertEqual(records[("jobs", ref.job_id)]["source"], source_id("fixture", name))
