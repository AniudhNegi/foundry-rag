from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from foundry_rag.contracts import Chunk, Citation, Modality, SourceState
from foundry_rag.state_eval import Outcome, evaluate, load_benchmark


class Dataset(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for part in ("blobs", "github", "evaluation"):
            (self.root / part).mkdir()
        self.raw = {
            "blobs/record.txt": b"public local evidence",
            "blobs/sealed.txt": b"restricted local evidence",
            "github/fixture.bundle": b"generated fake bundle",
        }
        self.baseline, self.updated = "a" * 40, "b" * 40
        sources = {}
        for path, data in self.raw.items():
            (self.root / path).write_bytes(data)
            origin = {"path": path, "sha256": sha256(data).hexdigest(),
                      "allowed_groups": ["supervisors"] if "sealed" in path else ["field", "supervisors"]}
            if path.endswith(".bundle"):
                origin |= {"branch": "main", "baseline": self.baseline, "updated": self.updated}
            key = Path(path).stem if path.endswith(".bundle") else Path(path).name
            sources[key] = origin
        (self.root / "blobs" / "unregistered.txt").write_text("must never be in the index")
        (self.root / "evaluation" / "rubric.json").write_text("this is not source material")
        self.manifest = {"version": "fixture-v1", "synthetic": True, "sources": sources}
        self.write_manifest()
        self.rows = [{"id": f"case-{i}", "question": "What does the fixture say?",
                      "group": "field" if i != 1 else "supervisors",
                      "repository_state": "baseline" if i == 27 else "updated",
                      "reference_answer": "gold answer not present in any document",
                      "evidence": [{"source": "rubric", "locator": {"danger": True}}]} for i in range(29)]
        self.write_cases()
        self.events = []

    def write_manifest(self):
        (self.root / "manifest.json").write_text(json.dumps(self.manifest))

    def write_cases(self):
        (self.root / "evaluation" / "questions.jsonl").write_text(
            "\n".join(json.dumps(r) for r in self.rows) + "\n")

    def prepare(self, state, registrations):
        self.events.append(state)
        self.assertEqual(len(registrations), 3)
        self.assertEqual({r.read() for r in registrations}, set(self.raw.values()))
        sources = tuple(replace(r.source(state), state=SourceState.ACTIVE) for r in registrations)
        return sources, sources

    def query(self, handle, scope, question, trace):
        self.events.append("query")
        self.assertEqual(question, "What does the fixture say?")
        self.assertEqual(len(trace), 32)
        chosen = next(s for s in handle if s.modality is Modality.CODE)
        self.assertIn(chosen, scope.active_sources)
        chunk = Chunk(Citation(chosen, path="src.py", commit=chosen.version, line_start=2, line_end=3),
                      0, "generated evidence", "fixture", "fixture")
        return Outcome((chunk,), (chunk,), (chunk,))

    def test_all_29_cases_run_baseline_first_then_updated_and_record_scoped_coordinates(self):
        benchmark = load_benchmark(self.root)
        self.assertNotIn("gold answer", repr(benchmark))
        seen_groups = []

        def query(handle, scope, question, trace):
            seen_groups.append({s.source_id for s in scope.active_sources})
            return self.query(handle, scope, question, trace)

        results = evaluate(benchmark, prepare=self.prepare, query=query)
        self.assertEqual(self.events, ["baseline", "query", "updated"] + ["query"] * 28)
        self.assertEqual(len({r["trace_id"] for r in results}), 29)
        self.assertEqual(results[0]["id"], "case-27")
        self.assertEqual(results[0]["citations"][0]["version"], self.baseline)
        self.assertTrue(all(r["citations"][0]["locator"]["commit"] == self.updated for r in results[1:]))
        self.assertEqual([n for n, who in enumerate(seen_groups) if "sealed.txt" in who], [2])
        self.assertNotIn("generated evidence", repr(results))
        self.assertNotIn("fixture say", repr(results))

    def test_refuses_gold_path_and_symlink_and_tampered_source(self):
        record = self.manifest["sources"]["record.txt"]
        record["path"] = "evaluation/questions.jsonl"
        self.write_manifest()
        with self.assertRaises(ValueError):
            load_benchmark(self.root)
        record["path"] = "blobs/record.txt"
        self.write_manifest()
        path = self.root / "blobs/record.txt"
        path.write_bytes(b"tampered")
        benchmark = load_benchmark(self.root)
        with self.assertRaises(ValueError):
            evaluate(benchmark, prepare=self.prepare, query=Mock())
        path.unlink()
        path.symlink_to(self.root / "blobs/sealed.txt")
        with self.assertRaises(ValueError):
            load_benchmark(self.root)

    def test_duplicate_and_multiple_baselines_are_rejected(self):
        self.rows[0]["repository_state"] = "baseline"
        self.write_cases()
        with self.assertRaises(ValueError):
            load_benchmark(self.root)
        self.rows[0]["repository_state"] = "updated"
        self.rows[0]["id"] = self.rows[1]["id"]
        self.write_cases()
        with self.assertRaises(ValueError):
            load_benchmark(self.root)

    def test_fails_closed_if_hidden_evidence_or_stale_snapshot_is_returned(self):
        benchmark = load_benchmark(self.root)
        def leak(handle, scope, question, trace):
            source = next(s for s in handle if s.source_id == "sealed.txt")
            chunk = Chunk(Citation(source, line_start=1, line_end=1), 0, "hidden", "fixture", "fixture")
            return Outcome((), (chunk,), ())
        with self.assertRaisesRegex(ValueError, "unauthorized"):
            evaluate(benchmark, prepare=self.prepare, query=leak)
        def stale(state, registrations):
            return self.prepare("baseline", registrations)
        with self.assertRaisesRegex(ValueError, "exact registered snapshot"):
            evaluate(benchmark, prepare=stale, query=self.query)


class LocalGitIndex(TestCase):
    def test_real_bundle_pushes_old_then_new_commit_to_disposable_mirror(self):
        from importlib.util import module_from_spec, spec_from_file_location
        import subprocess
        from foundry_rag.contracts import SourceVersion

        script = Path(__file__).resolve().parents[1] / "scripts/t34_local_eval.py"
        spec = spec_from_file_location("t34_probe", script)
        probe = module_from_spec(spec)
        spec.loader.exec_module(probe)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "repo"
            local.mkdir()

            def git(*args):
                return subprocess.check_output(
                    ["/usr/bin/git", "-C", str(local), "-c", "user.name=Benchmark",
                     "-c", "user.email=benchmark@example.test", "-c", "commit.gpgSign=false",
                     "-c", "core.hooksPath=/dev/null", *args], stderr=subprocess.DEVNULL
                ).decode().strip()

            git("init", "-b", "main")
            file = local / "example.py"
            file.write_text("def example():\n    return 7\n")
            git("add", "example.py")
            git("commit", "-m", "baseline")
            old = git("rev-parse", "HEAD")
            file.write_text("def example():\n    return 11\n")
            git("add", "example.py")
            git("commit", "-m", "updated")
            new = git("rev-parse", "HEAD")
            bund = root / "input.bundle"
            git("bundle", "create", str(bund), "main")
            backend = probe.LocalIndex(root, image_helper=None, frame_helper=None, speech_helper=None)
            source = SourceVersion("local-eval", "fixture", old, "fixture", Modality.CODE)
            before, = backend.code(source, bund.read_bytes())
            after, = backend.code(replace(source, version=new), bund.read_bytes())
            self.assertIn("return 7", before.text)
            self.assertIn("return 11", after.text)
            self.assertEqual((before.citation.commit, after.citation.commit), (old, new))
