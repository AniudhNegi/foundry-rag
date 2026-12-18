"""Validated, provider-independent source, citation, chunk and job records."""

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import math
import re


class Modality(str, Enum):
    PDF = "pdf"
    TEXT = "text"
    CODE = "code"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"


class SourceState(str, Enum):
    STAGED = "staged"
    ACTIVE = "active"
    REVOKED = "revoked"
    DELETED = "deleted"


class JobState(str, Enum):
    QUEUED = "queued"
    EXTRACTING = "extracting"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


SOURCE_TRANSITIONS = {
    SourceState.STAGED: {SourceState.ACTIVE, SourceState.REVOKED, SourceState.DELETED},
    SourceState.ACTIVE: {SourceState.REVOKED, SourceState.DELETED},
    SourceState.REVOKED: {SourceState.DELETED},
    SourceState.DELETED: set(),
}


def digest(*parts):
    payload = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def require_text(value, field):
    if not isinstance(value, str) or not value.strip() or any(
        ord(char) < 32 for char in value
    ):
        raise ValueError(f"{field} must be a nonempty, single-line string")


def integer_at_least(value, minimum):
    return type(value) is int and value >= minimum


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


@dataclass(frozen=True)
class SourceVersion:
    tenant_id: str
    source_id: str
    version: str
    access_policy_id: str
    modality: Modality
    state: SourceState = SourceState.STAGED

    def __post_init__(self):
        for name in ("tenant_id", "source_id", "version", "access_policy_id"):
            require_text(getattr(self, name), name)
        if not isinstance(self.modality, Modality) or not isinstance(self.state, SourceState):
            raise ValueError("invalid source modality or state")

    @property
    def key(self):
        return digest(self.tenant_id, self.source_id, self.version)

    def can_transition_to(self, target):
        return isinstance(target, SourceState) and target in SOURCE_TRANSITIONS[self.state]


@dataclass(frozen=True)
class Citation:
    """Physical pages and lines are one-based; media coordinates are milliseconds."""

    source: SourceVersion
    page: int = None
    line_start: int = None
    line_end: int = None
    path: str = None
    commit: str = None
    box: tuple = None
    start_ms: int = None
    end_ms: int = None
    image_width: int = None
    image_height: int = None
    image_provenance: str = None
    video_track: str = None
    frame_ms: int = None

    def __post_init__(self):
        if not isinstance(self.source, SourceVersion):
            raise ValueError("citation requires a valid source")
        actual = {
            name for name in (
                "page", "line_start", "line_end", "path", "commit", "box",
                "start_ms", "end_ms",
            ) if getattr(self, name) is not None
        }
        required = {
            Modality.PDF: {"page"},
            Modality.TEXT: {"line_start", "line_end"},
            Modality.CODE: {"path", "commit", "line_start", "line_end"},
            Modality.IMAGE: {"box"},
            Modality.AUDIO: {"start_ms", "end_ms"},
            Modality.VIDEO: {"start_ms", "end_ms"},
        }[self.source.modality]
        if actual != required:
            raise ValueError("coordinates do not match the modality")
        if "page" in required and not integer_at_least(self.page, 1):
            raise ValueError("PDF page must be one-based")
        if "line_start" in required and not (
            integer_at_least(self.line_start, 1)
            and integer_at_least(self.line_end, self.line_start)
        ):
            raise ValueError("invalid line range")
        if "path" in required:
            require_text(self.path, "path")
            if "\\" in self.path or ":" in self.path or any(
                part in ("", ".", "..") for part in self.path.split("/")
            ):
                raise ValueError("code path must be repository-relative")
            if not isinstance(self.commit, str) or not re.fullmatch(
                r"[0-9a-f]{40}|[0-9a-f]{64}", self.commit
            ):
                raise ValueError("code citation requires a full lowercase commit hash")
        if "box" in required:
            if not isinstance(self.box, tuple) or len(self.box) != 4 or not all(
                finite_number(v) for v in self.box
            ):
                raise ValueError("image rectangle must have four finite numbers")
            x0, y0, x1, y1 = self.box
            if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
                raise ValueError("image rectangle must be normalized and ordered")
        image_meta = (self.image_width, self.image_height, self.image_provenance)
        if any(value is not None for value in image_meta) and (
                self.source.modality is not Modality.IMAGE
                or not integer_at_least(self.image_width, 1) or not integer_at_least(self.image_height, 1)
                or self.image_width > 4096 or self.image_height > 4096
                or self.image_provenance not in {"ocr", "visual_description"}):
            raise ValueError("invalid image evidence metadata")
        if "start_ms" in required and not (
            integer_at_least(self.start_ms, 0)
            and integer_at_least(self.end_ms, self.start_ms + 1)
        ):
            raise ValueError("invalid media interval")
        if self.video_track is not None or self.frame_ms is not None:
            if self.source.modality is not Modality.VIDEO:
                raise ValueError("video evidence requires a video source")
            if self.video_track == "narration":
                if self.frame_ms is not None:
                    raise ValueError("narration does not have a keyframe")
            elif (self.video_track not in ("scene", "ocr")
                  or not integer_at_least(self.frame_ms, self.start_ms)
                  or self.frame_ms >= self.end_ms):
                raise ValueError("visual evidence requires a frame inside its source interval")

    @property
    def key(self):
        box = tuple(float(value) + 0.0 for value in self.box) if self.box else None
        fields = (self.source.key, self.page, self.line_start, self.line_end, self.path,
                  self.commit, box, self.start_ms, self.end_ms)
        if self.video_track is not None:
            return digest(*fields, self.video_track, self.frame_ms)
        if self.image_provenance is not None:
            return digest(*fields, self.image_width, self.image_height, self.image_provenance)
        return digest(*fields)


@dataclass(frozen=True)
class Chunk:
    citation: Citation
    ordinal: int
    text: str
    extractor_version: str
    chunker_version: str
    parent_id: str = None
    embedding_deployment: str = None

    def __post_init__(self):
        if not isinstance(self.citation, Citation) or not integer_at_least(self.ordinal, 0):
            raise ValueError("chunk requires a citation and nonnegative ordinal")
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("chunk text must be nonempty")
        for name in ("extractor_version", "chunker_version"):
            require_text(getattr(self, name), name)
        for name in ("parent_id", "embedding_deployment"):
            value = getattr(self, name)
            if value is not None:
                require_text(value, name)

    @property
    def content_hash(self):
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def key(self):
        return digest(
            self.citation.key, self.ordinal, self.content_hash, self.extractor_version,
            self.chunker_version,
        )


@dataclass(frozen=True)
class IngestionJob:
    source: SourceVersion
    pipeline_version: str
    state: JobState = JobState.QUEUED
    attempt: int = 0

    def __post_init__(self):
        require_text(self.pipeline_version, "pipeline_version")
        if not isinstance(self.source, SourceVersion) or not isinstance(self.state, JobState):
            raise ValueError("job requires a valid source and state")
        if not integer_at_least(self.attempt, 0):
            raise ValueError("invalid attempt")

    @property
    def key(self):
        return digest(self.source.key, self.pipeline_version)
