"""Bounded audio segmentation, durable timing checkpoints and exact playable citations."""

from dataclasses import dataclass
import hashlib
import io
import json
import struct
import wave

from ..providers.azure_blob import MAX_AUDIO_PREVIEW_BYTES
from ..contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest, require_text

_RATE = 16000
_FRAME = 2
MAX_WAVE_BYTES = 20 * 1024 * 1024
MAX_SEGMENT_MS = 12000
_MAX_AUDIO_CHUNKS = 4096
_MAX_UTTERANCES = 64


def pcm(raw, *, limit=MAX_WAVE_BYTES):
    if (not isinstance(raw, bytes) or not 46 <= len(raw) <= limit
            or raw[:4] != b'RIFF' or raw[8:12] != b'WAVE'
            or struct.unpack_from('<I', raw, 4)[0] != len(raw) - 8):
        raise ValueError('expected bounded RIFF WAV')
    try:
        with wave.open(io.BytesIO(raw), 'rb') as source:
            if (source.getnchannels() != 1 or source.getsampwidth() != _FRAME
                    or source.getframerate() != _RATE or source.getcomptype() != 'NONE'):
                raise ValueError
            frames = source.getnframes()
            data = source.readframes(frames)
            if not data or len(data) != frames * _FRAME or source.readframes(1):
                raise ValueError
            return data
    except (EOFError, ValueError, wave.Error, struct.error):
        raise ValueError('expected complete mono 16 kHz, 16-bit PCM WAV') from None


def wave_bytes(data):
    if not isinstance(data, bytes) or not data or len(data) % _FRAME:
        raise ValueError('expected complete PCM samples')
    memory = io.BytesIO()
    with wave.open(memory, 'wb') as out:
        out.setparams((1, _FRAME, _RATE, 0, 'NONE', 'not compressed'))
        out.writeframes(data)
    return memory.getvalue()


@dataclass(frozen=True)
class Segment:
    key: str
    start_ms: int
    end_ms: int
    audio: bytes


