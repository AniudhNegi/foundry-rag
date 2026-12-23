"""Opt-in private Azure Video Indexer transport with exact disposable-account scope."""
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from hashlib import sha256
import json
import re
from secrets import token_hex
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from ..azure_models import _NoRedirect
from ..contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest
from .provider_retry import retry_after_seconds
from ..operations import note_provider_http_failure

_RESOURCE = re.compile(r"/subscriptions/[a-f0-9-]{36}/resourceGroups/[A-Za-z0-9_.()-]{1,90}/providers/Microsoft.VideoIndexer/accounts/([a-z0-9-]{3,50})")
_GUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_MAX_BYTES = 64 * 1024 * 1024
_MAX_MS = 20 * 60 * 1000
ARM_API_VERSION = "2025-04-01"
PROVIDER_VERSION = f"arm-{ARM_API_VERSION}"


class VideoIndexerError(RuntimeError):
    def __init__(self, message, *, status=None, retry_after=0, transient=False):
        super().__init__(message)
        self.status, self.retry_after, self.transient = status, retry_after, transient


class VideoIndexerPending(VideoIndexerError):
    pass


def _wire(method, url, headers, body):
    request = Request(url, headers=headers, data=body, method=method)
    try:
        with build_opener(_NoRedirect()).open(request, timeout=30) as response:
            raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError
            return response.status, json.loads(raw) if raw else None
    except HTTPError as error:
        hint = retry_after_seconds(error.headers)
        error.close()
        raise VideoIndexerError("Video Indexer rejected request", status=error.code, retry_after=hint) from None
    except (URLError, TimeoutError, OSError):
        raise VideoIndexerError("Video Indexer request could not complete", transient=True) from None
    except (ValueError, RecursionError):
        raise VideoIndexerError("invalid Video Indexer response") from None


def time_ms(value, *, end=False):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,2}:[0-5][0-9]:[0-5][0-9](?:\.[0-9]{1,7})?", value):
        raise ValueError("invalid provider timeline")
    h, m, s = value.split(":")
    count = (Decimal(h) * 3600 + Decimal(m) * 60 + Decimal(s)) * 1000
    return int(count.to_integral_value(rounding=ROUND_CEILING if end else ROUND_FLOOR))


def timeline_chunks(source, payload, video_id, provider_version):
    """Use provider source-time intervals (not UI adjusted times or invented frames)."""
    if (not isinstance(source, SourceVersion) or source.modality is not Modality.VIDEO
            or source.state is not SourceState.STAGED):
        raise ValueError("expected video source")
    try:
        if payload["state"] != "Processed" or payload["id"] != video_id:
            raise ValueError
        video, = payload["videos"]
        if video["id"] != video_id:
            raise ValueError
        insights = video["insights"]
        duration = time_ms(insights["duration"]["time"], end=True)
        if not 1 <= duration <= _MAX_MS:
            raise ValueError
        rows = []

        def instances(row):
            items = row["instances"]
            if not isinstance(items, list) or len(items) > 1024:
                raise ValueError
            for item in items:
                start, end = time_ms(item["start"]), time_ms(item["end"], end=True)
                if not 0 <= start < end <= duration:
                    raise ValueError
                yield start, end

        for name, track in (("transcript", "narration"), ("ocr", "ocr")):
            items = insights.get(name, [])
            if not isinstance(items, list) or len(items) > 4096:
                raise ValueError
            for item in items:
                text = item["text"]
                if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                    raise ValueError
                for start, end in instances(item):
                    # OCR anchor is the provider-reported start of an observation, not a fabricated keyframe.
                    rows.append((track, start, end, None if track == "narration" else start, text))
                    if len(rows) > 4096:
                        raise ValueError

        shots = insights.get("shots", [])
        if not isinstance(shots, list) or len(shots) > 1024:
            raise ValueError
        for shot in shots:
            tags = shot.get("tags", [])
            frames = shot.get("keyFrames", [])
            if (not isinstance(tags, list) or len(tags) > 16 or any(not isinstance(v, str) or not 1 <= len(v) <= 80 for v in tags)
                    or not isinstance(frames, list) or len(frames) > 128):
                raise ValueError
            for start, end in instances(shot):
                matching = [frame for keyframe in frames for frame, _ in instances(keyframe) if start <= frame < end]
                if matching and tags:
                    rows.append(("scene", start, end, min(matching), "Provider shot tags: " + ", ".join(tags)))
                if len(rows) > 4096:
                    raise ValueError
        ordered = sorted(set(rows), key=lambda row: (row[1], row[2], row[0], row[3] or 0, row[4]))
        return tuple(Chunk(Citation(source, start_ms=start, end_ms=end, video_track=track, frame_ms=frame),
                           i, text, "video-indexer-" + track + ":" + provider_version, "source-timeline-v1")
                     for i, (track, start, end, frame, text) in enumerate(ordered))
    except (KeyError, ValueError, TypeError, InvalidOperation, OverflowError):
        raise VideoIndexerError("Video Indexer timeline does not match the pinned source") from None


