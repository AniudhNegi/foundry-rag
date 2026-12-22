"""Produce a T42 summary from operator-collected, non-sensitive numeric receipts."""
import argparse
import json
from pathlib import Path

from foundry_rag.load_measurement import summarize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.output.resolve().is_relative_to(root):
        parser.error("keep private numeric evidence outside checkout")
    with args.input.open() as source:
        report = summarize(json.load(source))
    with args.output.open("x") as output:
        json.dump(report, output, indent=2)
    return 1 if report["cost"]["cap_exceeded"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
