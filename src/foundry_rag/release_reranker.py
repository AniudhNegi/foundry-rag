"""Internal, model-pinned reranker and bounded HTTPS client for authorized evidence."""

from hashlib import file_digest
from hmac import compare_digest
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from math import isfinite
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from .query.rerank import RerankConfig, Reranker, RerankUnavailable

MODEL = "ms-marco-MiniLM-L6-v2-eeed17e-fp32"
HASHES = {
    "model.onnx": "5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}
MAX_BODY = 1024 * 1024
MAX_PAIRS = 16
MAX_RESULT = 8192
PATH = "/v1/score"


def token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", value):
        raise ValueError("reranker requires a scoped service token")
    return value


def request_pairs(data):
    if not isinstance(data, dict) or set(data) != {"model", "pairs"} or data["model"] != MODEL:
        raise ValueError("invalid model request")
    pairs = data["pairs"]
    if not isinstance(pairs, (tuple, list)) or not 1 <= len(pairs) <= MAX_PAIRS:
        raise ValueError("invalid number of pairs")
    for pair in pairs:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2 or not all(
            isinstance(value, str) and 0 < len(value) <= limit
            for value, limit in zip(pair, (2048, 16000), strict=True)
        ):
            raise ValueError("invalid pair")
    return [tuple(pair) for pair in pairs]


def checked_scores(scores, count):
    if not isinstance(scores, list) or len(scores) != count or not all(
        type(score) in (float, int) and abs(score) < 1000000 and isfinite(score) for score in scores
    ):
        raise ValueError("invalid model scores")
    return scores


def https_ranker(origin, credential):
    url = urlsplit(origin)
    if url.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+", url.hostname or "") or (
        url.username or url.password or url.path not in ("", "/") or url.query or url.fragment
    ):
        raise ValueError("reranker requires an operator-configured HTTPS origin")
    credential = token(credential)
    host, port = url.hostname, url.port or 443

    def score_pairs(pairs, *, model_version, timeout_seconds):
        connection = HTTPSConnection(host, port, timeout=timeout_seconds)
        try:
            data = {"model": model_version, "pairs": pairs}
            request_pairs(data)
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            if len(body) > MAX_BODY:
                raise ValueError("scorer request too large")
            connection.request("POST", PATH, body=body, headers={
                "Authorization": "Bearer " + credential,
                "Content-Type": "application/json",
            })
            response = connection.getresponse()
            if response.status != 200 or response.getheader("Content-Type") != "application/json":
                raise ValueError("scorer refused request")
            raw = response.read(MAX_RESULT + 1)
            data = json.loads(raw) if len(raw) <= MAX_RESULT else None
            if not isinstance(data, dict) or set(data) != {"model", "scores"} or data["model"] != MODEL:
                raise ValueError("invalid scorer response")
            return checked_scores(data["scores"], len(pairs))
        except TimeoutError:
            raise
        except (HTTPException, ValueError, OSError, RecursionError):
            raise RerankUnavailable("cross-encoder unavailable") from None
        finally:
            connection.close()

    return Reranker(RerankConfig(MODEL), score_pairs, lambda *_: None)


def scorer_handler(scorer, credential):
    expected = "Bearer " + token(credential)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def log_message(self, *args):
            # No request target, headers, query, evidence, or model exceptions.
            pass

        def respond(self, status, value):
            body = json.dumps(value, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/healthz":
                self.respond(200, {"ready": True, "model": MODEL})
            else:
                self.respond(404, {"error": "not_found"})

        def do_POST(self):
            if self.path != PATH:
                self.respond(404, {"error": "not_found"})
                return
            auth = self.headers.get_all("Authorization", [])
            if len(auth) != 1 or not compare_digest(auth[0].encode("latin1"), expected.encode("ascii")):
                self.respond(401, {"error": "unauthorized"})
                return
            lengths = self.headers.get_all("Content-Length", [])
            if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,7}", lengths[0])
                    or not 0 < int(lengths[0]) <= MAX_BODY or self.headers.get("Transfer-Encoding")
                    or self.headers.get_content_type() != "application/json"):
                self.respond(400, {"error": "invalid_request"})
                return
            try:
                body = self.rfile.read(int(lengths[0]))
                if len(body) != int(lengths[0]):
                    raise ValueError("truncated request")
                pairs = request_pairs(json.loads(body))
            except (ValueError, OSError, RecursionError):
                self.respond(400, {"error": "invalid_request"})
                return
            try:
                scores = checked_scores(scorer(pairs), len(pairs))
            except Exception:
                self.respond(503, {"error": "model_unavailable"})
                return
            self.respond(200, {"model": MODEL, "scores": scores})

    return Handler


def local_model(directory):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    for name, digest in HASHES.items():
        with (directory / name).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("unverified cross-encoder artifact")
    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=384, strategy="longest_first")
    tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    ort.disable_telemetry_events()
    session = ort.InferenceSession(str(directory / "model.onnx"), sess_options=options,
                                   providers=["CPUExecutionProvider"])
    names = {item.name for item in session.get_inputs()}
    if not {"attention_mask", "input_ids"} <= names <= {"attention_mask", "input_ids", "token_type_ids"}:
        raise ValueError("invalid model input signature")
    if {output.name for output in session.get_outputs()} != {"logits"}:
        raise ValueError("invalid model output signature")

    def score(pairs):
        batch = tokenizer.encode_batch(pairs)
        fields = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
        inputs = {name: np.asarray([getattr(item, fields[name]) for item in batch], dtype=np.int64)
                  for name in names}
        result, = session.run(["logits"], inputs)
        if result.shape not in ((len(pairs),), (len(pairs), 1)):
            raise ValueError("invalid model score shape")
        return checked_scores([float(x) for x in result.reshape(-1)], len(pairs))

    # Prove the pinned model actually scores before /healthz becomes reachable.
    score([("copper", "copper")])
    return score


def main():
    credential = token(os.environ.get("FOUNDRY_RERANK_TOKEN"))
    scorer = local_model(Path("/models"))
    port = int(os.environ.get("FOUNDRY_RERANK_PORT", "8001"))
    with HTTPServer(("0.0.0.0", port), scorer_handler(scorer, credential)) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