def segments(source, raw, *, segment_ms, provider_version):
    if (not isinstance(source, SourceVersion) or source.modality is not Modality.AUDIO
            or source.state is not SourceState.STAGED or type(segment_ms) is not int
            or not 1000 <= segment_ms <= MAX_SEGMENT_MS):
        raise ValueError('expected a staged source and bounded audio segment duration')
    require_text(provider_version, 'audio transcription version')
    if len(provider_version) > 120:
        raise ValueError('transcription version is too long')
    data = pcm(raw)
    sha = hashlib.sha256(raw).hexdigest()
    stride = segment_ms * (_RATE // 1000) * _FRAME
    for begin in range(0, len(data), stride):
        part = data[begin:begin + stride]
        start_ms = begin // ((_RATE // 1000) * _FRAME)
        end_ms = (begin + len(part) + ((_RATE // 1000) * _FRAME) - 1) // ((_RATE // 1000) * _FRAME)
        key = digest('audio-checkpoint-v1', source.key, source.access_policy_id, provider_version,
                     sha, segment_ms, start_ms, end_ms)
        yield Segment(key, start_ms, end_ms, wave_bytes(part))


@dataclass(frozen=True)
class Utterance:
    offset_ms: int
    duration_ms: int
    text: str

    def __post_init__(self):
        if (type(self.offset_ms) is not int or type(self.duration_ms) is not int
                or self.offset_ms < 0 or not 1 <= self.duration_ms <= MAX_SEGMENT_MS
                or not isinstance(self.text, str) or not self.text.strip() or len(self.text) > 1600
                or any(ord(c) < 32 and c not in '\n\t' or 0xD800 <= ord(c) <= 0xDFFF for c in self.text)):
            raise ValueError('invalid speech phrase')


def _items(values, part):
    if not isinstance(values, (tuple, list)) or len(values) > _MAX_UTTERANCES:
        raise ValueError('invalid speech phrase count')
    if any(not isinstance(p, Utterance) or p.offset_ms + p.duration_ms > part.end_ms - part.start_ms
           for p in values):
        raise ValueError('speech phrase is outside its original segment')
    return tuple(sorted(set(values), key=lambda p: (p.offset_ms, p.duration_ms, p.text)))


def _checkpoint(contents, part):
    if not isinstance(contents, bytes) or len(contents) > 128 * 1024:
        raise ValueError('invalid audio checkpoint')
    decoded = json.loads(contents)
    if (not isinstance(decoded, dict) or set(decoded) != {'key', 'start_ms', 'end_ms', 'phrases'}
            or (decoded['key'], decoded['start_ms'], decoded['end_ms']) != (part.key, part.start_ms, part.end_ms)
            or not isinstance(decoded['phrases'], list) or len(decoded['phrases']) > _MAX_UTTERANCES):
        raise ValueError('audio checkpoint is outside the pinned segment')
    return _items([Utterance(*value) for value in decoded['phrases']], part)


def audio_chunks(source, raw, *, transcribe, checkpoints, provider_version, segment_ms=MAX_SEGMENT_MS):
    """Checkpoint against immutable source bytes; retries skip completed segments."""
    result = []
    for part in segments(source, raw, segment_ms=segment_ms, provider_version=provider_version):
        contents = checkpoints.load(part.key)
        if contents is None:
            phrases = _items(transcribe(part.audio), part)
            proposal = json.dumps({'key': part.key, 'start_ms': part.start_ms, 'end_ms': part.end_ms,
                                   'phrases': [[p.offset_ms, p.duration_ms, p.text] for p in phrases]},
                                  ensure_ascii=False, separators=(',', ':')).encode()
            if len(proposal) > 128 * 1024:
                raise ValueError('audio checkpoint exceeds the segment result budget')
            contents = checkpoints.save(part.key, proposal)
        for phrase in _checkpoint(contents, part):
            if len(result) >= _MAX_AUDIO_CHUNKS:
                raise ValueError('audio source exceeds the evidence budget')
            start = part.start_ms + phrase.offset_ms
            end = start + phrase.duration_ms
            cite = Citation(source, start_ms=start, end_ms=end)
            result.append(Chunk(cite, len(result), phrase.text.strip(), 'speech:' + provider_version,
                                'source-timestamps-v1', parent_id=part.key))
    return tuple(result)


def audio_clip(raw, citation):
    """Encode only the selected source time interval as an independent playable WAV."""
    if (not isinstance(citation, Citation) or citation.source.modality is not Modality.AUDIO
            or citation.end_ms - citation.start_ms > MAX_SEGMENT_MS):
        raise ValueError('expected a bounded audio citation')
    data = pcm(raw)
    stride = (_RATE // 1000) * _FRAME
    begin, end = citation.start_ms * stride, citation.end_ms * stride
    if begin >= len(data) or end > len(data) + stride - _FRAME:
        raise ValueError('audio citation exceeds source duration')
    return wave_bytes(data[begin:end])


def ingest_audio(source, raw, *, transcribe, checkpoints, provider_version, catalog,
                 blob_writer, search_writer, embed, expected_revision, segment_ms=MAX_SEGMENT_MS):
    from ..document_flow import ingest_document
    from ..operations import operation
    with operation("extract", version=source.key):
        chunks = audio_chunks(source, raw, transcribe=transcribe, checkpoints=checkpoints,
                              provider_version=provider_version, segment_ms=segment_ms)
    audio = pcm(raw)
    def clip(citation):
        # Parsing the WAV per citation is unnecessary inside one immutable ingestion.
        if citation.source != source or citation.end_ms - citation.start_ms > MAX_SEGMENT_MS:
            raise ValueError('invalid audio citation')
        stride = (_RATE // 1000) * _FRAME
        return wave_bytes(audio[citation.start_ms * stride:citation.end_ms * stride])
    return ingest_document(source, chunks, catalog=catalog, blob_writer=blob_writer,
                           search_writer=search_writer, embed=embed, expected_revision=expected_revision,
                           audio_preview=clip)
