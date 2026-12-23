"""Validate synthetic receipts using spans emitted by the frozen runtime."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from foundry_rag.contracts import digest
from foundry_rag.operations import capture_query_trace, observe_with, operation
from t41_verify_smoke import FAULTS, FORMAT, MARKERS, preview_trace, successful_tree, verify


class T41ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.pins = {"run":"localt41","manifest_pin":"a"*64, "fixture_pin":"b"*64,
                     "fixture_hashes":{f:"c"*64 for f in FORMAT.values()}, "git_sha":"d"*40}
        self.body = {"run":"localt41","manifest_sha256":"a"*64,"fixture_sha256":"b"*64,
                     "git_sha":"d"*40,"modalities":[],"faults":{}}
        locations = {
            "pdf":{"page":2}, "text":{"line_start":2,"line_end":2},
            "code":{"path":"fixture.py","commit":"d"*40,"line_start":1,"line_end":1},
            "image":{"box":[.1,.1,.8,.8],"image_width":1280,"image_height":720,"image_provenance":"ocr"},
            "audio":{"start_ms":0,"end_ms":4000},
            "video":{"start_ms":10000,"end_ms":14999,"frame_ms":12000,"video_track":"ocr"},
        }
        for i, (modality, locator) in enumerate(locations.items(), 1):
            source = f"{i:064x}"
            version = "d"*40 if modality == "code" else "fixture-v1"
            tenant = "fixture-tenant"
            url = f"/v1/collections/synthetic-t22/sources/{source}/citations/" + "e"*64
            version_key = digest(tenant, source, version)
            traces = []
            with observe_with(traces.append), capture_query_trace() as query_receipt:
                with operation("publish", version=version_key):
                    with operation("index"), operation("embed"):
                        pass
                with operation("query", version=digest("operator-query", tenant, source)):
                    with operation("retrieve"), operation("embed"):
                        pass
                    with operation("rerank"):
                        pass
                    with operation("generate"):
                        pass
                with operation("preview"):
                    pass
            traces[-1].update(stream="fixture-replica", observed_utc_ms=12)
            query_trace_id, = query_receipt
            row = dict(modality=modality,source_id=source,source_version=version,tenant=tenant,
                       input_pin="d"*40 if modality=="code" else "c"*64,
                       evidence_kind="authenticated-live-readback",ready=True,
                       browser_answer_http=200,api_answer_http=200,preview_http=200,
                       outside_reader_http=404,revoked_answer_http=404,revoked_preview_http=404,
                       restricted_model_context_absent=True,preview_path=url,
                       claim={"version":version,"locator":locator,"citation_url":url,"quote":MARKERS[modality]},
                       preview={"version":version,"locator":locator,"text":MARKERS[modality]},
                       active_publication={"version": version, "version_key": version_key, "evidence_ids": ["e"*64]},
                       query_trace_id=query_trace_id, traces=traces,
                       preview_readback={"stream": "fixture-replica", "method": "GET", "path": url, "status": 200,
                                         "isolated_complete_slice": True, "start_utc_ms": 10,
                                         "end_utc_ms": 20, "access_utc_ms": 13})
            if modality=="audio":
                row["preview"].pop("text")
                row["preview"]["media_url"]=url+"/media"
                row.update(audio_preview_http=200,audio_media_type="audio/wav",audio_preview_verified=True,
                           revoked_audio_http=404)
            self.body["modalities"].append(row)
        for name, flags in FAULTS.items():
            self.body["faults"][name] = {"evidence_kind":"azure-observed","trace_id":"2"*32,
                                          "version_key":"3"*64, **{f:True for f in flags}}

    def check(self):
        return verify(self.body, **self.pins)

    def test_six_modalities_and_all_fault_receipts(self):
        self.assertEqual(self.check()["result"],"live-six-modality-receipt-validated")

    def test_rejects_mock_stale_or_missing_evidence(self):
        self.body["modalities"][0]["evidence_kind"]="local-mock"
        with self.assertRaises(ValueError): self.check()
        self.setUp()
        self.body["modalities"][0]["preview"]["version"]="other"
        with self.assertRaises(ValueError): self.check()
        self.setUp()
        self.body["faults"]["dead_letter_replay"]["evidence_kind"]="azure-controlled-injection"
        with self.assertRaisesRegex(ValueError,"actual Azure dead-letter"): self.check()
        self.setUp()
        del self.body["faults"]["duplicate_delivery"]
        with self.assertRaises(ValueError): self.check()

    def test_rejects_inactive_citation_and_missing_access_proof(self):
        for field, value in (("outside_reader_http", 200), ("restricted_model_context_absent", None),
                             ("revoked_preview_http", 200), ("revoked_audio_http", 200)):
            with self.subTest(field=field):
                self.setUp()
                row = next(r for r in self.body["modalities"] if r["modality"] == "audio")
                row[field] = value
                with self.assertRaises(ValueError):
                    self.check()
        self.setUp()
        self.body["modalities"][0]["active_publication"]["evidence_ids"] = ["f"*64]
        with self.assertRaisesRegex(ValueError, "absent from active publication"):
            self.check()

    def test_rejects_missing_foreign_or_unlinked_query(self):
        for action in ("missing", "foreign", "unlink", "no-rerank", "wrong-version"):
            with self.subTest(action=action):
                self.setUp()
                first, second, *_ = self.body["modalities"]
                if action == "missing":
                    del first["query_trace_id"]
                elif action == "foreign":
                    first["query_trace_id"] = second["query_trace_id"]
                    first["traces"].extend(second["traces"])
                elif action == "unlink":
                    next(t for t in first["traces"] if t["stage"] == "generate")["parent_span_id"] = "a"*16
                elif action == "no-rerank":
                    first["traces"] = [t for t in first["traces"] if t["stage"] != "rerank"]
                else:
                    next(t for t in first["traces"] if t["stage"] == "publish")["version_key"] = "f"*64
                with self.assertRaises(ValueError):
                    self.check()

    def test_rejects_ambiguous_or_wrong_preview(self):
        for field, value in (("path", "/other"), ("stream", "another-replica"),
                             ("access_utc_ms", 11), ("isolated_complete_slice", False)):
            with self.subTest(field=field):
                self.setUp()
                self.body["modalities"][0]["preview_readback"][field] = value
                with self.assertRaises(ValueError):
                    self.check()
        self.setUp()
        traces = self.body["modalities"][0]["traces"]
        traces.append({**traces[-1], "outcome": "denied", "trace_id": "7"*32})
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.check()

    def test_rejects_reused_source_and_duplicate_publication_ids(self):
        first, second, *_ = self.body["modalities"]
        second["source_id"] = first["source_id"]
        with self.assertRaisesRegex(ValueError, "reuse a source identity"):
            self.check()
        self.setUp()
        ids = self.body["modalities"][0]["active_publication"]["evidence_ids"]
        ids.append(ids[0])
        with self.assertRaisesRegex(ValueError, "absent from active publication"):
            self.check()

    def test_five_release_requires_negative_admission_and_every_other_fault(self):
        self.pins["run"] = self.body["run"] = "c41f00001"
        del self.pins["fixture_hashes"]["mp4"]
        video = self.body["modalities"].pop()
        self.body["release_profile"] = "five-modalities-video-parked"
        self.body["video_parked"] = {"evidence_kind": "authenticated-live-readback", "upload_http": 415,
                                     "upload_error_code":"unsupported_video", "video_provider_count": 0,
                                     "video_storage_count": 0, "video_blob_count": 0, "video_job_count":0,
                                     "video_event_count": 0, "video_provider_config_absent":True}
        self.assertEqual(self.check()["result"], "live-five-modality-receipt-validated")
        self.body["modalities"].append(video)
        with self.assertRaisesRegex(ValueError, "in-scope modality"):
            self.check()
        self.body["modalities"].pop()
        self.body["video_parked"]["upload_error_code"] = "validation_error"
        with self.assertRaisesRegex(ValueError, "negative video admission"):
            self.check()
        self.body["video_parked"]["upload_error_code"] = "unsupported_video"
        del self.body["faults"]["dead_letter_replay"]
        with self.assertRaisesRegex(ValueError, "fault and replay"):
            self.check()
