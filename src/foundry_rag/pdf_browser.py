"""Local, in-memory proof for uploading, asking and citing a newly uploaded PDF."""

from argparse import ArgumentParser
from dataclasses import replace
from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import re
from threading import RLock
from textwrap import wrap

from .query.answering import answer, preview
from .extractors.chunking import pdf_chunks
from .contracts import Modality, SourceState, SourceVersion
from .demo import DemoIndex, DemoPublication
from .pdf_probe import layout_pages
from .extractors.pdf_structure import structured_blocks
from .publication import publish
from .query.retrieval import Scope

MAX_UPLOAD = 12 * 1024 * 1024
MAX_EXTRACTED = 2000000
_OVERVIEW = re.compile(r"^(?:explain|compare|describe|summarize|list)\b", re.I)
_OVERVIEW_FILLER = frozenset("explain compare describe summarize list different type types kind kinds system systems its usage use uses".split())
_APPLICABILITY = re.compile(r"\b(?:when|use|used|suitable|combines|useful|ideal|helps|best)\b", re.I)
_TERMS = re.compile(r"[a-z0-9][a-z0-9_-]*")
_FILLER = frozenset("a an and are can could did do does for in is me of on or please show tell that the to was what which with you".split())
_CITE = re.compile(r"/citations/([a-f0-9]{64})/([a-f0-9]{64})")


def terms(text):
    return set(_TERMS.findall(text.casefold())) - _FILLER


def bounded_blocks(pages):
    for block in structured_blocks(pages):
        section = block.section[:300]
        if block.table_header or block.figure_ref or len(block.text) <= 3500:
            yield replace(block, section=section)
            continue
        for segment in wrap(block.text, width=3500, replace_whitespace=False, break_on_hyphens=False):
            yield replace(block, section=section, text=segment)



class PdfSession:
    """One local browser user and one active, content-addressed PDF version."""

    def __init__(self):
        self.source = None
        self.chunks = {}
        self.pages = {}

    def scope(self):
        return Scope("local-browser", (self.source,) if self.source else ())

    def status(self):
        if self.source is None:
            return {"state": "Empty"}
        return {"state": "Ready", "version": self.source.version, "pages": len(self.pages)}

    def upload(self, data):
        from pypdf import PdfReader, __version__
        from pypdf.errors import PdfReadError

        if not data.startswith(b"%PDF-"):
            raise ValueError("Choose a PDF file.")
        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted or not 1 <= len(reader.pages) <= 160:
                raise ValueError("Use a non-encrypted PDF with 1 to 160 pages.")
            pages = {}
            remaining = MAX_EXTRACTED
            for number, text in layout_pages(reader, 8):
                text = "\n".join(line.rstrip() for line in text.splitlines() if line.strip())
                remaining -= len(text)
                if remaining < 0:
                    raise ValueError("The PDF has too much extracted text for this local demo.")
                pages[number] = text
        except PdfReadError:
            raise ValueError("This PDF could not be read.") from None

        source = SourceVersion("local-browser", "uploaded-pdf", sha256(data).hexdigest(),
                               "loopback-owner", Modality.PDF, SourceState.STAGED)
        chunks = tuple(pdf_chunks(source, bounded_blocks(pages.items()), limit=4000,
                                  extractor_version=f"pypdf-{__version__}", chunker_version="v1"))
        if not chunks:
            raise ValueError("No readable text was found. This browser demo does not run OCR.")
        index, publication = DemoIndex(), DemoPublication()
        publish(source, chunks, dimensions=2, embedding_version="local-fixture",
                batch_size=16, embed=lambda texts: [(0.1, 0.2) for _ in texts],
                index=index, publication=publication, expected_revision=None)
        self.source = publication.active
        self.chunks = {key: row.chunk for key, row in index.rows.items()}
        self.pages = pages
        return self.status()

    def ask(self, question):
        needles = terms(question)
        candidates = []
        matches = {}
        if needles:
            for chunk in self.chunks.values():
                lines = [line for line in chunk.text.splitlines() if needles <= terms(line)]
                if lines:
                    candidates.append(chunk)
                    matches[chunk.key] = lines[0]
        distinct = set(matches.values())
        if len(distinct) != 1:
            return self.overview(question) if _OVERVIEW.match(question) else {"answer": None}

        def choose(*, system_rule, question, evidence):
            return [{"evidence_id": entry["evidence_id"], "quote": matches[entry["evidence_id"]]}
                    for entry in evidence[:1]]

        outcome = answer(question, candidates, authorize=self.scope, choose_quotes=choose)
        if outcome.abstained:
            return {"answer": None}
        claim = outcome.claims[0]
        page = self.chunks[claim.evidence_id].citation.page
        return {"answer": claim.quote, "page": page, "version": self.source.version,
                "citation": f"/citations/{self.source.version}/{claim.evidence_id}"}

    def overview(self, question):
        """Return a few directly cited source lines; never generate an unexplained summary."""
        keywords = terms(question) - _OVERVIEW_FILLER
        if not keywords:
            return {"answer": None}
        ranked = []
        for chunk in self.chunks.values():
            for line in chunk.text.splitlines():
                if len(line.strip()) < 26:
                    continue
                hits = keywords & terms(line)
                if hits:
                    score = 10 * len(hits) + 2 * bool(_APPLICABILITY.search(line))
                    quote = line.strip()[:450].rstrip()
                    ranked.append((score, chunk.citation.page, chunk.ordinal, chunk, quote))
        picks, seen_pages, seen_text = {}, set(), set()
        for _, page, _, chunk, quote in sorted(ranked, key=lambda item: (-item[0], item[1], item[2])):
            if page in seen_pages or quote in seen_text or chunk.key in picks:
                continue
            picks[chunk.key] = (chunk, quote)
            seen_pages.add(page)
            seen_text.add(quote)
            if len(picks) == 4:
                break
        if not picks:
            return {"answer": None}

        def choose(*, system_rule, question, evidence):
            return [{"evidence_id": e["evidence_id"], "quote": picks[e["evidence_id"]][1]} for e in evidence]

        grounded = answer(question, (item[0] for item in picks.values()), authorize=self.scope,
                          choose_quotes=choose, max_chars=16000)
        if grounded.abstained:
            return {"answer": None}
        version = self.source.version
        files = [{"quote": claim.quote, "page": picks[claim.evidence_id][0].citation.page,
                  "citation": f"/citations/{version}/{claim.evidence_id}"} for claim in grounded.claims]
        return {"answer": "Related excerpts from your PDF", "version": version, "excerpts": files}

    def open_citation(self, version, key):
        if not self.source or version != self.source.version:
            return None
        return preview(key, authorize=self.scope, find_metadata=self.chunks.get,
                       read_preview=lambda citation: (citation.page, self.pages[citation.page]))


