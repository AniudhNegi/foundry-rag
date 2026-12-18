from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory

from foundry_rag.answering import answer, preview
from foundry_rag.azure_search import _decode
from foundry_rag.azure_search_publication import _metadata
from foundry_rag.contracts import Modality, SourceState, SourceVersion
from foundry_rag.entra_api import _citation_location
from foundry_rag.retrieval import Scope, hybrid_retrieve
from foundry_rag.video_ingestion import Observation, ingest_video, video_chunks
from test_audio_ingestion import Checkpoints
from foundry_rag.video_macos import MacVideoOCR


SOURCE = SourceVersion("tenant", "synthetic-film", "v1", "acl", Modality.VIDEO)
VIDEO = b"generated mock motion asset"


def visual(_, start, end):
    if start == 0:
        return [Observation("scene", 100, 900, "A blue sailboat appears.", 350)]
    if start == 1000:
        board = Observation("ocr", 100, 800, "Stage label: Silver Bridge", 200)
        return [board, board]
    return []


def dialogue(_, start, end):
    return [Observation("narration", 20, 240, "Wait for the green bell.")] if start == 2000 else []


def build(store, **kw):
    args = dict(inspect_visual=visual, transcribe=dialogue, duration_ms=2500, window_ms=1000,
                checkpoints=store, visual_version="synthetic-v1", narration_version="synthetic-v1")
    return video_chunks(kw.pop("source", SOURCE), kw.pop("video", VIDEO), **(args | kw))


