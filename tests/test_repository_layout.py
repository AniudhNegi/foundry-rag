"""Structural regression: stable imports, package allowlists and context navigation."""

import base64
import importlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from scripts import package_t22, t12_job_entry

ROOT = Path(__file__).resolve().parents[1]


class RepositoryLayoutTests(TestCase):
    def test_legacy_imports_resolve_to_canonical_module_objects(self):
        root = ROOT / "src/foundry_rag"
        aliases = {}
        for path in root.glob("*.py"):
            match = re.fullmatch(r'"""Legacy import path for :mod:`(foundry_rag\.[a-z_]+\.[a-z_]+)`\."""\n.*',
                                 path.read_text(), re.DOTALL)
            if match:
                aliases[path.stem] = match[1]
        self.assertGreaterEqual(len(aliases), 40)
        for name, canonical in aliases.items():
            with self.subTest(name=name):
                legacy = importlib.import_module("foundry_rag." + name)
                self.assertIs(legacy, importlib.import_module(canonical))
                self.assertTrue(Path(legacy.__file__).is_relative_to(root))

    def test_runtime_zip_keeps_nested_package_paths_and_only_reviewed_types(self):
        files = {"src/foundry_rag/__init__.py": b"", "src/foundry_rag/protected_api.py": b"",
                 "src/foundry_rag/ingestion_worker.py": b"", "src/foundry_rag/foundry_flow.js": b"// script",
                 "src/foundry_rag/t22_signin.js": b"// signin", "src/foundry_rag/providers/__init__.py": b"",
                 "src/foundry_rag/providers/retry.py": b"VALUE = 42\n", "src/foundry_rag/provider_retry.py": b"",
                 "src/foundry_rag/key.pem": b"synthetic non-source sentinel", "context/private.md": b"sentinel"}
        files.update({name: b"" for name in package_t22.REQUIREMENTS})
        by_object = {f"{index:040x}": contents for index, contents in enumerate(files.values(), 1)}
        tree = "a" * 40
        rows = b"\0".join(f"100644 blob {index:040x}\t{name}".encode()
                          for index, name in enumerate(files, 1)) + b"\0"

        def git(*args):
            if args[0] == "rev-parse":
                return tree.encode() + b"\n"
            if args[0] == "ls-tree":
                return rows
            return by_object[args[-1]]

        with TemporaryDirectory() as folder, patch.object(package_t22, "git", side_effect=git):
            output = Path(folder) / "runtime.pyz"
            self.assertEqual(package_t22.build(output, "HEAD"), tree)
            with ZipFile(output) as archive:
                names = archive.namelist()
                self.assertIn("foundry_rag/providers/retry.py", names)
                self.assertIn("foundry_rag/providers/__init__.py", names)
                self.assertIn("foundry_rag/t22_signin.js", names)
                self.assertNotIn("foundry_rag/key.pem", names)
                self.assertNotIn("context/private.md", names)
                self.assertEqual(archive.read("foundry_rag/providers/retry.py"), b"VALUE = 42\n")
            env = {**os.environ, "PYTHONPATH": str(output)}
            subprocess.run([sys.executable, "-c", "from foundry_rag.providers.retry import VALUE; assert VALUE == 42"],
                           cwd=folder, env=env, check=True, timeout=10)
        self.assertIsNone(package_t22.archive_name("src/foundry_rag/providers/../secret.py"))
        self.assertIsNone(package_t22.archive_name("src/foundry_rag/notes.md"))

    def test_historical_smoke_zip_is_under_command_limit_and_importable_without_azure(self):
        data = t12_job_entry.source_archive()
        self.assertLessEqual(len(base64.b64encode(data)), 96000)
        with ZipFile(io.BytesIO(data)) as z:
            self.assertIn("foundry_rag/providers/azure_blob.py", z.namelist())
            self.assertNotIn("foundry_rag/github/github_app.py", z.namelist())
        with TemporaryDirectory() as folder:
            archive = Path(folder) / "smoke.zip"
            archive.write_bytes(data)
            subprocess.run([sys.executable, "-c", "import t12_job_entry; assert callable(t12_job_entry.run_job)"],
                           env={**os.environ, "PYTHONPATH": str(archive)}, cwd=folder, check=True, timeout=15)

    def test_context_links_resolve_and_grouped_guides_are_indexed(self):
        # Only local path links; outside URLs and in-page anchors are not fetched.
        # The private dataset is referenced as text, never tracked in this checkout.
        for p in sorted(ROOT.rglob("*.md")):
            if ".git" in p.parts:
                continue
            for target in re.findall(r"\[[^\]\n]*\]\(([^\s()]+)\)", p.read_text()):
                if target.startswith(("#", "/")) or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target):
                    continue
                self.assertTrue((p.parent / target.split("#", 1)[0]).exists(), (p.relative_to(ROOT), target))
        index = (ROOT / "context/README.md").read_text()
        for directory in ("architecture", "local", "evidence"):
            for p in (ROOT / "context" / directory).glob("*.md"):
                self.assertIn(f"({directory}/{p.name})", index)
        self.assertTrue((ROOT / ".env.example").is_file())
