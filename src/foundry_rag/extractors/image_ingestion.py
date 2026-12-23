"""Bounded PNG evidence with distinct OCR and visual-description provenance."""

from dataclasses import dataclass
from math import isfinite
from struct import unpack
import zlib

from ..contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest

_PNG = b'\x89PNG\r\n\x1a\n'
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_REGIONS = 256
_MAX_PIXELS = 12_000_000
_TYPES = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}


def png_dimensions(raw):
    """Bound the file and identify its raw, unrotated pixel space before any decoder."""
    if not isinstance(raw, bytes) or not 45 <= len(raw) <= MAX_IMAGE_BYTES or not raw.startswith(_PNG):
        raise ValueError('expected a bounded PNG image')
    size, kind, width, height, depth, color, comp, filt, interlace, checksum = unpack('>I4sIIBBBBBI', raw[8:33])
    if (size != 13 or kind != b'IHDR' or checksum != zlib.crc32(raw[12:29])
            or not 1 <= width <= 4096 or not 1 <= height <= 4096 or width * height > _MAX_PIXELS
            or depth not in _TYPES.get(color, ()) or comp != 0 or filt != 0 or interlace not in (0, 1)):
        raise ValueError('unsupported or oversized PNG header')
    # Check chunk framing and CRC without inflating or rendering image bytes.
    at, count, idat = 33, 0, False
    while at < len(raw):
        count += 1
        if count > 2048 or at + 12 > len(raw):
            raise ValueError('invalid PNG chunk framing')
        length, tag = unpack('>I4s', raw[at:at + 8])
        end = at + 12 + length
        if end > len(raw) or tag in {b'IHDR', b'acTL', b'fcTL', b'fdAT'}:
            raise ValueError('unsupported PNG chunk')
        if unpack('>I', raw[end - 4:end])[0] != zlib.crc32(memoryview(raw)[at + 4:end - 4]):
            raise ValueError('invalid PNG checksum')
        idat = idat or (tag == b'IDAT' and length > 0)
        if tag == b'IEND':
            if length == 0 and end == len(raw) and idat:
                return width, height
            break
        at = end
    raise ValueError('PNG image is incomplete')


@dataclass(frozen=True)
class Region:
    """One provider's normalized top-left-origin rectangle, not a client citation."""
    text: str
    box: tuple

    def __post_init__(self):
        if (not isinstance(self.text, str) or not self.text.strip() or len(self.text) > 1600
                or any(ord(c) < 32 and c not in '\n\t' or 0xD800 <= ord(c) <= 0xDFFF for c in self.text)):
            raise ValueError('invalid image region text')
        if (not isinstance(self.box, tuple) or len(self.box) != 4
                or any(type(v) not in (int, float) or not isfinite(v) for v in self.box)):
            raise ValueError('invalid normalized image region')
        x0, y0, x1, y1 = self.box
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise ValueError('image rectangle must be normalized and ordered')


@dataclass(frozen=True)
class ImageRegions:
    width: int
    height: int
    regions: tuple

    def __post_init__(self):
        if (type(self.width) is not int or type(self.height) is not int
                or not 1 <= self.width <= 4096 or not 1 <= self.height <= 4096
                or self.width * self.height > _MAX_PIXELS or not isinstance(self.regions, tuple)
                or len(self.regions) > MAX_REGIONS or any(not isinstance(r, Region) for r in self.regions)):
            raise ValueError('invalid or unbounded image provider output')


def from_vision(record):
    """Accept only the local OCR wire format; never reinterpret it as visual description."""
    if not isinstance(record, dict) or set(record) != {'width', 'height', 'lines'}:
        raise ValueError('invalid OCR response')
    rows = record['lines']
    if not isinstance(rows, list) or len(rows) > MAX_REGIONS:
        raise ValueError('invalid OCR regions')
    regions = []
    for item in rows:
        if not isinstance(item, dict) or set(item) != {'text', 'box'} or not isinstance(item['box'], list):
            raise ValueError('invalid OCR region')
        regions.append(Region(item['text'], tuple(item['box'])))
    return ImageRegions(record['width'], record['height'], tuple(regions))


def image_chunks(source, raw, *, ocr, describe, ocr_version, visual_version):
    """Bound trusted adapters separately and produce provenance-preserving image evidence."""
    if (not isinstance(source, SourceVersion) or source.modality is not Modality.IMAGE
            or source.state is not SourceState.STAGED):
        raise ValueError('expected a staged image source')
    if any(not isinstance(v, str) or not v.strip() or len(v) > 120 or any(ord(c) < 32 for c in v)
           for v in (ocr_version, visual_version)):
        raise ValueError('both provenance provider versions must be pinned')
    width, height = png_dimensions(raw)
    evidence, seen = [], set()
    for kind, version, adapter, prefix in (
            ('ocr', ocr_version, ocr, 'Image OCR (transcribed text):'),
            ('visual_description', visual_version, describe, 'Image visual description (inferred):')):
        result = adapter(raw)
        if not isinstance(result, ImageRegions) or (result.width, result.height) != (width, height):
            raise ValueError('image provider used a different pixel space')
        ordered = sorted(result.regions, key=lambda r: (r.box[1], r.box[0], r.box, r.text))
        for region in ordered:
            box = tuple(float(v) + 0.0 for v in region.box)
            text = region.text.strip()
            key = kind, box, text
            if key in seen:
                continue
            seen.add(key)
            cite = Citation(source, box=box, image_width=width, image_height=height, image_provenance=kind)
            evidence.append(Chunk(cite, len(evidence), f'{prefix}\n{text}', kind + ':' + version,
                                  'image-regions-v1', parent_id=digest(source.key, kind)))
    return tuple(evidence)


def ingest_image(source, raw, *, ocr, describe, ocr_version, visual_version,
                 catalog, blob_writer, search_writer, embed, expected_revision):
    """Publish complete image regions via the existing authorization/catalog manifest contract."""
    from ..document_flow import ingest_document
    from ..operations import operation
    with operation("extract", version=source.key):
        chunks = image_chunks(source, raw, ocr=ocr, describe=describe,
                              ocr_version=ocr_version, visual_version=visual_version)
    return ingest_document(source, chunks, catalog=catalog, blob_writer=blob_writer,
                           search_writer=search_writer, embed=embed, expected_revision=expected_revision)


def checkpointed_visual(source, raw, *, provider, provider_version, checkpoints):
    """Use the first acknowledged visual result for these exact bytes/version/ACL."""
    import json
    from hashlib import sha256
    width, height = png_dimensions(raw)
    key = digest("image-visual-v1", source.key, source.access_policy_id, sha256(raw).hexdigest(), provider_version)
    saved = checkpoints.load(key)
    if saved is None:
        result = provider(raw)
        if not isinstance(result, ImageRegions) or (result.width, result.height) != (width, height):
            raise ValueError("visual provider returned a different pixel space")
        proposal = json.dumps({"key": key, "width": width, "height": height,
                               "regions": [{"text": row.text, "box": row.box} for row in result.regions]},
                              separators=(",", ":")).encode()
        saved = checkpoints.save(key, proposal)
    try:
        row = json.loads(saved)
        if (set(row) != {"key", "width", "height", "regions"} or row["key"] != key
                or (row["width"], row["height"]) != (width, height) or not isinstance(row["regions"], list)
                or len(row["regions"]) > MAX_REGIONS):
            raise ValueError
        regions = tuple(Region(item["text"], tuple(item["box"])) for item in row["regions"])
        return ImageRegions(width, height, regions)
    except (TypeError, KeyError, ValueError, RecursionError):
        raise ValueError("visual checkpoint does not match the pinned image") from None
