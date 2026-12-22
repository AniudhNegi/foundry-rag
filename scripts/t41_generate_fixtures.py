"""Generate a tiny synthetic staging corpus locally on macOS, never use a real dataset."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from foundry_rag.t40_smoke import make_pdf
from foundry_rag.private_formats import validate_body

ROOT = Path(__file__).resolve().parents[1]
SPEECH = "The audio calibration phrase is Copper Lantern. The third video scene marker is Amber sixty one."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--sdk", type=Path, help="Use a locally installed SDK matching Swift; no global configuration changes")
    args = parser.parse_args()
    root = args.directory.resolve()
    if root.is_relative_to(ROOT) or sys.platform != "darwin":
        parser.error("choose a new directory outside the checkout on macOS")
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    (root / "document.pdf").write_bytes(make_pdf("Document D has a BM25 score of 1.29."))
    (root / "note.txt").write_bytes(b"Synthetic text fixture\nTEXT MARKER: COBALT 42\nEnd of record.\n")
    raw_speech = root / "speech.aiff"
    subprocess.run(["say", "-o", str(raw_speech), SPEECH], check=True, timeout=45)
    wav = root / "audio.wav"
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(raw_speech), str(wav)],
                   check=True, timeout=30)
    swift = ["swift"] + (["-sdk", str(args.sdk)] if args.sdk else [])
    subprocess.run([*swift, str(ROOT / "scripts/t41_fixture_media.swift"), str(root), str(wav)], check=True, timeout=150)
    raw_speech.unlink()
    files = []
    for name, kind in (("document.pdf", "pdf"), ("note.txt", "txt"), ("audio.wav", "wav"), ("image.png", "png"), ("video.mp4", "mp4")):
        data = (root / name).read_bytes()
        validate_body(kind, data)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("synthetic fixture exceeded conservative staging limit")
        files.append({"file": name, "format": kind, "size": len(data), "sha256": sha256(data).hexdigest()})
    (root / "manifest.json").write_text(json.dumps({"purpose": "t41-generated-only", "files": files}, indent=2))
    print(json.dumps({"fixtures": files}, indent=2))


if __name__ == "__main__":
    main()
