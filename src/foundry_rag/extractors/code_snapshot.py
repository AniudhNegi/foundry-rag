"""Bounded, non-executing code extraction with commit and physical line citations."""

import ast
from dataclasses import dataclass
from fnmatch import fnmatchcase
import gzip
import io
from pathlib import PurePosixPath
import re
import tarfile
import zlib

from ..contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest
from ..github.github_snapshot import MAX_SNAPSHOT_BYTES, SnapshotPin

MAX_EXPANDED = 96 * 1024 * 1024
MAX_FILE = 512 * 1024
MAX_MEMBERS = 5000
MAX_CHUNKS = 6000
_LANG = {
    '.py': 'python', '.js': 'javascript', '.jsx': 'javascript', '.ts': 'typescript',
    '.tsx': 'typescript', '.go': 'go', '.rs': 'rust', '.java': 'java', '.cs': 'csharp',
    '.c': 'c', '.h': 'c', '.cpp': 'cpp', '.sql': 'sql', '.sh': 'shell',
    '.rb': 'ruby', '.php': 'php', '.kt': 'kotlin', '.swift': 'swift', '.scala': 'scala',
    '.yaml': 'yaml', '.yml': 'yaml', '.toml': 'toml', '.json': 'json', '.md': 'markdown',
    '.txt': 'text',
}
_DROP = frozenset({'.git', 'node_modules', 'vendor', '.venv', 'venv', 'dist', 'build', '.next',
                   '__pycache__', 'secrets', '.ssh', '.aws', '.azure'})
_SECRET_FILE = re.compile(
    r'(?i)(?:^\.env(?:\.|$)|^(?:id_(?:rsa|dsa|ecdsa|ed25519)|\.npmrc|\.pypirc|\.netrc|'
    r'credentials(?:\.|$)|secrets?(?:\.|$))|\.(?:pem|key|pfx|p12|jks|kdbx)$)'
)
_SECRET = re.compile(
    r'(?i)(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|\b(?:gh[pousr]_[A-Za-z0-9_.-]{20,}|'
    r'github_pat_[A-Za-z0-9_]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}|'
    r'xox[baprs]-[A-Za-z0-9-]{12,}|sk-[A-Za-z0-9_-]{20,})\b|'
    r'\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|secret[_-]?key|password|passwd)\b'
    r'\s*["\x27]?\s*[:=]\s*["\x27][^"\x27\r\n]{8,}["\x27]|'
    r'https?://[^\s:@/]+:[^\s@/]+@)'
)
_JS_SYMBOL = re.compile(
    r'^\s*(?:(?:export|default|declare|async|abstract)\s+)*'
    r'(?:function\s*\*?|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)\b'
)


class SnapshotParseError(ValueError):
    """A rejected archive; messages never include input names or contents."""


class _Limited:
    def __init__(self, stream, limit):
        self.stream, self.remaining = stream, limit

    def read(self, n):
        result = self.stream.read(min(n, self.remaining + 1))
        self.remaining -= len(result)
        if self.remaining < 0:
            raise SnapshotParseError('snapshot exceeds the expanded byte budget')
        return result


@dataclass(frozen=True)
class CodeEvidence:
    language: str
    symbol: str | None
    mode: str
    chunk: Chunk


@dataclass(frozen=True)
class CodeSnapshot:
    source: SourceVersion
    evidence: tuple[CodeEvidence, ...]
    skipped: tuple[tuple[str, int], ...]

    @property
    def chunks(self):
        return tuple(item.chunk for item in self.evidence)


def _path(name):
    if (not isinstance(name, str) or not name or len(name) > 500 or '\\' in name or ':' in name
            or any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in name)):
        raise SnapshotParseError('unsafe archive path')
    pieces = name.split('/')
    if any(part in ('', '.', '..') for part in pieces):
        raise SnapshotParseError('unsafe archive path')
    return pieces


def _patterns(patterns):
    if not isinstance(patterns, (tuple, list)) or len(patterns) > 100:
        raise ValueError('expected bounded, trusted exclusion patterns')
    for item in patterns:
        if (not isinstance(item, str) or not 1 <= len(item) <= 190
                or item.startswith(('/', '!')) or '\\' in item
                or any(ord(c) < 32 for c in item)):
            raise ValueError('invalid trusted exclusion pattern')
    return tuple(patterns)


def _python_spans(lines):
    try:
        tree = ast.parse('\n'.join(lines))
    except (SyntaxError, RecursionError, ValueError):
        return None
    spans = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            spans.append((start, node.end_lineno, node.name))
    return spans


def _spans(language, lines):
    if language == 'python':
        parsed = _python_spans(lines)
        return (parsed or [], 'line_fallback' if parsed is None else 'ast')
    if language in {'javascript', 'typescript'}:
        # A best-effort label for declarations, never used for security decisions.
        found = [(idx, m.group(1)) for idx, line in enumerate(lines, 1) if (m := _JS_SYMBOL.match(line))]
        spans = [(idx, (found[k + 1][0] - 1 if k + 1 < len(found) else len(lines)), name)
                 for k, (idx, name) in enumerate(found)]
        return spans, 'declarations' if spans else 'line_fallback'
    return [], 'line_fallback'


