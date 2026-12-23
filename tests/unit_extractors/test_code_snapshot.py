"""Generated-only T28 fixtures using the actual archive, retrieval, and citation contracts."""

from dataclasses import replace
from hashlib import sha256
import gzip
import io
import tarfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from foundry_rag.answering import answer, preview
from foundry_rag.azure_blob import BlobError
from foundry_rag.code_snapshot import SnapshotParseError, load_code_snapshot, parse_snapshot
from foundry_rag.contracts import SourceState
from foundry_rag.github_snapshot import SnapshotArtifact, SnapshotBlobStore, SnapshotPin
from foundry_rag.retrieval import Scope, hybrid_retrieve


SHA = 'b' * 40
PIN = SnapshotPin(10, 20, 30, 40, 'tenant', 'engineering', 'private-code', 1, 'main', SHA)
VERSION = '2026-12-18T14:00:00.0000000Z'


def tar(entries, *, root='fixture-repository'):
    container = io.BytesIO()
    with tarfile.open(fileobj=container, mode='w:gz') as archive:
        for path, data in entries:
            member = tarfile.TarInfo(f'{root}/{path}')
            if data is None:
                member.type = tarfile.SYMTYPE
                member.linkname = '/outside'
                archive.addfile(member)
            else:
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
    return container.getvalue()


class CodeSnapshotTests(TestCase):
    def test_plain_text_repository_file_is_indexed_with_exact_line_citation(self):
        parsed = parse_snapshot(PIN, tar([('tie-break.txt', b'Equal scores use passage ID order.\n')]))
        self.assertEqual(len(parsed.chunks), 1)
        cite = parsed.chunks[0].citation
        self.assertEqual((cite.path, cite.commit, cite.line_start, cite.line_end),
                         ('tie-break.txt', SHA, 1, 1))

    def test_end_to_end_evidence_has_exact_commit_path_and_lines(self):
        data = tar([
            ('retrieval.py', b'# module\r\n\r\ndef rrf_limit():\r\n    return 12\r\n\r\nRANKS = 4\r\n'),
            ('src/selector.ts', b'export function choose() {\n    return 4;\n}\n'),
            ('broken.py', b'def broken(:\n    return "usable fallback line"\n'),
            ('binary.py', b'\x00\xfflooks-like-code'), ('link.py', None),
            ('generated/output.py', b'EXCLUDE_GENERATED = 1\n'),
            ('nested/.env.dev', b'FIXTURE_PATH_SECRET=never-expose\n'),
            ('example_config.py', b'client_secret = "do-not-publish-synthetic-value"\n'),
        ])
        parsed = parse_snapshot(PIN, data, excludes=('generated/*',))
        active = replace(parsed.source, state=SourceState.ACTIVE)
        scope = Scope('tenant', (active,))
        ranked = hybrid_retrieve('What is the RRF limit?', authorize=lambda: scope,
                                 bm25=lambda *_: [c for c in parsed.chunks if 'return 12' in c.text],
                                 dense=lambda *_: parsed.chunks)
        chosen = next(c for c in ranked.evidence if 'return 12' in c.text)
        result = answer('What is the RRF limit?', ranked.evidence, authorize=lambda: scope,
                        choose_quotes=lambda **_: [{'evidence_id': chosen.key, 'quote': 'return 12'}])
        cite, = [claim.citation for claim in result.claims]
        self.assertEqual((cite.path, cite.commit, cite.line_start, cite.line_end), ('retrieval.py', SHA, 3, 4))
        self.assertEqual(preview(chosen.key, authorize=lambda: scope, find_metadata=lambda _: chosen,
                                 read_preview=lambda candidate: chosen.text if candidate == cite else None),
                         'def rrf_limit():\n    return 12')
        self.assertTrue(any(e.symbol == 'rrf_limit' and e.language == 'python' for e in parsed.evidence))
        self.assertTrue(any(e.symbol == 'choose' and e.language == 'typescript' for e in parsed.evidence))
        broken, = [e for e in parsed.evidence if e.chunk.citation.path == 'broken.py']
        self.assertEqual((broken.mode, broken.chunk.citation.line_start, broken.chunk.citation.line_end),
                         ('line_fallback', 1, 2))
        self.assertIn('usable fallback line', broken.chunk.text)
        payload = '\n'.join(c.text for c in parsed.chunks)
        for forbidden in ('never-expose', 'do-not-publish', 'EXCLUDE_GENERATED', 'looks-like-code'):
            self.assertNotIn(forbidden, payload)
        self.assertEqual(dict(parsed.skipped), {'binary': 1, 'excluded': 1, 'secret': 2, 'special': 1})

    def test_rejects_traversal_duplicates_corruption_and_inflated_gzip(self):
        safe = tar([('main.py', b'return_value = 1\n')])
        for bad in (tar([('../escape.py', b'bad')]),
                    tar([('main.py', b'a'), ('main.py', b'b')]),
                    safe[:-4]):
            with self.assertRaises(SnapshotParseError):
                parse_snapshot(PIN, bad)
        with patch('foundry_rag.code_snapshot.MAX_EXPANDED', 512):
            with self.assertRaises(SnapshotParseError):
                parse_snapshot(PIN, safe)

    def test_long_line_does_not_shift_evidence_for_following_lines(self):
        data = tar([('breakage.py', b'not valid(\n' + b'x'*300 + b'\n' + b'print(42)\n')])
        parsed = parse_snapshot(PIN, data, limit=128)
        line = next(c for c in parsed.chunks if '42' in c.text)
        self.assertEqual((line.citation.line_start, line.citation.line_end), (3, 3))

    def test_pipeline_reads_and_verifies_only_the_selected_blob_version(self):
        data = tar([('retrieval.py', b'def limit():\n    return 12\n')])
        artifact = SnapshotArtifact('snapshots', f'github/{PIN.key}/{SHA}.tar.gz',
                                    VERSION, '"expected"', sha256(data).hexdigest(), len(data))
        get = Mock(return_value=(200, {'ETag': '"expected"', 'x-ms-version-id': VERSION}, data))
        storage = SnapshotBlobStore('https://fixture.blob.core.windows.net', lambda: 'synthetic', get=get)
        catalog = Mock()
        catalog.load_pin.return_value = PIN
        catalog.staged_artifact.return_value = artifact
        workflow = SimpleNamespace(catalog=catalog, source=Mock(), artifacts=storage)
        parsed = load_code_snapshot(PIN.key, workflow=workflow)
        self.assertEqual(len(parsed.chunks), 1)
        url, headers, count = get.call_args.args
        self.assertIn('?versionid=2026-12-18T14%3A00%3A00.0000000Z', url)
        self.assertEqual((headers['If-Match'], count), ('"expected"', len(data)))
        self.assertEqual(workflow.source.check.call_count, 3)
        get.return_value = (200, {'ETag': '"expected"', 'x-ms-version-id': VERSION}, gzip.compress(b'not the selected file'))
        with self.assertRaises(BlobError):
            load_code_snapshot(PIN.key, workflow=workflow)
