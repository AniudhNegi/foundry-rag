"""Bounded, pinned, lossless JSON receipt transport through protected run logs."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

MAX_BYTES = 65536
CHUNK = 512
MAX_CHUNKS = ((MAX_BYTES + 2) // 3 * 4 + CHUNK - 1) // CHUNK
LABELS = ("dual-manifest", "receipt")
PREFIX = "FOUNDRY-PUBLISH-LOG-V1 "
SHA = re.compile(r"[0-9a-f]{64}")
# GitHub UI uses bare output or ISO timestamps. gh run view --log adds
# job and step columns. Never accept an arbitrary embedded marker.
LOG_PREFIX = re.compile(
    r"^(?:[^\t\r\n]+\t[^\t\r\n]+\t)?"
    r"(?:\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z[ \t])?"
)
ROW = re.compile(r"([a-z-]+) ([1-9][0-9]{0,2})/([1-9][0-9]{0,2}) ([0-9a-f]{64}) ([A-Za-z0-9+/=]+)")


def checked_payload(raw):
    if not 0 < len(raw) <= MAX_BYTES or not isinstance(json.loads(raw), dict):
        raise ValueError("bounded JSON object required")
    return raw


def frame(raw, label):
    if label not in LABELS:
        raise ValueError("unknown log label")
    checked_payload(raw)
    digest = hashlib.sha256(raw).hexdigest()
    data = base64.b64encode(raw).decode("ascii")
    pieces = [data[i:i+CHUNK] for i in range(0, len(data), CHUNK)]
    return [f"{PREFIX}{label} {i}/{len(pieces)} {digest} {part}"
            for i, part in enumerate(pieces, 1)]


def reconstruct(lines, label, expected_sha):
    if label not in LABELS or not SHA.fullmatch(expected_sha):
        raise ValueError("exact independent label and SHA256 pin required")
    parts = {}
    count = None
    for line in lines:
        line = LOG_PREFIX.sub("", line.rstrip("\r\n"), count=1)
        if not line.startswith(PREFIX):
            continue
        payload = line[len(PREFIX):]
        # Other recognized receipts may occur in same run; never combine them.
        if any(payload.startswith(other + " ") for other in LABELS if other != label):
            continue
        match = ROW.fullmatch(payload)
        if not match:
            raise ValueError("malformed or truncated publisher frame")
        kind, i, n, digest, data = match.groups()
        i, n = int(i), int(n)
        if (kind != label or not 1 <= i <= n <= MAX_CHUNKS or digest != expected_sha
                or (count is not None and n != count) or i in parts
                or not 0 < len(data) <= CHUNK or (i < n and len(data) != CHUNK)):
            raise ValueError("inconsistent, duplicate or mixed publisher frame")
        parts[i] = data
        count = n
    if count is None or len(parts) != count:
        raise ValueError("missing publisher frame chunks")
    encoded = "".join(parts[i] for i in range(1, count+1))
    raw = base64.b64decode(encoded, validate=True)
    if base64.b64encode(raw).decode("ascii") != encoded or hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError("publisher frame digest mismatch")
    return checked_payload(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    emit = sub.add_parser("emit")
    emit.add_argument("label", choices=LABELS)
    emit.add_argument("input", type=Path)
    decode = sub.add_parser("decode")
    decode.add_argument("label", choices=LABELS)
    decode.add_argument("expected_sha")
    decode.add_argument("log", type=Path)
    decode.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.mode == "emit":
            with args.input.open("rb") as f:
                rows = frame(f.read(MAX_BYTES+1), args.label)
            print("\n".join(rows))
        else:
            with args.log.open(encoding="utf-8") as f:
                raw = reconstruct(f, args.label, args.expected_sha)
            # Only expose a verified complete payload; never replace existing files.
            fd, tmp = tempfile.mkstemp(prefix=".publisher-frame-", dir=args.output.parent)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(raw)
                # A hard link is atomic and fails if the destination exists,
                # unlike rename() which could replace a pinned receipt.
                os.link(tmp, args.output)
            finally:
                os.unlink(tmp)
    except (OSError, ValueError, UnicodeError):
        parser.exit(1, "Publisher log frame rejected. No verified receipt returned.\n")


if __name__ == "__main__":
    main()
