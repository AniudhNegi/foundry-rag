"""Local ingress acceptance with Azurite and a transactionally unique Cosmos transport fixture."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import shutil
import socket
import sqlite3
import ssl
import subprocess
from tempfile import TemporaryDirectory
from time import time, sleep
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from azure.core.credentials import AccessToken
from azure.storage.blob import BlobServiceClient
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

from foundry_rag.blob_ingress import BlobDiscovery, CosmosIngressStore, enrollments, upload_routes
from foundry_rag.contracts import digest
from foundry_rag.cosmos_publication import CatalogError
from foundry_rag.entra_api import EntraAccessTokens
from foundry_rag.ingestion_worker import consume
from foundry_rag.source_access import CosmosSourceAccess


class LocalCosmos:
    def __init__(self, path):
        self.path = path
        self.fail_job = False
        self.execute("CREATE TABLE docs (container, partition, id, body, PRIMARY KEY(container, partition, id))")

    def execute(self, sql, args=()):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute(sql, args).fetchall()

    def request(self, method, url, headers, body):
        parts = url.split("/colls/")[1].split("/")
        container = parts[0]
        partition, = json.loads(headers["x-ms-documentdb-partitionkey"])
        if method == "GET":
            assert headers["x-ms-consistency-level"] == "Strong"
            rows = self.execute("SELECT body FROM docs WHERE container=? AND partition=? AND id=?",
                                (container, partition, parts[-1]))
            return (200, json.loads(rows[0][0])) if rows else (404, None)
        assert method == "POST" and parts[1:] == ["docs"]
        row = json.loads(body)
        assert partition == row["sourceKey"]
        if container == "jobs" and self.fail_job:
            self.fail_job = False
            raise CatalogError("synthetic interruption")
        try:
            self.execute("INSERT INTO docs VALUES(?,?,?,?)", (container, partition, row["id"], body))
        except sqlite3.IntegrityError:
            return 409, None
        return 201, row


class Queue:
    def __init__(self, *events):
        self.messages = [type("Message", (), {"body": [json.dumps(event).encode()]})() for event in events]
        self.acked = []

    def __iter__(self):
        return iter(self.messages)

    def complete_message(self, message):
        self.acked.append(message)


class BlobIngressTests(unittest.TestCase):
    def test_reject_overlapping_prefix_registrations(self):
        row = dict(tenant=str(uuid4()), collection="guides", policy="reader", prefix="registered/")
        with self.assertRaises(ValueError):
            enrollments(json.dumps([row, {**row, "collection": "second", "prefix": "registered/private/"}]))

    def test_private_pdf_proxy_never_returns_a_ticket_and_checks_access_twice(self):
        from types import SimpleNamespace

        tenant = str(uuid4())
        writes, checks = [], []
        entry = enrollments(json.dumps([dict(tenant=tenant, collection="guides",
                                              prefix="manuals/", policy="reader")]))
        tokens = SimpleNamespace(authenticate=lambda _: SimpleNamespace(tenant_id=tenant))
        allow = [True]

        def can_upload(user, collection, policy):
            checks.append((user.tenant_id, collection, policy))
            return allow[0]

        def client(container, name):
            return SimpleNamespace(upload_blob=lambda body, **options:
                                   writes.append((container, name, body, options)))

        app = upload_routes(None, tokens, SimpleNamespace(can_upload=can_upload),
                            SimpleNamespace(account_name="fixture", get_blob_client=client),
                            entry, private_pdf=True)

        def request(collection="guides", body=b"%PDF-1.7\nopaque fixture", size=None,
                    media_type="application/pdf"):
            env = dict(PATH_INFO=f"/v1/collections/{collection}/uploads", REQUEST_METHOD="POST",
                       CONTENT_TYPE=media_type, CONTENT_LENGTH=str(len(body) if size is None else size))
            env["wsgi.input"] = BytesIO(body)
            codes = []
            response = app(env, lambda code, headers: codes.append(code))
            return codes[0], json.loads(response[0])

        self.assertEqual(request(collection="outside")[0], "403 Forbidden")
        allow[0] = False
        self.assertEqual(request()[0], "403 Forbidden")
        allow[0] = True
        self.assertEqual(request(body=b"not a PDF")[0], "400 Bad Request")
        self.assertEqual(request(size=99999999)[0], "413 Content Too Large")
        self.assertEqual(request(media_type="application/json")[0], "415 Unsupported Media Type")
        self.assertFalse(writes)
        checks.clear()
        code, body = request()
        self.assertEqual(code, "201 Created")
        self.assertEqual(set(body), {"source"})
        self.assertEqual(checks, [(tenant, "guides", "reader")] * 2)
        container, name, raw, options = writes[0]
        self.assertEqual((container, options), ("inputs", {"overwrite": False}))
        self.assertRegex(name, r"^manuals/[a-f0-9]{32}\.pdf$")
        self.assertTrue(raw.startswith(b"%PDF-"))

    @unittest.skipUnless(shutil.which("azurite-blob"), "install azurite@3.38.0 to exercise Blob Storage locally")
    def test_upload_inventory_and_redelivery(self):
        with TemporaryDirectory() as folder:
            self.acceptance(Path(folder))

    def acceptance(self, root):
        tenant, owner, api, client = (str(uuid4()) for _ in range(4))
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = int(time())
        lifetime = {"iat": now - 30, "nbf": now - 30, "exp": now + 3600}
        storage_token = jwt.encode(dict(lifetime, tid=tenant, oid=owner, aud="https://storage.azure.com",
                                        iss=f"https://sts.windows.net/{tenant}/"), key, algorithm="RS256")

        class EmulatorCredential:
            def get_token(self, *args, **kwargs):
                return AccessToken(storage_token, lifetime["exp"])

        cert, private = root / "cert.pem", root / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-keyout", str(private), "-out", str(cert), "-subj", "/CN=localhost",
                        "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        proc = subprocess.Popen(["azurite-blob", "--silent", "--disableTelemetry", "--location", str(root),
                                 "--blobHost", "127.0.0.1", "--blobPort", str(port), "--oauth", "basic",
                                 "--cert", str(cert), "--key", str(private), "--skipApiVersionCheck",
                                 "--accountConfigAsJson", '{"isBlobVersioningEnabled":true}'],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(160):
                if proc.poll() is not None:
                    self.fail("Azurite startup failed")
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1", port)) == 0:
                        break
                sleep(0.05)
            endpoint = f"https://127.0.0.1:{port}/devstoreaccount1"
            with BlobServiceClient(endpoint, EmulatorCredential(), connection_verify=str(cert),
                                   retry_total=0, api_version="2023-11-03") as blobs:
                container = blobs.create_container("inputs")
                # The legacy file exists before either inventory or a queue consumer starts.
                container.upload_blob("manuals/older file.txt", b"older fixture")
                container.upload_blob("unregistered/omit.txt", b"outside enrollment")
                entries = enrollments(json.dumps([dict(tenant=tenant, collection="guides",
                                                       prefix="manuals/", policy="field")]))
                cosmos = LocalCosmos(root / "state.db")
                access = CosmosSourceAccess("https://fixture.documents.azure.com", lambda: "fixture",
                                           request=cosmos.request)
                store = CosmosIngressStore(access)
                tokens = EntraAccessTokens(tenant, api, [client], scope="Sources.Write",
                                           select_key=lambda _: key.public_key())
                app = upload_routes(None, tokens, access, blobs, entries)
                def upload_request(scope):
                    claims = dict(lifetime, tid=tenant, oid=owner, aud=api, iss=tokens.issuer,
                                  azp=client, ver="2.0", scp=scope)
                    token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "fixture"})
                    body = b'{"extension":"txt"}'
                    env = dict(PATH_INFO="/v1/collections/guides/uploads", REQUEST_METHOD="POST",
                               CONTENT_TYPE="application/json", CONTENT_LENGTH=str(len(body)),
                               HTTP_AUTHORIZATION="Bearer " + token)
                    env["wsgi.input"] = BytesIO(body)
                    codes = []
                    result = app(env, lambda code, headers: codes.append(code))
                    return codes[0], json.loads(result[0])

                self.assertEqual(upload_request("Sources.Read")[0], "401 Unauthorized")
                self.assertEqual(upload_request("Sources.Write")[0], "403 Forbidden")
                grant = digest("uploader", tenant, "guides", owner)
                store.create("sources", dict(id=grant, sourceKey=grant, tenant=tenant, collection="guides",
                                             subject=owner, policies=["field"]))
                code, ticket = upload_request("Sources.Write")
                self.assertEqual(code, "201 Created")
                tls = ssl.create_default_context(cafile=str(cert))
                put = Request(ticket["url"], method=ticket["method"], headers=ticket["headers"], data=b"direct upload")
                with urlopen(put, context=tls) as response:
                    self.assertEqual(response.status, 201)
                    etag = response.headers["ETag"]
                url = ticket["url"].split("?")[0]
                name = url.split("/inputs/")[1]
                self.assertTrue(name.startswith("manuals/"))
                self.assertEqual(container.download_blob(name).readall(), b"direct upload")
                with self.assertRaises(HTTPError) as read_denied:
                    urlopen(ticket["url"], context=tls)
                self.assertEqual(read_denied.exception.code, 403)
                event = {"eventType": "Microsoft.Storage.BlobCreated",
                         "subject": "/blobServices/default/containers/inputs/blobs/" + name,
                         "data": {"url": url, "eTag": etag.strip('"')}}
                def delivery(event_id):
                    return Queue({**event, "id": event_id})

                worker = BlobDiscovery(blobs, entries, store, "fixture-v1")
                cosmos.fail_job = True
                failed = delivery("interrupted")
                with self.assertRaises(CatalogError):
                    consume(failed, worker)
                self.assertFalse(failed.acked)
                # Replay after restart while the initial scan and fresh event deliveries race.
                worker = BlobDiscovery(blobs, entries, store, "fixture-v1")
                queues = [delivery(str(i)) for i in range(4)]
                with ThreadPoolExecutor(5) as pool:
                    inventory = pool.submit(worker.inventory)
                    tasks = [pool.submit(consume, q, worker) for q in queues]
                    for task in [inventory, *tasks]:
                        task.result()
                self.assertTrue(all(q.messages == q.acked for q in queues))
                worker.inventory()
                jobs = [json.loads(v) for v, in cosmos.execute("SELECT body FROM docs WHERE container='jobs'")]
                self.assertEqual({j["name"] for j in jobs}, {name, "manuals/older file.txt"})
                self.assertEqual(len(jobs), 2)
                direct, = [j for j in jobs if j["source"] == ticket["source"]]
                self.assertEqual(direct["etag"], etag.strip('"'))
                self.assertEqual(direct["version"], container.get_blob_client(name).get_blob_properties().version_id)
                self.assertEqual(direct["status"], "queued")
                self.assertNotIn(b"direct upload", json.dumps(jobs).encode())
                # A delayed delivery after replacement still resolves to the original version.
                container.upload_blob(name, b"replacement", overwrite=True)
                consume(delivery("late"), worker)
                self.assertEqual(cosmos.execute("SELECT count(*) FROM docs WHERE container='jobs'"), [(2,)])
                worker.inventory()
                self.assertEqual(cosmos.execute("SELECT count(*) FROM docs WHERE container='jobs'"), [(3,)])
        finally:
            proc.terminate()
            proc.wait(timeout=15)
