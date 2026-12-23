"""Generate a fresh, proposed synthetic load corpus locally, outside the repo."""
import argparse
from pathlib import Path
from foundry_rag.t42_fixture_candidates import candidates

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    path = parser.parse_args().directory.resolve()
    if path.is_relative_to(ROOT):
        parser.error("choose a new directory outside the checkout")
    rows = candidates(path)
    print(f"Generated {len(rows)} synthetic unreviewed files; {sum(r['bytes'] for r in rows)} bytes")