_STYLE = """<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{max-width:45rem;margin:3rem auto;padding:0 1rem;font:1.05rem system-ui;color:#162033}
main{display:grid;gap:1.4rem}section{border:1px solid #b7c3d6;border-radius:.6rem;padding:1rem}
label{display:block;margin:.5rem 0}button,input{font:inherit;padding:.45rem;max-width:96%}
button{background:#174899;color:white;border-radius:.3rem;border:0}pre{white-space:pre-wrap}</style>"""


def html_page(title, content):
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{escape(title)}</title>{_STYLE}{content}</html>'


_HOME = html_page("Foundry PDF demo", """<main><h1>Foundry PDF demo</h1>
<p>Local only. Upload a text-layer PDF, then ask for an exact phrase or field in it.</p>
<section><h2>Source</h2><form id="upload"><label for="pdf">PDF document</label>
<input id="pdf" type="file" accept=".pdf,application/pdf" required><button>Upload PDF</button></form>
<p id="status" role="status">No PDF uploaded</p></section>
<section><h2>Ask</h2><form id="ask"><label for="question">Question</label>
<input id="question" maxlength="1000" required><button id="ask-button" disabled>Ask</button></form>
<p id="answer" role="status"></p><a id="citation" hidden></a><ul id="excerpts"></ul></section>
</main><script src="/app.js" defer></script>""")

