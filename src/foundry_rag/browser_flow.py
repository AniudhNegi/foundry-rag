"""Opt-in, loopback developer UI for the protected document routes."""

from pathlib import Path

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

_HEADERS = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
             "connect-src 'self' https://*.blob.core.windows.net; base-uri 'none'; frame-ancestors 'none'")]


def browser_flow(api):
    """Mount the developer shell; API auth still controls every document request."""
    script = Path(__file__).with_name("foundry_flow.js").read_bytes()
    assets = {"/": ("text/html; charset=utf-8", _HTML),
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
