"""Version-pinned timeline evidence for separately retryable video tracks."""

from dataclasses import dataclass
from hashlib import sha256
import json

from ..contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest

_MAX_BYTES = 64 * 1024 * 1024
_MAX_DURATION_MS = 20 * 60 * 1000
_MAX_CHECKPOINT_BYTES = 128 * 1024
_MAX_PER_TRACK_WINDOW = 32
_MAX_CHUNKS = 4096


@dataclass(frozen=True)
class Observation:
    """Extractor-relative offsets within one half-open source window."""

    track: str
    start_ms: int
    end_ms: int
    text: str
    frame_ms: int | None = None

    def __post_init__(self):
        if (self.track not in ("narration", "ocr", "scene")
                or type(self.start_ms) is not int or type(self.end_ms) is not int
                or not 0 <= self.start_ms < self.end_ms
                or not isinstance(self.text, str) or not self.text.strip() or len(self.text) > 1000
                or any((ord(c) < 32 and c not in "\n\t") or 0xD800 <= ord(c) <= 0xDFFF for c in self.text)):
            raise ValueError("invalid video observation")
        if self.track == "narration":
            if self.frame_ms is not None:
                raise ValueError("narration cannot have a frame")
        elif type(self.frame_ms) is not int or not self.start_ms <= self.frame_ms < self.end_ms:
            raise ValueError("visual observation requires an in-range frame")


def _rows(observations, stream, span):
    if not isinstance(observations, (list, tuple)) or len(observations) > _MAX_PER_TRACK_WINDOW:
        raise ValueError("video observation count exceeds window budget")
    rows = set()
    for obs in observations:
        if (not isinstance(obs, Observation) or obs.end_ms > span
                or (obs.track == "narration") != (stream == "narration")):
            raise ValueError("video observation is outside its track or window")
        rows.add((obs.track, obs.start_ms, obs.end_ms, obs.frame_ms, obs.text.strip()))
    return sorted(rows)


def _decode(data, key, stream, span):
    if not isinstance(data, bytes) or not 1 <= len(data) <= _MAX_CHECKPOINT_BYTES:
        raise ValueError("invalid video checkpoint size")
    try:
        payload = json.loads(data)
        if (not isinstance(payload, dict) or payload.keys() != {"key", "rows"}
                or payload["key"] != key or not isinstance(payload["rows"], list)
                or len(payload["rows"]) > _MAX_PER_TRACK_WINDOW):
            raise ValueError
        return _rows([Observation(kind, start, end, text, frame)
                      for kind, start, end, frame, text in payload["rows"]], stream, span)
    except (ValueError, TypeError, RecursionError):
        raise ValueError("video checkpoint does not match its pinned window and track") from None


def video_chunks(source, video, *, duration_ms, inspect_visual, transcribe, checkpoints,
                 visual_version, narration_version, window_ms=12000):
    """Project both extractors onto source time using the same immutable media bytes.

    Extractors are separately configured trusted adapters called with the exact media
    bytes and a bounded source interval. They return only relative evidence, not a
    source identity, URL, or absolute offset. An empty completed track is checkpointed.
    """
    if (not isinstance(source, SourceVersion) or source.modality is not Modality.VIDEO
            or source.state is not SourceState.STAGED or not isinstance(video, bytes)
            or not 1 <= len(video) <= _MAX_BYTES or type(duration_ms) is not int
            or not 1 <= duration_ms <= _MAX_DURATION_MS or type(window_ms) is not int
            or not 1000 <= window_ms <= 12000):
        raise ValueError("expected a bounded staged video")
    versions = (visual_version, narration_version)
    if any(not isinstance(v, str) or not 1 <= len(v) <= 80 or not v.isascii()
           or not all(c.isalnum() or c in ".-_" for c in v) for v in versions):
        raise ValueError("invalid video extractor version")
    checksum = sha256(video).hexdigest()
    result = []
    for start in range(0, duration_ms, window_ms):
        end = min(start + window_ms, duration_ms)
        for track, version, extract in (("visual", visual_version, inspect_visual),
                                        ("narration", narration_version, transcribe)):
            key = digest("video-checkpoint-v1", source.key, source.access_policy_id, checksum,
                         duration_ms, window_ms, start, end, track, version)
            data = checkpoints.load(key)
            if data is None:
                rows = _rows(extract(video, start, end), track, end - start)
                proposal = json.dumps({"key": key, "rows": rows}, ensure_ascii=False,
                                      separators=(",", ":")).encode("utf-8")
                if len(proposal) > _MAX_CHECKPOINT_BYTES:
                    raise ValueError("video checkpoint exceeds result budget")
                data = checkpoints.save(key, proposal)
            for kind, begin, finish, frame, text in _decode(data, key, track, end - start):
                if len(result) == _MAX_CHUNKS:
                    raise ValueError("video source exceeds evidence budget")
                cite = Citation(source, start_ms=start + begin, end_ms=start + finish,
                                video_track=kind, frame_ms=None if frame is None else start + frame)
                result.append(Chunk(cite, len(result), text, "video-" + track + ":" + version,
                                    "source-timeline-v1", parent_id=key))
    return tuple(result)


def ingest_video(source, video, *, catalog, blob_writer, search_writer, embed, expected_revision, **options):
    """Use normal gated publication and versioned text previews for video evidence."""
    from ..document_flow import ingest_document
    from ..operations import operation
    with operation("extract", version=source.key):
        chunks = video_chunks(source, video, **options)
    return ingest_document(source, chunks, catalog=catalog,
                           blob_writer=blob_writer, search_writer=search_writer,
                           embed=embed, expected_revision=expected_revision)