class AzureVideoIndexer:
    """Do not issue a second indexing upload after an ambiguous paid submission."""
    def __init__(self, resource_id, account_id, location, get_arm_token, checkpoints, *, wire=_wire):
        match = _RESOURCE.fullmatch(resource_id) if isinstance(resource_id, str) else None
        if (not match or not _GUID.fullmatch(account_id) or not re.fullmatch(r"[a-z0-9]{3,24}", location)):
            raise ValueError("expected a pinned Video Indexer ARM account and private data endpoint")
        self.resource_id, self.account_id = resource_id, account_id
        self.get_arm_token, self.checkpoints, self.wire = get_arm_token, checkpoints, wire
        self.arm = "https://management.azure.com" + resource_id + f"/generateAccessToken?api-version={ARM_API_VERSION}"
        self.base = f"https://{match[1]}.api.videoindexer.ai/{location}/Accounts/{account_id}/Videos"

    def _request(self, method, url, headers, body):
        # Emit only the provider HTTP status and bounded retry hint, never the
        # scoped token, URL, response body or raw video. In particular the
        # submit caller still converts a failure to a terminal ambiguous write.
        try:
            status, payload = self.wire(method, url, headers, body)
        except VideoIndexerError as error:
            note_provider_http_failure(error.status, error.retry_after)
            raise
        note_provider_http_failure(status, None)
        return status, payload

    def token(self, *, video_id=None):
        request = {"permissionType": "Reader" if video_id else "Contributor", "scope": "Video" if video_id else "Account"}
        if video_id:
            request["videoId"] = video_id
        try:
            token = self.get_arm_token()
        except Exception:
            raise VideoIndexerError("ARM token unavailable") from None
        if not isinstance(token, str) or not token or not token.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in token):
            raise VideoIndexerError("invalid ARM token")
        status, payload = self._request("POST", self.arm, {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                                    json.dumps(request).encode())
        access = payload.get("accessToken") if isinstance(payload, dict) else None
        if (status != 200 or not isinstance(access, str) or not 1 <= len(access) <= 8192 or not access.isascii()
                or any(ord(c) < 33 or ord(c) == 127 for c in access)):
            raise VideoIndexerError("invalid scoped Video Indexer token")
        return access

    def read(self, raw, *, source_scope):
        if not isinstance(raw, bytes) or not 12 <= len(raw) <= _MAX_BYTES or raw[4:8] != b"ftyp" or not re.fullmatch(r"[a-f0-9]{64}", source_scope):
            raise ValueError("invalid bounded MP4 input")
        key = digest("vi-source-v1", source_scope, sha256(raw).hexdigest(), self.resource_id, self.base)
        receipt = self.checkpoints.load(key)
        intent_key = digest("vi-intent", key)
        if receipt is None and self.checkpoints.load(intent_key) is not None:
            # Old and ambiguous submit intents remain immutable. If another
            # worker just committed its receipt, polling that receipt is safe.
            receipt = self.checkpoints.load(key)
            if receipt is None:
                raise VideoIndexerError("prior video upload is unconfirmed", transient=True, retry_after=15)
        if receipt is None:
            # Token acquisition cannot start indexing. Complete it before the
            # create-only write fence so a failed token request cannot strand
            # a new source with an unconfirmed upload that never happened.
            # Concurrent token requests may occur; only the intent winner can
            # submit, exactly as before. Prior intents are never cleared.
            token = self.token()
            nonce = token_hex(16).encode("ascii")
            if self.checkpoints.save(intent_key, nonce) != nonce:
                receipt = self.checkpoints.load(key)
                if receipt is None:
                    raise VideoIndexerError("prior video upload is unconfirmed", transient=True, retry_after=15)
            else:
                boundary = "foundry-" + token_hex(16)
                body = (f'--{boundary}\r\nContent-Disposition: form-data; name="fileName"; filename="synthetic.mp4"\r\n'
                        f'Content-Type: video/mp4\r\n\r\n').encode() + raw + f'\r\n--{boundary}--\r\n'.encode()
                url = self.base + "?" + urlencode({"accessToken": token, "name": key, "externalId": key,
                                                     "privacy": "Private", "streamingPreset": "NoStreaming"})
                try:
                    code, payload = self._request("POST", url, {"Content-Type": "multipart/form-data; boundary=" + boundary}, body)
                except VideoIndexerError:
                    raise VideoIndexerError("video submit failed or was ambiguous; a repeat submit is forbidden") from None
                video_id = payload.get("id") if isinstance(payload, dict) else None
                if code not in (200, 201, 202) or not isinstance(video_id, str) or not _ID.fullmatch(video_id):
                    raise VideoIndexerError("video indexing not acknowledged")
                receipt = self.checkpoints.save(key, video_id.encode("ascii"))
        try:
            video_id = receipt.decode("ascii")
            if not _ID.fullmatch(video_id):
                raise ValueError
        except (ValueError, UnicodeError, AttributeError):
            raise VideoIndexerError("invalid video receipt") from None
        url = self.base + "/" + video_id + "/Index?" + urlencode({"accessToken": self.token(video_id=video_id),
                                                                   "includeSummarizedInsights": "false"})
        code, payload = self._request("GET", url, {}, None)
        if code != 200 or not isinstance(payload, dict) or payload.get("id") != video_id:
            raise VideoIndexerError("video index did not match its receipt")
        if (not isinstance(payload.get("accountId"), str) or payload["accountId"].lower() != self.account_id
                or not isinstance(payload.get("privacyMode"), str) or payload["privacyMode"].lower() != "private"):
            raise VideoIndexerError("video indexing did not preserve private mode")
        if payload.get("state") in {"Uploaded", "Processing"}:
            raise VideoIndexerPending("video indexing pending", transient=True, retry_after=30)
        if payload.get("state") != "Processed":
            raise VideoIndexerError("video indexing failed")
        return video_id, payload
