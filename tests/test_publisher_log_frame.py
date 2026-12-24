"""Use the real publisher CLI, with transcript formatting and live-log failures."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/publisher_log_frame.py"
TIMESTAMP = "2026-12-24T04:25:01.1234567Z "


class TestPublisherLogFrame(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        # Shapes and lengths representative of the actual >1024-char
        # published release receipts, without using any real release data.
        digest = "a" * 64
        row = dict(commit="b"*40, sha256=digest, scan_sha256=digest,
                   queue_contract=digest, host_contract=digest, size=12345,
                   worker_behavior={f"adapter-{i}": digest for i in range(8)})
        self.raw = {
            "dual-manifest": json.dumps(dict(run="c41fmock1", baseline=row, candidate=row,
                                      wire=dict(sha256=digest, bytes=12345)), sort_keys=True).encode(),
            "receipt": (json.dumps(dict(source_commit="b"*40, platform="linux/amd64",
                       images={role:dict(config=digest, manifest=digest, archive=digest,
                                        layers=[digest]*3) for role in ("api","worker","reranker")}),
                       sort_keys=True)+"\n").encode(),
        }
        self.assertGreater(len(self.raw["dual-manifest"]),2049)
        self.assertGreater(len(self.raw["receipt"]),1019)
        self.frames = {}
        for label, raw in self.raw.items():
            path = self.dir / (label+".json")
            path.write_bytes(raw)
            result = self.cli("emit", label, path)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.frames[label] = result.stdout.decode().splitlines()
            self.assertGreater(len(self.frames[label]), 2)
            self.assertLess(max(map(len,self.frames[label]))+100,1024)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str,args)],
                              capture_output=True)

    def decode(self, label, rows, pin=None, output=None):
        log=self.dir/"runner.log"
        log.write_text("\n".join(rows)+"\n")
        out=output or self.dir/"decoded.json"
        return self.cli("decode",label,pin or sha256(self.raw[label]).hexdigest(),log,out),out

    def test_exact_roundtrip_all_github_log_prefix_formats_and_interleaving(self):
        for i, prefix in enumerate(("",TIMESTAMP,"publisher\tBuild, scan, and pin\t"+TIMESTAMP)):
            for label in self.raw:
                rows=["image-wire-bytes=123", "wire-bytes=456", "wire-sha256="+"b"*64]
                # Interleave whole unrelated frame; reconstruct in index order.
                rows += [prefix+x for x in reversed(self.frames["receipt"]+self.frames["dual-manifest"])]
                result,out=self.decode(label,rows,output=self.dir/f"verified-{i}-{label}.json")
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(out.read_bytes(),self.raw[label])
                self.assertEqual(out.stat().st_mode & 0o777,0o600)
                self.assertEqual(result.stdout,b"")

    def test_incomplete_duplicate_truncated_mixed_or_corrupt_rejected(self):
        rows=self.frames["dual-manifest"]
        first=rows[0]; last=rows[-1]
        fields=first.split(" ")
        mixed=" ".join(fields[:3]+["b"*64]+fields[4:])
        variants=[rows[:-1],rows+[first],[first[:-1],*rows[1:]],
                  [mixed,*rows[1:]],rows[:-1]+[last[:-1]],
                  [" ".join(fields[:2]+["1/999"]+fields[3:]),*rows[1:]],
                  [first[:-1]+("A" if first[-1]!="A" else "B"),*rows[1:]]]
        for bad in variants:
            with self.subTest():
                result,out=self.decode("dual-manifest",bad)
                self.assertNotEqual(result.returncode,0)
                self.assertFalse(out.exists())
                self.assertEqual(result.stdout,b"")
        result,out=self.decode("dual-manifest",rows,pin="c"*64)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(out.exists())

    def test_existing_output_never_overwritten(self):
        output=self.dir/"locked"
        output.write_bytes(b"previous")
        result,_=self.decode("receipt",self.frames["receipt"],output=output)
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(output.read_bytes(),b"previous")

    def test_entrypoints_wired_without_long_base64_or_wire_changes(self):
        workflow=(ROOT/".github/workflows/t40-private-publish.yml").read_text()
        for label in self.raw:
            self.assertIn("scripts/publisher_log_frame.py emit "+label+" ",workflow)
            self.assertNotIn("printf '"+label+"-base64=",workflow)
        self.assertIn("receipt-sha256=%s",workflow)
        self.assertIn('wire-sha256=%s',workflow)
