"""Generated-only T41 relay tests; never connect to Azure."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from foundry_rag.audio_ingestion import wave_bytes
from foundry_rag.t40_smoke import make_pdf
from foundry_rag.t41_smoke import app, load_fixtures, load_recovery, _FILES, _COLLECTION
from test_image_ingestion import png
from test_pdf_checkpoints import fixture as recovery_fixture

TENANT = "11111111-1111-1111-1111-111111111111"
CLIENT = "22222222-2222-2222-2222-222222222222"
AUDIENCE = "33333333-3333-3333-3333-333333333333"
TOKEN = "Bearer fixture.header.signature"


def fixtures():
    return {"document.pdf": make_pdf("Synthetic PDF evidence."), "note.txt": b"note 42",
            "audio.wav": wave_bytes(b"\x01\x00" * 320), "image.png": png(),
            "video.mp4": b"\0\0\0\x18ftypmp42synthetic"}


class Response:
    def __init__(self, status, data, mime="application/json"):
        self.status, self.data, self.mime = status, data, mime
    def read(self, n):
        return self.data[:n]
    def getheader(self, name):
        return self.mime if name.lower() == "content-type" else None


class RelayTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = fixtures()
        self.calls = []
        self.now = datetime.now(timezone.utc)
        self.cutoff = self.now + timedelta(seconds=60)
        self.response = None

    def connection(self):
        owner = self
        class Conn:
            def request(self, method, path, body, headers):
                owner.calls.append((method, path, body))
                self.result = owner.response or Response(201, json.dumps({"source": sha256(body).hexdigest()}).encode())
            def getresponse(self):
                if isinstance(self.result, Exception):
                    raise self.result
                return self.result
            def close(self):
                pass
        return Conn()

    def make(self, **kwargs):
        return app(TENANT, CLIENT, AUDIENCE, self.connection, fixtures=self.data, cutoff=self.cutoff,
                   receipts=self.root, clock=lambda: self.now, **kwargs)

    def call(self, relay, path, method="GET", body=b"", mime="application/json", token=TOKEN, host="localhost:8765"):
        env = {"HTTP_HOST": host, "PATH_INFO": path, "REQUEST_METHOD": method, "CONTENT_TYPE": mime,
               "CONTENT_LENGTH": str(len(body)), "HTTP_AUTHORIZATION": token, "wsgi.input": BytesIO(body)}
        status = []
        out = b"".join(relay(env, lambda code, headers: status.append((code, dict(headers)))))
        return status[0], out

    def upload(self, relay, name, body=None):
        return self.call(relay, _COLLECTION + "/uploads", "POST", self.data[name] if body is None else body, _FILES[name][1])

    def test_manifest_pin_and_fixture_tampering(self):
        entries = []
        for filename, data in self.data.items():
            (self.root / filename).write_bytes(data)
            entries.append({"file": filename, "format": _FILES[filename][0], "size": len(data), "sha256": sha256(data).hexdigest()})
        raw = json.dumps({"purpose": "t41-generated-only", "files": entries}).encode()
        (self.root / "manifest.json").write_bytes(raw)
        pin = sha256(raw).hexdigest()
        self.assertEqual(load_fixtures(self.root, pin), self.data)
        with self.assertRaises(ValueError):
            load_fixtures(self.root, "a" * 64)
        (self.root / "note.txt").write_bytes(b"other42")
        with self.assertRaises(ValueError):
            load_fixtures(self.root, pin)

    def test_all_five_exact_uploads_once_and_source_scoped(self):
        relay = self.make()
        self.assertEqual(self.upload(relay, "note.txt", b"other")[0][0], "403 Forbidden")
        self.assertEqual(self.call(relay, _COLLECTION + "/sources/" + "f" * 64 + "/status")[0][0], "404 Not Found")
        self.assertEqual(self.call(relay, "/fixtures/note.txt", host="untrusted.invalid")[0][0], "403 Forbidden")
        self.assertEqual(len(self.calls), 0)
        for name, body in self.data.items():
            code, result = self.upload(relay, name)
            self.assertEqual(code[0], "201 Created")
            self.assertEqual(json.loads(result)["source"], sha256(body).hexdigest())
            self.assertEqual(self.upload(self.make(), name)[0][0], "409 Conflict")
        self.assertEqual(len(self.calls), 5)
        page = self.call(relay, "/")[1]
        self.assertIn(b'data-formats="pdf,txt,wav,png,mp4"', page)
        self.assertNotIn(b'type="file"', page)
        self.now = self.cutoff
        self.assertEqual(self.call(relay, _COLLECTION + "/sources/" + sha256(self.data["note.txt"]).hexdigest() + "/status")[0][0], "409 Conflict")

    def test_concurrent_and_ambiguous_upload_never_repeats(self):
        relay = self.make()
        with ThreadPoolExecutor(8) as pool:
            codes = list(pool.map(lambda _: self.upload(relay, "image.png")[0][0], range(8)))
        self.assertEqual(codes.count("201 Created"), 1)
        self.assertEqual(codes.count("409 Conflict"), 7)
        self.response = OSError("lost response")
        self.assertEqual(self.upload(relay, "video.mp4")[0][0], "502 Bad Gateway")
        self.assertEqual(self.upload(self.make(), "video.mp4")[0][0], "409 Conflict")
        self.assertEqual(len(self.calls), 2)

    def test_recovery_requires_exact_hash_and_generated_17_pages(self):
        key = recovery_fixture(self.root / "recovery.pdf")
        path = self.root / (key + ".pdf")
        raw = path.read_bytes()
        self.assertEqual(load_recovery(path, key), raw)
        with self.assertRaises(ValueError):
            load_recovery(path, "f" * 64)
        different = recovery_fixture(self.root / "short.pdf", count=16)
        with self.assertRaises(ValueError):
            load_recovery(self.root / (different + ".pdf"), different)
        link = self.root / "link.pdf"
        link.symlink_to(path)
        with self.assertRaises(ValueError):
            load_recovery(link, key)
        with self.assertRaises(ValueError):
            self.make(recovery=self.data["document.pdf"])

    def test_recovery_upload_is_opt_in_and_deduplicated_across_restarts(self):
        key = recovery_fixture(self.root / "recovery.pdf")
        raw = load_recovery(self.root / (key + ".pdf"), key)
        default = self.make()
        self.assertNotIn(b"recovery.pdf", self.call(default, "/")[1])
        self.assertEqual(self.call(default, "/fixtures/recovery.pdf")[0][0], "404 Not Found")
        path = _COLLECTION + "/uploads"
        self.assertEqual(self.call(default, path, "POST", raw, "application/pdf")[0][0], "403 Forbidden")
        relay = self.make(recovery=raw)
        self.assertIn(b"recovery.pdf", self.call(relay, "/")[1])
        self.assertEqual(self.call(relay, "/fixtures/recovery.pdf")[1], raw)
        self.assertEqual(self.call(relay, path, "POST", raw + b"x", "application/pdf")[0][0], "403 Forbidden")
        self.assertEqual(self.call(relay, path, "POST", raw, "application/pdf")[0][0], "201 Created")
        self.assertEqual(self.call(self.make(recovery=raw), path, "POST", raw, "application/pdf")[0][0], "409 Conflict")
        self.assertEqual(len(self.calls), 1)
        self.response = Response(200, b'{"status":"queued"}')
        status_path = _COLLECTION + "/sources/" + key + "/status"
        self.assertEqual(self.call(relay, status_path)[0][0], "200 OK")
        self.assertEqual(self.call(default, status_path)[0][0], "404 Not Found")

    def test_playable_audio_only_from_accepted_source(self):
        relay = self.make()
        self.upload(relay, "audio.wav")
        sid = sha256(self.data["audio.wav"]).hexdigest()
        self.response = Response(200, self.data["audio.wav"], "audio/wav")
        path = _COLLECTION + "/sources/" + sid + "/citations/" + "a" * 64 + "/media"
        code, raw = self.call(relay, path)
        self.assertEqual(code[1]["Content-Type"], "audio/wav")
        self.assertEqual(raw, self.data["audio.wav"])
        self.response = Response(200, b"bad", "audio/wav")
        self.assertEqual(self.call(relay, path)[0][0], "502 Bad Gateway")

    def test_git_selection_and_replay_are_exact_individually_scoped(self):
        config = {"installation": 12, "repository": 34, "branch": "main", "policy": "synthetic-t22",
                  "commit": "a" * 40, "source_id": "b" * 64}
        sid = sha256(self.data["note.txt"]).hexdigest()
        replay = {"source_id": sid, "job_id": "c" * 64, "generation": 0}
        relay = self.make(github=config, replay=replay)
        self.upload(relay, "note.txt")
        path = _COLLECTION + "/sources/github"
        body = {k: config[k] for k in ("installation", "repository", "branch", "policy")}
        self.assertEqual(self.call(relay, path, "POST", json.dumps({**body, "repository": 35}).encode())[0][0], "403 Forbidden")
        self.response = Response(202, json.dumps({"job_id": "d" * 64, "pinned_sha": config["commit"]}).encode())
        self.assertEqual(self.call(relay, path, "POST", json.dumps(body).encode())[0][0], "202 Accepted")
        self.assertEqual(self.call(relay, path, "POST", json.dumps(body).encode())[0][0], "409 Conflict")
        replay_path = _COLLECTION + "/sources/" + sid + "/failures/" + replay["job_id"] + "/replay"
        self.assertEqual(self.call(relay, replay_path, "POST", b'{"generation":1}')[0][0], "403 Forbidden")
        self.response = Response(202, b'{}')
        self.assertEqual(self.call(relay, replay_path, "POST", b'{"generation":0}')[0][0], "202 Accepted")
        self.assertEqual(self.call(relay, replay_path, "POST", b'{"generation":0}')[0][0], "409 Conflict")

    def test_five_release_relay_refuses_video_manifest_and_upload_without_upstream_calls(self):
        entries = []
        for filename, raw in self.data.items():
            if filename == "video.mp4":
                continue
            (self.root / filename).write_bytes(raw)
            entries.append({"file": filename, "format": _FILES[filename][0], "size": len(raw), "sha256": sha256(raw).hexdigest()})
        body = json.dumps({"purpose":"t41-generated-five-modalities", "files":entries}).encode()
        (self.root/"manifest.json").write_bytes(body)
        pin = sha256(body).hexdigest()
        selected = load_fixtures(self.root, pin, video_parked=True)
        self.assertEqual(set(selected), set(self.data)-{"video.mp4"})
        with self.assertRaises(ValueError): load_fixtures(self.root, pin)
        relay = app(TENANT, CLIENT, AUDIENCE, self.connection, fixtures=selected, cutoff=self.cutoff,
                    receipts=self.root, clock=lambda: self.now, video_parked=True)
        self.assertIn(b'data-formats="pdf,txt,wav,png"', self.call(relay, "/")[1])
        self.assertNotIn(b'video.mp4', self.call(relay, "/")[1])
        self.assertNotIn(b'video\\.mp4', self.call(relay, "/assets/foundry-flow.js")[1])
        self.assertEqual(self.upload(relay, "video.mp4")[0][0], "403 Forbidden")
        self.assertEqual(self.call(relay, "/fixtures/video.mp4")[0][0], "404 Not Found")
        self.assertEqual(self.calls, [])
