"""Keyless, bounded Document Intelligence Read for immutable PNG pixel regions."""
from base64 import b64encode
from hashlib import sha256
import json
import math
import re
from secrets import token_hex
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from ..azure_models import _NoRedirect
from ..contracts import digest
from ..extractors.image_ingestion import ImageRegions, Region, MAX_REGIONS, png_dimensions
from .provider_retry import retry_after_seconds

_API = "2024-11-30"
_MODEL = "prebuilt-read"
_ENDPOINT = re.compile(r"https://[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.cognitiveservices\.azure\.com/?")
_MAX_RESPONSE = 2 * 1024 * 1024


class OCRError(RuntimeError):
    def __init__(self, message, *, status=None, retry_after=0, transient=False):
        super().__init__(message)
        self.status, self.retry_after, self.transient = status, retry_after, transient


def _wire(method, url, token, body):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with build_opener(_NoRedirect()).open(request, timeout=20) as response:
            raw = response.read(_MAX_RESPONSE + 1)
            if len(raw) > _MAX_RESPONSE:
                raise ValueError
            return response.status, dict(response.headers), json.loads(raw) if raw else None
    except HTTPError as error:
        delay = retry_after_seconds(error.headers)
        error.close()
        raise OCRError("OCR provider rejected request", status=error.code, retry_after=delay) from None
    except (URLError, TimeoutError, OSError):
        raise OCRError("OCR request could not complete", transient=True) from None
    except (ValueError, RecursionError):
        raise OCRError("OCR returned invalid response") from None


def pixel_regions(payload, width, height):
    """Accept one raw image pixel coordinate system; never guess scaled/rotated bounds."""
    try:
        result = payload["analyzeResult"]
        if result["apiVersion"] != _API or result["modelId"] != _MODEL:
            raise ValueError
        page, = result["pages"]
        if (page["pageNumber"], page["unit"], page["width"], page["height"]) != (1, "pixel", width, height):
            raise ValueError
        lines = page.get("lines", [])
        if not isinstance(lines, list) or len(lines) > MAX_REGIONS:
            raise ValueError
        regions = []
        for line in lines:
            poly = line["polygon"]
            if (not isinstance(poly, list) or len(poly) != 8 or any(type(n) not in (float, int) or not math.isfinite(n) for n in poly)):
                raise ValueError
            xs, ys = poly[::2], poly[1::2]
            box = (min(xs) / width, min(ys) / height, max(xs) / width, max(ys) / height)
            regions.append(Region(line["content"], box))
        return ImageRegions(width, height, tuple(regions))
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError):
        raise OCRError("OCR result did not match the pinned PNG coordinates") from None


class AzureDocumentOCR:
    """Persist the exact accepted operation before polling; never repeat ambiguous submits."""

    def __init__(self, endpoint, get_token, checkpoints, *, wire=_wire):
        if not isinstance(endpoint, str) or not _ENDPOINT.fullmatch(endpoint):
            raise ValueError("expected a fixed Document Intelligence HTTPS resource")
        self.endpoint = endpoint.rstrip("/")
        self.get_token, self.checkpoints, self.wire = get_token, checkpoints, wire
        route = self.endpoint + "/documentintelligence/documentModels/" + _MODEL
        self.submit = route + ":analyze?_overload=analyzeDocument&api-version=" + _API
        self.operation = re.compile(re.escape(route) + r"/analyzeResults/[a-fA-F0-9-]{36}\?api-version=" + re.escape(_API))

    def _token(self):
        try:
            token = self.get_token()
        except Exception:
            raise OCRError("OCR Entra token unavailable") from None
        if not isinstance(token, str) or not token or not token.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in token):
            raise OCRError("invalid OCR Entra token")
        return token

    def _uri(self, raw):
        try:
            result = raw.decode("ascii") if isinstance(raw, bytes) else raw
            if not isinstance(result, str) or not self.operation.fullmatch(result):
                raise ValueError
            return result
        except (ValueError, UnicodeError):
            raise OCRError("OCR operation location does not match the configured endpoint") from None

    def read(self, raw, *, source_scope):
        width, height = png_dimensions(raw)
        if len(raw) > 4 * 1024 * 1024 or not re.fullmatch(r"[a-f0-9]{64}", source_scope):
            raise ValueError("invalid bounded OCR scope")
        key = digest("ocr-operation-v1", source_scope, sha256(raw).hexdigest(), self.endpoint, _API, _MODEL)
        receipt = self.checkpoints.load(key)
        if receipt is None:
            intent = digest("ocr-intent", key)
            nonce = token_hex(16).encode("ascii")
            if self.checkpoints.save(intent, nonce) != nonce:
                receipt = self.checkpoints.load(key)
                if receipt is None:
                    # An earlier submit may have been accepted but its receipt was lost.
                    # Never start a second paid operation for this immutable source.
                    raise OCRError("prior OCR submission is unconfirmed", transient=True, retry_after=3)
            else:
                token = self._token()
                body = json.dumps({"base64Source": b64encode(raw).decode("ascii")}).encode()
                try:
                    status, headers, _ = self.wire("POST", self.submit, token, body)
                except OCRError:
                    raise OCRError("OCR submit failed or was ambiguous; a second submit is forbidden") from None
                prior = {k.lower(): v for k, v in headers.items()}
                if status != 202:
                    raise OCRError("OCR submission not acknowledged")
                uri = self._uri(prior.get("operation-location"))
                receipt = self.checkpoints.save(key, uri.encode("ascii"))
        uri = self._uri(receipt)
        code, headers, payload = self.wire("GET", uri, self._token(), None)
        if code != 200 or not isinstance(payload, dict):
            raise OCRError("OCR poll not acknowledged")
        if payload.get("status") in ("notStarted", "running"):
            raise OCRError("OCR operation pending", transient=True,
                           retry_after=max(3, retry_after_seconds(headers)))
        if payload.get("status") != "succeeded":
            raise OCRError("OCR operation failed")
        return pixel_regions(payload, width, height)
