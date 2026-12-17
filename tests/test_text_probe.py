"""Exact source offsets, abstention, and authorization on synthetic note text."""

from dataclasses import replace
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from foundry_rag.contracts import Modality, SourceState, SourceVersion
from foundry_rag.retrieval import Scope
from foundry_rag.text_probe import lookup


class TextProbeTests(TestCase):
    source = SourceVersion("local", "note", "v1", "scope", Modality.TEXT, SourceState.ACTIVE)

    def test_real_cli_with_blank_lines_and_crlf(self):
        with TemporaryDirectory() as td:
            path = Path(td) / "synthetic.txt"
            path.write_bytes(b"\r\nHeading\r\n\r\nStation: Alder.\r\nOther")
            result = subprocess.run(
                [sys.executable, "-m", "foundry_rag.text_probe", str(path), "--match", "station:"],
                check=True, capture_output=True, text=True,
            )
        payload = json.loads(result.stdout)
        self.assertEqual(payload["lines"], [4, 4])
        self.assertEqual(payload["quote"], "Station: Alder.")

    def test_locator_and_id_do_not_depend_on_chunk_budget(self):
        lines = ["Heading\n", "Station: Alder.\n", "Trends pending\n"]
        opts = dict(marker="station:", authorize=lambda: Scope("local", (self.source,)))
        short = lookup(self.source, iter(lines), limit=16, **opts)
        long = lookup(self.source, iter(lines), limit=1200, **opts)
        self.assertEqual(short, long)
        self.assertEqual(short["lines"], (2, 2))

    def test_no_read_with_stale_or_unauthorized_source(self):
        def should_not_read():
            raise AssertionError("unauthorized input was read")
            yield

        newer = replace(self.source, version="v2")
        result = lookup(self.source, should_not_read(), marker="map",
                        authorize=lambda: Scope("local", (newer,)))
        self.assertNotIn("quote", result)

    def test_ambiguity_and_revocation_fail_closed(self):
        scope = Scope("local", (self.source,))
        duplicate = lookup(self.source, ["Alder\n", "\n", "ALDER\n"], marker="alder",
                           authorize=lambda: scope)
        self.assertNotIn("quote", duplicate)
        # Initial check and answer succeeded, but revocation preceded preview.
        snapshots = iter([scope, scope, scope, Scope("local", ())])
        revoked = lookup(self.source, ["Alder\n"], marker="alder",
                         authorize=lambda: next(snapshots))
        self.assertNotIn("quote", revoked)
