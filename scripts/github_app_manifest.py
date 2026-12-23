"""Print a read-only App manifest for owner registration; never create or print credentials."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from foundry_rag.github.github_app import app_manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--name', default='Foundry RAG development')
    parser.add_argument('--webhook-url', required=True)
    args = parser.parse_args()
    print(json.dumps(app_manifest(args.name, args.webhook_url), indent=2))


if __name__ == '__main__':
    main()
