"""Opt-in, loopback developer UI for the protected document routes."""

from importlib.resources import files
from .extractors.private_formats import DEFAULT, check_formats

_HTML = b"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Foundry RAG | Local browser test</title>
<h1>Foundry RAG</h1>
<p>Local developer test. Use short-lived test tokens. This page does not sign in to Entra.</p>
<main>
<section aria-labelledby="session"><h2 id="session">Test session</h2>
<label>Read token <input type="password" id="read" autocomplete="off"></label>
<label>Upload token <input type="password" id="write" autocomplete="off"></label>
</section>
<section aria-labelledby="sources"><h2 id="sources">Sources</h2>
<label>Collection <input id="collection" maxlength="64" required></label>
<label>Source ID <input id="source" maxlength="128"></label>
<label>PDF <input type="file" id="file" accept=".pdf,application/pdf"></label>
<button type="button" id="upload">Upload PDF</button>
<button type="button" id="check">Check status</button>
<button type="button" id="failures" data-enabled="1">Check failures</button>
<div id="failure-list" aria-live="polite"></div>
</section>
<section aria-labelledby="ask-section"><h2 id="ask-section">Ask</h2>
<label>Question <textarea id="question" maxlength="2048"></textarea></label>
<button type="button" id="ask" disabled>Ask</button>
<p id="status" role="status">Choose a source or upload a PDF.</p>
<div id="claims"></div>
<h3>Citation preview</h3><pre id="preview"></pre>
</section>
</main><script src="/assets/foundry-flow.js" defer></script></html>
"""

_GITHUB = b"""<fieldset><legend>GitHub snapshot</legend>
<label>Installation ID <input id="github-installation" inputmode="numeric" maxlength="16"></label>
<label>Repository ID <input id="github-repository" inputmode="numeric" maxlength="16"></label>
<label>Repository branch <input id="github-branch" maxlength="200" value="main"></label>
<label>Collection policy <input id="github-policy" maxlength="128"></label>
<button type="button" id="github-connect">Connect repository</button>
<label>Snapshot job ID <input id="github-job" maxlength="64"></label>
<button type="button" id="github-check">Check snapshot</button>
<button type="button" id="github-disconnect" disabled>Disconnect repository</button>
<p id="github-state" role="status"></p>
</fieldset>
"""

_HEADERS = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
             "connect-src 'self'; media-src blob:; base-uri 'none'; frame-ancestors 'none'")]


def browser_flow(api, *, failures=False, snapshots=False, private_formats=DEFAULT):
    """Mount the developer shell; API auth still controls every document request."""
    check_formats(private_formats)
    script = files(__package__).joinpath("foundry_flow.js").read_bytes()
    html = _HTML if failures else _HTML.replace(
        b'<button type="button" id="failures" data-enabled="1">Check failures</button>\n', b"",
    ).replace(b'<div id="failure-list" aria-live="polite"></div>\n', b"")
    if private_formats != DEFAULT:
        audio, image, video = "wav" in private_formats, "png" in private_formats, "mp4" in private_formats
        label = "PDF, text, WAV, PNG or MP4" if video else "PDF, text, WAV or PNG" if image else "PDF, text or WAV" if audio else "PDF or text"
        accepted = ".pdf,application/pdf,.txt,text/plain" + (",.wav,audio/wav" if audio else "") + (",.png,image/png" if image else "") + (",.mp4,video/mp4" if video else "")
        formats = "pdf,txt" + (",wav" if audio else "") + (",png" if image else "") + (",mp4" if video else "")
        html = html.replace(b'<label>PDF <input type="file" id="file" accept=".pdf,application/pdf"></label>',
                            f'<label>{label} <input type="file" id="file" data-formats="{formats}" accept="{accepted}"></label>'.encode())
        html = html.replace(b'>Upload PDF</button>', b'>Upload document</button>')
    if snapshots:
        html = html.replace(b'</section>\n<section aria-labelledby="ask-section">', _GITHUB +
                            b'</section>\n<section aria-labelledby="ask-section">', 1)
    assets = {"/": ("text/html; charset=utf-8", html),
              "/assets/foundry-flow.js": ("text/javascript; charset=utf-8", script)}

    def app(environ, start_response):
        found = assets.get(environ.get("PATH_INFO"))
        if found is None:
            return api(environ, start_response)
        if environ.get("REQUEST_METHOD") not in {"GET", "HEAD"}:
            start_response("405 Method Not Allowed", _HEADERS + [("Allow", "GET, HEAD")])
            return []
        kind, content = found
        start_response("200 OK", _HEADERS + [("Content-Type", kind), ("Content-Length", str(len(content)))])
        return [content] if environ["REQUEST_METHOD"] == "GET" else []

    return app
