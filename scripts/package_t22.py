"""Build a reproducible T22 Python package from one Git source tree."""

import argparse
from pathlib import Path, PurePosixPath
import subprocess
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


REQUIREMENTS = frozenset({
    "requirements-browser.txt", "requirements-entra.txt", "requirements-ingestion.txt",
})
SOURCE = PurePosixPath("src/foundry_rag")
ENTRY = """import runpy
import sys

mode = sys.argv.pop(1) if len(sys.argv) > 1 else None
modules = {
    "api": "foundry_rag.protected_api",
    "worker": "foundry_rag.ingestion_worker",
    "reranker": "foundry_rag.release_reranker",
}
if mode not in modules:
    sys.exit("usage: python foundry-t22.pyz {api|worker [inventory|consume]|reranker}")
runpy.run_module(modules[mode], run_name="__main__")
"""


def archive_name(path):
    posix = PurePosixPath(path)
    if posix.is_relative_to(SOURCE):
        relative = posix.relative_to(SOURCE)
        if (re.fullmatch(r"(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py", relative.as_posix())
                or relative.as_posix() in {"foundry_flow.js", "t22_signin.js"}):
            return f"foundry_rag/{relative.as_posix()}"
    if path in REQUIREMENTS:
        return path
    return None


def git(*args):
    return subprocess.check_output(["git", *args])


def build(output, revision):
    tree = git("rev-parse", "--verify", "--end-of-options", f"{revision}^{{tree}}").decode().strip()
    paths = git("ls-tree", "-rz", "--full-tree", tree).decode().split("\0")
    entries = {"__main__.py": ENTRY.encode(), "SOURCE_TREE": (tree + "\n").encode()}
    for row in filter(None, paths):
        metadata, path = row.split("\t", 1)
        name = archive_name(path)
        if name is None:
            continue
        mode, kind, object_id = metadata.split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"expected a regular tracked file: {path}")
        entries[name] = git("cat-file", "blob", object_id)
    required = REQUIREMENTS | {
        "foundry_rag/__init__.py", "foundry_rag/protected_api.py",
        "foundry_rag/ingestion_worker.py", "foundry_rag/foundry_flow.js",
    }
    if not required.issubset(entries):
        raise ValueError(f"missing runtime files: {sorted(required - entries.keys())}")
    with ZipFile(output, "x") as archive:
        for name, content in sorted(entries.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
    return tree


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", default="HEAD")
    args = parser.parse_args()
    print(build(args.output, args.revision))


if __name__ == "__main__":
    main()
