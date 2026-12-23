"""Run the checked local ranking-board fixture through macOS OCR without uploading it."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from foundry_rag.contracts import Modality, SourceVersion
from foundry_rag.extractors.image_ingestion import ImageRegions, from_vision, image_chunks, png_dimensions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--sdk', type=Path, help='Optional already-installed compatible macOS SDK')
    args = parser.parse_args()
    root = args.dataset.resolve()
    board = root / 'blobs/ranking-board.png'
    raw = board.read_bytes()
    width, height = png_dimensions(raw)
    manifest = json.loads((root / 'manifest.json').read_text())
    entry = [value for value in manifest.values() if isinstance(value, dict)
             and isinstance(value.get('ranking-board.png'), dict)]
    if len(entry) != 1 or entry[0]['ranking-board.png']['sha256'] != hashlib.sha256(raw).hexdigest():
        raise SystemExit('The local ranking-board fixture did not match its manifest')
    command = ['/usr/bin/swift']
    if args.sdk:
        command.extend(['-sdk', str(args.sdk)])
    command.extend([str(ROOT / 'scripts/extract_image_macos.swift'), str(board)])
    try:
        proc = subprocess.run(command, check=True, capture_output=True, timeout=90)
        observed = from_vision(json.loads(proc.stdout))
    except (subprocess.SubprocessError, OSError, ValueError):
        raise SystemExit('Local OCR did not complete') from None
    # This check scores OCR only. It does not fabricate a real visual description.
    chunks = image_chunks(SourceVersion('fixture', 'ranking-board', 'v1', 'fixture', Modality.IMAGE),
                          raw, ocr=lambda _: observed, describe=lambda _: ImageRegions(width, height, ()),
                          ocr_version='macos-vision', visual_version='not-exercised')
    with (root / 'evaluation/questions.jsonl').open() as stream:
        cases = [case for line in stream if (case := json.loads(line))['id'] in {'H015', 'H016'}]
    if len(cases) != 2:
        raise SystemExit('Missing image benchmark cases')
    for case in cases:
        x0, y0, x1, y1 = case['evidence'][0]['locator']['bbox_xyxy']
        found = set()
        for item in chunks:
            left, top, right, bottom = item.citation.box
            if x0 <= ((left + right) * width / 2) <= x1 and y0 <= ((top + bottom) * height / 2) <= y1:
                found.update(re.findall(r'\bP-[0-9]{2}\b', item.text))
        if len(found) != 1:
            raise SystemExit(f"{case['id']}: OCR did not yield one unambiguous label in the expected region")
        result, = found
        if case['reference_answer'].strip().rstrip('.') != result:
            raise SystemExit(f"{case['id']}: OCR label did not match the expected answer")
        print(f"{case['id']}: {result} in the expected region")


if __name__ == '__main__':
    main()