class VideoTests(TestCase):
    def test_three_local_cases_resolve_exact_independent_timeline_evidence(self):
        scope = Scope("tenant", (replace(SOURCE, state=SourceState.ACTIVE),))
        rows = build(Checkpoints())
        self.assertEqual(len(rows), 3)
        for terms, quote, coords in (
            ("sailboat", "blue sailboat", ("scene", 100, 900, 350)),
            ("Stage label", "Silver Bridge", ("ocr", 1100, 1800, 1200)),
            ("green bell", "green bell", ("narration", 2020, 2240, None)),
        ):
            with self.subTest(coords=coords):
                def search(query, filter_, _):
                    self.assertIn(SOURCE.key, filter_)
                    return [c for c in rows if query in c.text]
                ranked = hybrid_retrieve(terms, authorize=lambda: scope, bm25=search, dense=search)
                chunk, = ranked.evidence
                def choose(*, evidence, **_):
                    self.assertEqual(evidence[0]["video_track"], coords[0])
                    return [{"evidence_id": chunk.key, "quote": quote}]
                result = answer(terms, ranked.evidence, authorize=lambda: scope, choose_quotes=choose)
                claim, = result.claims
                cite = preview(claim.evidence_id, authorize=lambda: scope,
                               find_metadata=lambda _: chunk, read_preview=lambda citation: citation)
                self.assertEqual((cite.video_track, cite.start_ms, cite.end_ms, cite.frame_ms), coords)
                self.assertEqual(_citation_location(cite)["locator"]["video_track"], coords[0])
                self.assertEqual(_citation_location(cite)["locator"].get("frame_ms"), coords[-1])
                decoded = _decode({**_metadata(chunk, "model-v1"), "text": chunk.text}, scope, "model-v1")
                self.assertEqual(decoded.citation.video_track, cite.video_track)
                self.assertEqual(decoded.key, chunk.key)
                self.assertIsNone(preview(claim.evidence_id, authorize=lambda: Scope("tenant", ()),
                                          find_metadata=lambda _: chunk, read_preview=Mock()))

    def test_retry_preserves_visual_when_narration_crashes_and_skips_empty_tracks(self):
        store = Checkpoints()
        vis = Mock(side_effect=visual)
        words = Mock(side_effect=[[], OSError("synthetic worker failure")])
        with self.assertRaises(OSError):
            build(store, inspect_visual=vis, transcribe=words)
        self.assertEqual(len(store.rows), 3)
        vis.reset_mock()
        words = Mock(side_effect=dialogue)
        chunks = build(store, inspect_visual=vis, transcribe=words)
        self.assertEqual([call.args[1] for call in vis.call_args_list], [2000])
        self.assertEqual([call.args[1] for call in words.call_args_list], [1000, 2000])
        never = Mock(side_effect=AssertionError("checkpointed"))
        self.assertEqual(build(store, inspect_visual=never, transcribe=never), chunks)
        with self.assertRaises(AssertionError):
            build(store, video=VIDEO + b"modified", inspect_visual=never)
        with self.assertRaises(AssertionError):
            build(store, source=replace(SOURCE, version="v2"), inspect_visual=never)

    def test_same_time_narration_and_visual_have_distinct_keys(self):
        observations = [Observation("ocr", 20, 240, "same text", 120),
                        Observation("scene", 20, 240, "same text", 120)]
        chunks = build(Checkpoints(), duration_ms=1000, inspect_visual=lambda *_: observations,
                       transcribe=lambda *_: [Observation("narration", 20, 240, "same text")])
        self.assertEqual(len({c.citation.key for c in chunks}), 3)
        self.assertEqual(len({c.key for c in chunks}), 3)

    def test_reject_wrong_track_out_of_window_and_corrupt_checkpoints(self):
        for extract in (
            [Observation("scene", 999, 1001, "too late", 1000)],
            [Observation("narration", 20, 55, "wrong track")],
            [Observation("ocr", 10, 50, "too many", 20)] * 33,
        ):
            with self.assertRaises(ValueError):
                build(Checkpoints(), inspect_visual=lambda *_: extract)
        store = Checkpoints()
        build(store)
        store.rows[next(iter(store.rows))] = b'{"key":"other-version","rows":[]}'
        with self.assertRaises(ValueError):
            build(store)


    def test_local_adapter_pins_bytes_and_uses_actual_not_requested_frame(self):
        fields = {"requested_ms": 1500, "frame_ms": 1459, "lines": ["Silver Bridge"]}
        def run(command, **kwargs):
            self.assertEqual(Path(command[1]).read_bytes(), VIDEO)
            self.assertEqual(command[2:], ["1500"])
            self.assertEqual(kwargs["timeout"], 30)
            return SimpleNamespace(stdout=json.dumps([fields]).encode())
        with patch("foundry_rag.video_macos.subprocess.run", side_effect=run), MacVideoOCR(sys.executable, VIDEO) as extract:
            self.assertEqual(extract(VIDEO, 1000, 2000), [Observation("ocr", 459, 460, "Silver Bridge", 459)])
            with self.assertRaises(ValueError):
                extract(b"wrong", 1000, 2000)
            fields["frame_ms"] = 1600
            with self.assertRaises(ValueError):
                extract(VIDEO, 1000, 2000)
        self.assertFalse(extract.path.exists())


    def test_narration_adapter_checks_pinned_time(self):
        data = [{"start_ms": 25, "end_ms": 112, "text": "Synthetic"},
                {"start_ms": 112, "end_ms": 210, "text": "narration"}]
        with (patch("foundry_rag.video_macos.subprocess.run") as run,
              MacVideoOCR(sys.executable, VIDEO, speech=sys.executable) as extract):
            run.return_value = SimpleNamespace(stdout=json.dumps(data).encode())
            self.assertEqual(extract.transcribe(VIDEO, 1000, 2000),
                             [Observation("narration", 25, 210, "Synthetic narration")])
            self.assertEqual(run.call_args.args[0][2:], ["1000", "2000"])
            data[1]["end_ms"] = 1001
            run.return_value = SimpleNamespace(stdout=json.dumps(data).encode())
            with self.assertRaises(ValueError):
                extract.transcribe(VIDEO, 1000, 2000)

    def test_publication_preserves_track_and_source_version(self):
        catalog = Mock()
        catalog.stage.return_value = "staged-revision"
        blob, search = Mock(), Mock()
        ingest_video(SOURCE, VIDEO, duration_ms=2500, window_ms=1000,
                     inspect_visual=visual, transcribe=dialogue, checkpoints=Checkpoints(),
                     visual_version="synthetic-v1", narration_version="synthetic-v1",
                     catalog=catalog, blob_writer=blob, search_writer=search,
                     embed=Mock(), expected_revision="prior")
        catalog.stage.assert_called_once_with(SOURCE, "prior")
        citations = [call.args[0] for call in blob.save.call_args_list]
        self.assertEqual([(c.source.version, c.video_track) for c in citations],
                         [("v1", "scene"), ("v1", "ocr"), ("v1", "narration")])
        chunks = search.publish.call_args.args[1]
        self.assertEqual([c.citation for c in chunks], citations)
        self.assertEqual(search.publish.call_args.kwargs["expected_revision"], "staged-revision")


    def test_worker_exit_after_first_window_resumes_from_durable_checkpoints(self):
        class DiskCheckpoints:
            def __init__(self, directory):
                self.directory = Path(directory)

            def load(self, key):
                try:
                    return (self.directory / key).read_bytes()
                except FileNotFoundError:
                    return None

        script = """
from pathlib import Path
import os
import sys
from test_video_ingestion import build, dialogue

class SaveBeforeCrash:
    def load(self, key):
        return None

    def save(self, key, data):
        p = Path(sys.argv[1]) / key
        with p.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return data

def crash(video, start, end):
    if start == 1000:
        os._exit(17)
    return dialogue(video, start, end)

build(SaveBeforeCrash(), transcribe=crash)
"""
        with TemporaryDirectory() as directory:
            env = os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)}
            child = subprocess.run([sys.executable, "-c", script, directory], env=env, timeout=15)
            self.assertEqual(child.returncode, 17)
            self.assertEqual(len(list(Path(directory).iterdir())), 3)
            reader = DiskCheckpoints(directory)
            reader.save = Mock(side_effect=lambda key, data: data)
            vis, speech = Mock(side_effect=visual), Mock(side_effect=dialogue)
            result = build(reader, inspect_visual=vis, transcribe=speech)
            self.assertEqual([call.args[1] for call in vis.call_args_list], [2000])
            self.assertEqual([call.args[1] for call in speech.call_args_list], [1000, 2000])
            self.assertEqual(result, build(Checkpoints()))
