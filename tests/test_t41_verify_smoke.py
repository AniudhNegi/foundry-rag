"""Validate receipt structure with fake rows; these are not live results."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from foundry_rag.contracts import digest
from t41_verify_smoke import FAULTS, FORMAT, MARKERS, verify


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
            row = dict(modality=modality,source_id=source,source_version=version,tenant=tenant,
                       input_pin="d"*40 if modality=="code" else "c"*64,
                       evidence_kind="authenticated-live-readback",ready=True,
                       browser_answer_http=200,api_answer_http=200,preview_http=200,
                       outside_reader_http=404,revoked_answer_http=404,revoked_preview_http=404,
                       restricted_model_context_absent=True,preview_path=url,
                       claim={"version":version,"locator":locator,"citation_url":url,"quote":MARKERS[modality]},
                       preview={"version":version,"locator":locator,"text":MARKERS[modality]},
                       traces=[dict(stage=s,version_key=digest(tenant,source,version),
                                    outcome="ok",trace_id="1"*32) for s in
                               ("publish","embed","index","query","retrieve","rerank","generate","preview")])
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