def _regions(spans, count):
    at = 1
    for first, last, symbol in spans:
        if first > at:
            yield at, first - 1, None
        yield first, last, symbol
        at = last + 1
    if at <= count:
        yield at, count, None


def _windows(lines, start, end, limit):
    at = start
    while at <= end:
        first, values, size = at, [], 0
        while at <= end and len(values) < 48:
            value = lines[at - 1]
            if len(value) > limit:
                break
            extra = len(value) + bool(values)
            if values and size + extra > limit:
                break
            values.append(value)
            size += extra
            at += 1
        if values:
            text = '\n'.join(values)
            if text.strip():
                yield first, at - 1, text
        elif at == first:
            # Omit overlong lines instead of falsifying their citation range.
            at += 1


def parse_snapshot(pin, archive, *, excludes=(), limit=1800):
    """Return safe evidence from a GitHub archive already bound to the exact snapshot pin."""
    if (not isinstance(pin, SnapshotPin) or not isinstance(archive, bytes)
            or not 3 <= len(archive) <= MAX_SNAPSHOT_BYTES or not archive.startswith(b'\x1f\x8b')
            or type(limit) is not int or not 128 <= limit <= 8192):
        raise ValueError('expected bounded pinned gzip snapshot and chunk limit')
    patterns = _patterns(excludes)
    source = SourceVersion(pin.tenant, pin.source_id, pin.commit, pin.policy, Modality.CODE, SourceState.STAGED)
    evidence, skip, seen = [], {}, set()
    root = None

    def omitted(reason):
        skip[reason] = skip.get(reason, 0) + 1

    try:
        with gzip.GzipFile(fileobj=io.BytesIO(archive)) as zipped:
            bounded = _Limited(zipped, MAX_EXPANDED)
            with tarfile.open(fileobj=bounded, mode='r|') as contents:
                for number, member in enumerate(contents, 1):
                    if number > MAX_MEMBERS:
                        raise SnapshotParseError('snapshot member limit exceeded')
                    parts = _path(member.name.rstrip('/') if member.isdir() else member.name)
                    root = root or parts[0]
                    if parts[0] != root:
                        raise SnapshotParseError('snapshot has multiple archive roots')
                    if member.isdir():
                        continue
                    if len(parts) < 2 or not member.isreg() or member.issparse():
                        omitted('special')
                        continue
                    rel = '/'.join(parts[1:])
                    if rel in seen:
                        raise SnapshotParseError('snapshot has duplicate file paths')
                    seen.add(rel)
                    suffix = PurePosixPath(rel).suffix.lower()
                    if any(p.lower() in _DROP for p in parts[1:]) or any(fnmatchcase(rel, g) for g in patterns):
                        omitted('excluded')
                        continue
                    if _SECRET_FILE.search(parts[-1]):
                        omitted('secret')
                        continue
                    if suffix not in _LANG or not 0 < member.size <= MAX_FILE:
                        omitted('unsupported')
                        continue
                    with contents.extractfile(member) as file:
                        raw = file.read(member.size + 1)
                    if len(raw) != member.size:
                        raise SnapshotParseError('snapshot file is incomplete')
                    try:
                        text = raw.decode('utf-8-sig').replace('\r\n', '\n')
                    except UnicodeDecodeError:
                        omitted('binary')
                        continue
                    if any(ord(c) < 32 and c not in '\n\t' for c in text) or '\x7f' in text:
                        omitted('binary')
                        continue
                    if _SECRET.search(text):
                        omitted('secret')
                        continue
                    lines = text.split('\n')
                    if lines[-1] == '':
                        lines.pop()
                    language = _LANG[suffix]
                    spans, mode = _spans(language, lines)
                    for first, last, symbol in _regions(spans, len(lines)):
                        for lo, hi, value in _windows(lines, first, last, limit):
                            if len(evidence) >= MAX_CHUNKS:
                                raise SnapshotParseError('snapshot evidence limit exceeded')
                            cite = Citation(source, path=rel, commit=pin.commit, line_start=lo, line_end=hi)
                            parent = digest(source.key, rel, language, symbol)
                            chunk = Chunk(cite, len(evidence), value, 'code-extract-v1', 'code-lines-v1', parent_id=parent)
                            evidence.append(CodeEvidence(language, symbol, mode, chunk))
            # Also account for trailing expanded bytes and validate gzip CRC before releasing evidence.
            while bounded.read(64 * 1024):
                pass
    except (tarfile.TarError, OSError, EOFError, zlib.error):
        raise SnapshotParseError('snapshot is not a complete supported archive') from None
    return CodeSnapshot(source, tuple(evidence), tuple(sorted(skip.items())))


def load_code_snapshot(key, *, workflow, excludes=(), limit=1800):
    """Read a verified staged Blob version and recheck the GitHub enrollment."""
    pin = workflow.catalog.load_pin(key)
    if not isinstance(pin, SnapshotPin) or pin.key != key:
        raise SnapshotParseError('snapshot pin does not match lookup')
    workflow.source.check(pin)
    artifact = workflow.catalog.staged_artifact(pin)
    if artifact is None:
        raise SnapshotParseError('snapshot has not been staged')
    archive = workflow.artifacts.read_pinned(pin, artifact)
    workflow.source.check(pin)
    result = parse_snapshot(pin, archive, excludes=excludes, limit=limit)
    workflow.source.check(pin)
    return result
