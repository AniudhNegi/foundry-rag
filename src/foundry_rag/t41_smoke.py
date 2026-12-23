"""Operator-only, hash-pinned multi-fixture staging browser; never a general proxy."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import http.client
from io import BytesIO
from importlib.resources import files
import json
import os
from pathlib import Path
import re
from stat import S_IMODE
from wsgiref.simple_server import make_server

from .providers.azure_blob import MAX_AUDIO_PREVIEW_BYTES
from .browser_flow import _GITHUB, _HTML
from .entra_api import guid
from .extractors.private_formats import validate_body
from .t22_loopback import LocalServer, QuietHandler, _HOST, _BEARER, reply
from .t40_smoke import StagingConsole

_COLLECTION = "/v1/collections/synthetic-t22"
_SOURCE = re.compile(_COLLECTION + r"/sources/([a-f0-9]{64})/(status|answer|citations/[a-f0-9]{64}(/media)?|failures(?:/[a-f0-9]{64}/replay)?)")
_GIT = re.compile(_COLLECTION + r"/sources/github(?:/([a-f0-9]{64})(/disconnect)?)?")
_FILES = {"document.pdf": ("pdf", "application/pdf"), "note.txt": ("txt", "text/plain"),
          "audio.wav": ("wav", "audio/wav"), "image.png": ("png", "image/png"), "video.mp4": ("mp4", "video/mp4")}
_FIVE_FILES = {name: kind for name, kind in _FILES.items() if name != "video.mp4"}
_FIVE_PURPOSE = "t41-generated-five-modalities"
_SHA = re.compile(r"[a-f0-9]{64}")
_MAX = 8 * 1024 * 1024
_RECOVERY = "recovery.pdf"
_RECOVERY_MAX = 64 * 1024


def load_fixtures(directory, pin, *, video_parked=False):
    expected = _FIVE_FILES if video_parked else _FILES
    root = Path(directory).resolve(strict=True)
    if not root.is_dir() or not _SHA.fullmatch(pin):
        raise ValueError("invalid fixture directory or pin")
    manifest = root / "manifest.json"
    if not manifest.is_file() or manifest.is_symlink() or manifest.stat().st_size > 8192:
        raise ValueError("invalid generated fixture manifest")
    raw = manifest.read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError("fixture manifest does not match approval")
    data = json.loads(raw)
    if set(data) != {"purpose", "files"} or data["purpose"] != (_FIVE_PURPOSE if video_parked else "t41-generated-only") or len(data["files"]) != len(expected):
        raise ValueError("unexpected generated fixture set")
    result = {}
    for item in data["files"]:
        if set(item) != {"file", "format", "size", "sha256"} or item["file"] not in expected or item["file"] in result:
            raise ValueError("unexpected fixture")
        name = item["file"]
        file = root / name
        if (not file.is_file() or file.is_symlink() or not 1 <= file.stat().st_size <= _MAX
                or item["size"] != file.stat().st_size or item["format"] != expected[name][0]):
            raise ValueError("fixture outside reviewed profile")
        content = file.read_bytes()
        if len(content) != item["size"] or sha256(content).hexdigest() != item["sha256"]:
            raise ValueError("fixture bytes differ from the approved digest")
        validate_body(item["format"], content)
        result[name] = content
    return result


def check_recovery(raw):
    """Only the 17-page, generated checkpoint fixture fits this extra scope."""
    from pypdf import PdfReader
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= _RECOVERY_MAX:
        raise ValueError("invalid recovery fixture size")
    validate_body("pdf", raw)
    reader = PdfReader(BytesIO(raw), strict=True)
    if reader.is_encrypted or len(reader.pages) != 17:
        raise ValueError("expected exactly three checkpoint ranges (17 pages)")
    for index, page in enumerate(reader.pages, 1):
        if page.extract_text().strip() != f"Evidence page {index}":
            raise ValueError("recovery fixture is not the reviewed synthetic text")
    return raw


def load_recovery(path, pin):
    path = Path(path)
    if (not isinstance(pin, str) or not _SHA.fullmatch(pin) or path.is_symlink()
            or not path.is_file() or not 1 <= path.stat().st_size <= _RECOVERY_MAX):
        raise ValueError("expected separately reviewed recovery PDF and hash")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError("recovery PDF does not match approval")
    return check_recovery(raw)


def app(tenant, client, audience, connect, *, fixtures, cutoff, receipts, github=None, replay=None,
        recovery=None, clock=None, video_parked=False):
    expected = _FIVE_FILES if video_parked else _FILES
    tenant, client, audience = map(guid, (tenant, client, audience))
    if (set(fixtures) != set(expected) or not callable(connect) or cutoff.tzinfo is None
            or not all(isinstance(v, bytes) and 1 <= len(v) <= _MAX for v in fixtures.values())):
        raise ValueError("reviewed fixtures, deadline and private connection required")
    for name, raw in fixtures.items():
        validate_body(expected[name][0], raw)
    file_types = dict(expected)
    fixtures = dict(fixtures)
    if recovery is not None:
        fixtures[_RECOVERY] = check_recovery(recovery)
        file_types[_RECOVERY] = ("pdf", "application/pdf")
    directory = Path(receipts).resolve(strict=True)
    if not directory.is_dir() or S_IMODE(directory.stat().st_mode) & 0o077:
        raise ValueError("fixture receipts require an owner-only directory")
    if github is not None:
        if (set(github) != {"installation", "repository", "branch", "policy", "commit", "source_id"}
                or any(type(github[k]) is not int or not 1 <= github[k] <= 2**53-1 for k in ("installation", "repository"))
                or github["branch"] != "main" or github["policy"] != "synthetic-t22"
                or not re.fullmatch(r"[a-f0-9]{40}", github["commit"]) or not _SHA.fullmatch(github["source_id"])):
            raise ValueError("exact approved synthetic GitHub selection required")
    if replay is not None:
        if (set(replay) != {"source_id", "job_id", "generation"} or not _SHA.fullmatch(replay["source_id"])
                or not _SHA.fullmatch(replay["job_id"]) or type(replay["generation"]) is not int or not 0 <= replay["generation"] < 3):
            raise ValueError("exact approved synthetic replay required")
    clock = clock or (lambda: datetime.now(timezone.utc))
    digest_to_name = {(file_types[name][1], sha256(raw).digest()): name for name, raw in fixtures.items()}
    if len(digest_to_name) != len(fixtures):
        raise ValueError("ambiguous fixture digests")

    def write_once(name, data):
        path = directory / name
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    def accepted(name):
        path = directory / (name + ".accepted")
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        with os.fdopen(descriptor, "r", encoding="ascii") as stream:
            result = stream.read(65)
        if not _SHA.fullmatch(result):
            raise ValueError("invalid acceptance receipt")
        return result

    def known(source):
        return source in {accepted(name) for name in file_types} or bool(
            github and accepted("github") and source == github["source_id"])

    html = _HTML.replace(b"Local developer test. Use short-lived test tokens. This page does not sign in to Entra.",
                         b"T41 synthetic staging browser. Only the exact generated fixture bytes can be uploaded.")
    start = html.index(b'<section aria-labelledby="session">')
    end = html.index(b"</section>", start) + len(b"</section>")
    html = html[:start] + (f'<section id="t22-signin" data-tenant="{tenant}" data-client="{client}" data-audience="{audience}">'
                           '<h2>Test session</h2><button type="button" id="signin">Sign in to Entra</button>'
                           '<p id="signin-status" role="status">Not signed in.</p>'
                           '<input type="hidden" id="read"><input type="hidden" id="write"></section>').encode() + html[end:]
    html = html.replace(b'id="collection"', b'id="collection" value="synthetic-t22" readonly')
    options = ''.join(f'<option value="{name}">{name}</option>' for name in file_types).encode()
    html = html.replace(b'<label>PDF <input type="file" id="file" accept=".pdf,application/pdf"></label>',
                        b'<label>Generated fixture <select id="fixture">' + options + b'</select></label>'
                        b'<input type="hidden" id="file" data-formats="pdf,txt,wav,png,mp4">')
    if video_parked:
        html = html.replace(b'data-formats="pdf,txt,wav,png,mp4"', b'data-formats="pdf,txt,wav,png"')
    html = html.replace(b'>Upload PDF</button>', b'>Upload selected synthetic fixture</button>')
    if github:
        html = html.replace(b'</section>\n<section aria-labelledby="ask-section">', _GITHUB + b'</section>\n<section aria-labelledby="ask-section">', 1)
        for field, attr in (("installation", "github-installation"), ("repository", "github-repository"), ("policy", "github-policy")):
            html = html.replace(f'id="{attr}"'.encode(), f'id="{attr}" readonly value="{github[field]}"'.encode())
        html = html.replace(b'id="github-branch"', b'id="github-branch" readonly')
    html = html.replace(b'<script src="/assets/foundry-flow.js"', b'<script src="/assets/t22-signin.js" defer></script><script src="/assets/foundry-flow.js"')
    scripts = files(__package__)
    flow = scripts.joinpath("foundry_flow.js").read_bytes()
    original = b'    const file = el("file").files[0];'
    if flow.count(original) != 1:
        raise ValueError("unexpected browser script upload entry point")
    flow = flow.replace(original, b'''    const selected = el("fixture").value;
    if (!/^(document\\.pdf|note\\.txt|audio\\.wav|image\\.png|video\\.mp4|recovery\\.pdf)$/.test(selected)) throw new Error("Invalid synthetic fixture.");
    const fixture = await fetch("/fixtures/" + selected, {cache: "no-store", credentials: "omit", redirect: "error"});
    if (!fixture.ok) throw new Error("Fixture unavailable.");
    const blob = await fixture.blob();
    const file = new File([blob], selected, {type: blob.type});''')
    if video_parked:
        flow = flow.replace(b"|video\\.mp4", b"")
    if recovery is None:
        flow = flow.replace(b"|recovery\\.pdf", b"")
    routes = {"/": (html, "text/html; charset=utf-8"), "/auth/callback": (html, "text/html; charset=utf-8"),
              "/assets/t22-signin.js": (scripts.joinpath("t22_signin.js").read_bytes(), "text/javascript; charset=utf-8"),
              "/assets/foundry-flow.js": (flow, "text/javascript; charset=utf-8")}
    routes.update({"/fixtures/" + name: (raw, file_types[name][1]) for name, raw in fixtures.items()})

    def serve(env, start):
        def fail(status, message):
            return reply(start, status, json.dumps({"error": message}).encode())
        if env.get("HTTP_HOST") != _HOST or env.get("HTTP_ORIGIN") not in (None, "http://" + _HOST):
            return fail("403 Forbidden", "invalid test origin")
        path, method = env.get("PATH_INFO", ""), env.get("REQUEST_METHOD")
        if path in routes and method == "GET":
            return reply(start, "200 OK", *routes[path])
        if env.get("HTTP_SEC_FETCH_SITE") == "cross-site" or env.get("QUERY_STRING"):
            return fail("403 Forbidden", "invalid test route")
        token = env.get("HTTP_AUTHORIZATION", "")
        if len(token) > 8192 or not _BEARER.fullmatch(token):
            return fail("401 Unauthorized", "test token required")
        if clock() >= cutoff:
            return fail("409 Conflict", "synthetic staging cutoff passed")
        upload = path == _COLLECTION + "/uploads" and method == "POST"
        source = _SOURCE.fullmatch(path)
        git = _GIT.fullmatch(path) if github else None
        claim = payload = None
        headers = {"Authorization": token}
        try:
            if not upload and source is None and git is None:
                return fail("404 Not Found", "unknown test route")
            if source:
                sid, operation, _media = source.groups()
                if not known(sid):
                    return fail("404 Not Found", "source not in approved fixture set")
                if operation.endswith("/replay"):
                    if not replay or sid != replay["source_id"] or operation != "failures/" + replay["job_id"] + "/replay":
                        return fail("403 Forbidden", "replay not individually approved")
                    claim = "replay-" + replay["job_id"]
                desired = "POST" if operation == "answer" or operation.endswith("/replay") else "GET"
                if method != desired:
                    return fail("405 Method Not Allowed", "invalid method")
            if git:
                job_id, disconnect = git.groups()
                if job_id and job_id != accepted("github"):
                    return fail("404 Not Found", "unknown snapshot job")
                if method != ("GET" if job_id and not disconnect else "POST"):
                    return fail("405 Method Not Allowed", "invalid method")
                if not job_id:
                    claim = "github"
                elif disconnect:
                    claim = "github-disconnect"
            if method == "POST":
                kind = env.get("CONTENT_TYPE", "")
                size = int(env.get("CONTENT_LENGTH", ""))
                if not 0 < size <= (_MAX if upload else 16_384):
                    return fail("400 Bad Request", "invalid test body")
                payload = env["wsgi.input"].read(size)
                if len(payload) != size:
                    return fail("400 Bad Request", "incomplete test body")
                if upload:
                    claim = digest_to_name.get((kind, sha256(payload).digest()))
                    if not claim:
                        return fail("403 Forbidden", "upload is not an approved fixture")
                else:
                    if kind != "application/json":
                        return fail("400 Bad Request", "expected JSON")
                    body = json.loads(payload)
                    if claim == "github" and body != {k: github[k] for k in ("installation", "repository", "branch", "policy")}:
                        return fail("403 Forbidden", "GitHub selection not approved")
                    if claim == "github-disconnect" and body != {}:
                        return fail("403 Forbidden", "invalid disconnect")
                    if claim and claim.startswith("replay-") and body != {"generation": replay["generation"]}:
                        return fail("403 Forbidden", "replay generation not approved")
                headers["Content-Type"] = kind
                if claim:
                    try:
                        write_once(claim + ".attempt", sha256(payload).hexdigest().encode("ascii"))
                    except FileExistsError:
                        return fail("409 Conflict", "approved action already attempted")
            connection = connect()
            try:
                if clock() >= cutoff:
                    return fail("409 Conflict", "synthetic staging cutoff passed")
                connection.request(method, path, body=payload, headers=headers)
                response = connection.getresponse()
                media = source and source.group(3) == "/media" and response.status == 200
                cap = MAX_AUDIO_PREVIEW_BYTES if media else 2 * 1024 * 1024
                raw = response.read(cap + 1)
                if not 0 < len(raw) <= cap or response.status not in (200, 201, 202, 400, 401, 403, 404, 409, 413, 415, 429, 503):
                    raise ValueError("unexpected upstream response")
                if media:
                    from .extractors.audio_ingestion import pcm
                    if response.getheader("Content-Type") != "audio/wav":
                        raise ValueError("unexpected media type")
                    pcm(raw, limit=MAX_AUDIO_PREVIEW_BYTES)
                    return reply(start, "200 OK", raw, "audio/wav")
                result = json.loads(raw)
                if upload and response.status == 201:
                    value = result.get("source")
                    if not isinstance(value, str) or not _SHA.fullmatch(value):
                        raise ValueError("upload acceptance is not a synthetic source")
                    write_once(claim + ".accepted", value.encode("ascii"))
                if claim == "github" and response.status == 202:
                    value = result.get("job_id")
                    if not isinstance(value, str) or not _SHA.fullmatch(value) or result.get("pinned_sha") != github["commit"]:
                        raise ValueError("GitHub acceptance did not match approved commit")
                    write_once("github.accepted", value.encode("ascii"))
                return reply(start, f"{response.status} {http.client.responses[response.status]}", raw)
            finally:
                try:
                    connection.close()
                except Exception:
                    pass
        except (OSError, TypeError, ValueError, http.client.HTTPException):
            return fail("502 Bad Gateway", "private synthetic API or receipt unavailable")
    return serve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "api-host", "tenant", "client", "audience", "cutoff", "fixtures", "manifest-pin", "receipts"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--scope", type=Path, help="Separately approved synthetic GitHub/replay identities")
    parser.add_argument("--scope-pin", help="SHA-256 of that exact review record")
    parser.add_argument("--recovery-pdf", type=Path, help="Separately approved 17-page generated fixture")
    parser.add_argument("--recovery-pin", help="SHA-256 of that exact PDF")
    args = parser.parse_args()
    if bool(args.recovery_pdf) != bool(args.recovery_pin):
        parser.error("recovery PDF requires its separately reviewed digest")
    recovery = load_recovery(args.recovery_pdf, args.recovery_pin) if args.recovery_pdf else None
    scope = {}
    if bool(args.scope) != bool(args.scope_pin):
        parser.error("scope requires its reviewed digest")
    if args.scope:
        if not args.scope.is_file() or args.scope.is_symlink() or args.scope.stat().st_size > 4096:
            parser.error("expected a small immutable synthetic scope file")
        raw = args.scope.read_bytes()
        if sha256(raw).hexdigest() != args.scope_pin:
            parser.error("scope does not match approval")
        scope = json.loads(raw)
        if not isinstance(scope, dict) or not scope.keys() <= {"github", "replay"}:
            parser.error("unexpected scope fields")
    # The current release namespace cannot read the historical six-modal
    # fixture manifest or present video to the synthetic private relay.
    video_parked = args.run.startswith("c41f")
    fixtures = load_fixtures(args.fixtures, args.manifest_pin, video_parked=video_parked)
    connect = lambda: StagingConsole(args.run, args.api_host)
    with make_server("127.0.0.1", 8765, app(args.tenant, args.client, args.audience, connect,
                     fixtures=fixtures, cutoff=datetime.fromisoformat(args.cutoff), receipts=args.receipts, recovery=recovery, video_parked=video_parked, **scope),
                     server_class=LocalServer, handler_class=QuietHandler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
