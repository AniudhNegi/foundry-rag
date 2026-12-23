"""The Functions bundle contains application code, never datasets, Git state or local secrets."""

import importlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
packager = importlib.import_module('package_github')
sys.path.pop(0)


class GitHubPackageTests(TestCase):
    def test_allowlist_excludes_workspace_data_and_uses_only_the_functions_entrypoint(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'app.zip'
            digest = packager.package(path)
            self.assertEqual(len(digest), 64)
            with ZipFile(path) as archive:
                names = archive.namelist()
                self.assertIn('function_app.py', names)
                self.assertIn('host.json', names)
                self.assertIn('foundry_rag/github_runtime.py', names)
                self.assertIn('foundry_rag/github/github_runtime.py', names)
                self.assertIn('foundry_rag/github/__init__.py', names)
                self.assertIn('foundry_rag/t22_signin.js', names)
                self.assertFalse(any(n.startswith(('datasets/', '.git/', 'context/', 'tests/')) for n in names))
                self.assertFalse(any(n.endswith(('.pem', '.pfx', '.env', '.mp4', '.pdf')) for n in names))