_SCRIPT = r"""const select = (id) => document.getElementById(id);
const askButton = select("ask-button"), link = select("citation"), excerpts = select("excerpts");
const allowedLink = new RegExp("^/citations/[a-f0-9]{64}/[a-f0-9]{64}$");
let hasSource = false;
let sourceLabel = "";
function ready(result) {
  if (result.state !== "Ready") return;
  hasSource = true;
  sourceLabel = result.state + " · version " + result.version.slice(0, 12);
  select("status").textContent = sourceLabel;
  askButton.disabled = false;
}
fetch("/source-state").then(response => response.json()).then(ready).catch(() => {});
async function send(path, type, body) {
  const response = await fetch(path, {method: "POST", headers: {"Content-Type": type}, body});
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "Request failed.");
  return payload;
}
select("upload").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  askButton.disabled = true;
  link.hidden = true;
  excerpts.replaceChildren();
  select("answer").textContent = "";
  select("status").textContent = "Processing PDF…";
  try {
    const result = await send("/sources", "application/pdf", select("pdf").files[0]);
    ready(result);
  } catch (error) {
    select("status").textContent = hasSource ? error.message + " Previous source: " + sourceLabel : error.message;
  } finally {
    button.disabled = false;
    askButton.disabled = !hasSource;
  }
});
select("ask").addEventListener("submit", async (event) => {
  event.preventDefault();
  askButton.disabled = true;
  link.hidden = true;
  excerpts.replaceChildren();
  select("answer").textContent = "";
  try {
    const result = await send("/ask", "application/json", JSON.stringify({question: select("question").value}));
    select("answer").textContent = result.answer || "Insufficient evidence.";
    for (const entry of result.excerpts || []) {
      if (!allowedLink.test(entry.citation)) continue;
      const item = document.createElement("li");
      item.append(document.createTextNode(entry.quote + " "));
      const reference = document.createElement("a");
      reference.href = entry.citation;
      reference.textContent = "Page " + entry.page;
      item.append(reference);
      excerpts.append(item);
    }
    if (result.citation && allowedLink.test(result.citation)) {
      link.href = result.citation;
      link.textContent = "Open citation · page " + result.page;
      link.hidden = false;
    }
  } catch (error) {
    select("answer").textContent = error.message;
  } finally {
    askButton.disabled = !hasSource;
  }
});
"""


def handler_for(session):
    guard = RLock()

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(20)
        def log_message(self, *args):
            pass

        def _send(self, status, body, kind="text/html"):
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self'; connect-src 'self'; "
                             "style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj), "application/json")

        def _host(self):
            return f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if self.headers.get_all("Host") != [self._host()]:
                return self._send(403, "Local requests only.", "text/plain")
            if self.path == "/":
                return self._send(200, _HOME)
            if self.path == "/source-state":
                with guard:
                    status = session.status()
                return self._json(200, status)
            if self.path == "/app.js":
                return self._send(200, _SCRIPT, "text/javascript")
            match = _CITE.fullmatch(self.path)
            if match:
                with guard:
                    result = session.open_citation(*match.groups())
                if result is None:
                    return self._send(404, "Page or citation unavailable.", "text/plain")
                page, content = result
                return self._send(200, html_page(f"PDF page {page}", f'<main><a href="/">Back</a>'
                                  f'<h1>Page {page}</h1><p>Document version: {match[1]}</p>'
                                  f'<h2>Extracted page text</h2><pre>{escape(content)}</pre></main>'))
            return self._send(404, "Page or citation unavailable.", "text/plain")

        def do_POST(self):
            if (self.headers.get_all("Host") != [self._host()]
                    or self.headers.get_all("Origin") != [f"http://{self._host()}"]):
                return self._json(403, {"error": "Only the local browser may submit this request."})
            limits = {"/sources": ("application/pdf", MAX_UPLOAD), "/ask": ("application/json", 8192)}
            if self.path not in limits:
                return self._json(404, {"error": "Not found."})
            media, max_size = limits[self.path]
            if self.headers.get_all("Content-Type") != [media] or self.headers.get("Transfer-Encoding") is not None:
                return self._json(415, {"error": "Unsupported request format."})
            lengths = self.headers.get_all("Content-Length") or []
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,9}", lengths[0]):
                return self._json(400, {"error": "Invalid upload length."})
            length = int(lengths[0])
            if not 0 < length <= max_size:
                return self._json(413, {"error": "The request exceeds the local size limit."})
            try:
                payload = self.rfile.read(length)
                if len(payload) != length:
                    return self._json(400, {"error": "Upload was incomplete."})
                if self.path == "/sources":
                    with guard:
                        uploaded = session.upload(payload)
                    return self._json(201, uploaded)
                obj = json.loads(payload)
                question = obj.get("question") if isinstance(obj, dict) else None
                if not isinstance(question, str) or not 0 < len(question.strip()) <= 1000:
                    return self._json(400, {"error": "Enter a question up to 1,000 characters."})
                with guard:
                    answer_payload = session.ask(question.strip())
                return self._json(200, answer_payload)
            except ValueError as error:
                # PDF parser internals or user bytes must never be exposed by the HTTP handler.
                message = str(error)
                safe = ("Choose a PDF file.", "This PDF could not be read.",
                        "Use a non-encrypted PDF with 1 to 160 pages.",
                        "The PDF has too much extracted text for this local demo.",
                        "No readable text was found. This browser demo does not run OCR.")
                return self._json(422, {"error": message if message in safe else "Could not process that request."})
            except ImportError:
                return self._json(503, {"error": "Install the optional PDF reader: pypdf==7.2.0."})

    return Handler


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8004)
    opts = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", opts.port), handler_for(PdfSession())) as server:
        print(f"Local PDF demo: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
