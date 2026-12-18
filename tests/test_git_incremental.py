"""Use a disposable local Git remote and actual Cosmos publication-row CAS."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock

from foundry_rag.answering import answer
from foundry_rag.azure_blob import BlobSlice
from foundry_rag.code_snapshot import parse_snapshot
from foundry_rag.cosmos_publication import CosmosPublicationCatalog
from foundry_rag.git_incremental import GitReconciler
from foundry_rag.github_snapshot import SnapshotPin
from foundry_rag.publication import PublicationError, publish
from foundry_rag.retrieval import Scope
from test_cosmos_publication import FakeCosmos


class Index:
    def __init__(self):
        self.rows = {}
        self.hook = None

    def present_ids(self, source_key, embedding_version):
        return {k for k, v in self.rows.items() if v.chunk.citation.source.key == source_key
                and v.embedding_version == embedding_version}

    def upsert(self, records):
        if self.hook:
            hook, self.hook = self.hook, None
            hook()
        self.rows.update((r.chunk.key, r) for r in records)
        return {r.chunk.key: True for r in records}

    def publish(self, source, chunks, **kwargs):
        return publish(source, chunks, dimensions=2, embedding_version='fixture-v1', index=self, **kwargs)


@skipUnless(shutil.which('git'), 'local Git fixture requires git')
class IncrementalGitTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.repo, self.remote = self.home / 'checkout', self.home / 'remote.git'
        self.git('init', '-qb', 'main', str(self.repo), here=self.home)
        self.git('init', '--bare', '-q', str(self.remote), here=self.home)
        self.git('remote', 'add', 'fixture', str(self.remote))
        self.write('retrieval.py', 'def rrf_limit():\n    return 8\n')
        self.write('tie_break.py', 'def break_tie(rows):\n    return sorted(rows)\n')
        self.write('pilot.py', 'PILOT_MARKER = "generated preview"\n')
        self.baseline = self.commit('baseline')
        self.store = FakeCosmos()
        self.index = Index()
        self.workflow = Mock()
        self.workflow.source.resolve.side_effect = lambda *_: self.pin(self.head())
        self.workflow.process.return_value = object()
        self.blob = SimpleNamespace(save=lambda cite, data: BlobSlice(
            cite.key, 'derived', f'{cite.commit}/{cite.key}', '2026-12-18T14:00:00.0000000Z',
            '"fixture"', 0, len(data)))
        self.reconciler = GitReconciler(self.workflow, self.catalog, parse=self.parse)

    def git(self, *args, here=None):
        return subprocess.check_output(['git', '-c', 'user.name=Synthetic Fixture',
                                        '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgSign=false', *args],
                                       cwd=here or self.repo, stderr=subprocess.PIPE)

    def write(self, path, content):
        (self.repo / path).write_text(content)

    def head(self):
        return self.git('--git-dir', str(self.remote), 'rev-parse', 'refs/heads/main', here=self.home).decode().strip()

    def commit(self, message, *, force=False):
        self.git('add', '--all')
        self.git('commit', '-qm', message)
        options = ('--force',) if force else ()
        self.git('push', '-q', *options, 'fixture', 'HEAD:refs/heads/main')
        return self.head()

    def pin(self, sha):
        return SnapshotPin(10, 20, 30, 40, 'tenant', 'code', 'policy', 1, 'main', sha)

    def catalog(self, pin):
        return CosmosPublicationCatalog('https://example.documents.azure.com', pin.tenant, pin.source_id,
                                        lambda: 'fixture', request=self.store.request)

    def parse(self, key, *, workflow, excludes=()):
        pin = self.pin(self.head())
        self.assertEqual(pin.key, key)
        snapshot = self.git('--git-dir', str(self.remote), 'archive', '--format=tar.gz',
                            '--prefix=fixture/', pin.commit, here=self.home)
        return parse_snapshot(pin, snapshot, excludes=excludes)

    def apply(self, sha, **kw):
        embed = kw.pop('embed', lambda texts: [[0.1, 0.2] for _ in texts])
        return self.reconciler.apply(self.pin(sha), blob_writer=self.blob, search_writer=self.index,
                                     embed=embed, dimensions=2,
                                     embedding_version='fixture-v1', **kw)

    def visible(self, active):
        scope = Scope('tenant', (active,))
        return [item.chunk for item in self.index.rows.values() if scope.permits(item.chunk)]

    def update_with_rename(self):
        self.write('retrieval.py', 'def rrf_limit():\n    return 12\n')
        self.git('mv', 'tie_break.py', 'rank_ties.py')
        self.git('rm', '-q', 'pilot.py')
        return self.commit('update')

    def test_branch_updates_rename_remove_and_late_delivery_cannot_restore_baseline(self):
        old_pin = self.pin(self.baseline)
        old = self.parse(old_pin.key, workflow=self.workflow)
        self.assertEqual(self.apply(self.baseline)[0], 'published')
        new = self.update_with_rename()
        reads = Mock(return_value={c.text: [0.1, 0.2] for c in old.chunks})
        embed = Mock(side_effect=lambda texts: [[0.1, 0.2] for _ in texts])
        result, delta = self.apply(new, previous=old, read_active_vectors=reads, embed=embed)
        reads.assert_called_once_with(old, 'fixture-v1')
        embed.assert_called_once_with(['def rrf_limit():\n    return 12'])
        self.assertEqual((result, delta.changed, delta.renamed, delta.removed),
                         ('published', ('retrieval.py',), (('tie_break.py', 'rank_ties.py'),), ('pilot.py',)))
        self.assertEqual(self.apply(self.baseline)[0], 'superseded')
        active = self.catalog(old_pin).active_source()
        self.assertEqual(active.version, new)
        visible = self.visible(active)
        self.assertEqual({v.citation.path for v in visible}, {'rank_ties.py', 'retrieval.py'})
        self.assertTrue(all(v.citation.commit == new for v in visible))
        limit = next(v for v in visible if v.citation.path == 'retrieval.py')
        found = answer('What is the current limit?', visible, authorize=lambda: Scope('tenant', (active,)),
                       choose_quotes=lambda **_: [{'evidence_id': limit.key, 'quote': 'return 12'}])
        claim, = found.claims
        self.assertEqual((claim.citation.commit, claim.citation.line_start, claim.citation.line_end), (new, 1, 2))

    def test_force_push_and_missed_event_reconcile_current_ref_not_ancestry(self):
        self.apply(self.baseline)
        first = self.update_with_rename()
        self.apply(first)
        self.git('reset', '--hard', self.baseline)
        self.write('retrieval.py', 'def rrf_limit():\n    return 20\n')
        forced = self.commit('non-descendant update', force=True)
        # A periodic check using an older registered pin reserves GitHub's currently observed commit.
        head, _ = self.reconciler.observe(self.pin(first))
        self.assertEqual(head.commit, forced)
        self.assertEqual(self.apply(forced)[0], 'published')
        self.assertEqual(self.apply(first)[0], 'superseded')
        self.assertEqual(self.catalog(self.pin(first)).active_source().version, forced)

    def test_head_move_during_indexing_leaves_previous_searchable(self):
        self.apply(self.baseline)
        new = self.update_with_rename()

        def advance():
            self.write('retrieval.py', 'def rrf_limit():\n    return 42\n')
            self.commit('concurrent push')

        self.index.hook = advance
        with self.assertRaises(PublicationError):
            self.apply(new)
        self.assertEqual(self.catalog(self.pin(new)).active_source().version, self.baseline)
        newest = self.head()
        self.assertNotEqual(newest, new)
        self.assertEqual(self.apply(newest)[0], 'published')

    def test_empty_current_snapshot_retires_old_evidence_without_indexing_secrets(self):
        self.apply(self.baseline)
        for p in ('retrieval.py', 'tie_break.py', 'pilot.py'):
            self.git('rm', '-q', p)
        self.write('notes.bin', 'unsupported')
        version = self.commit('remove all supported files')
        self.assertEqual(self.apply(version)[0], 'empty')
        self.assertIsNone(self.catalog(self.pin(version)).active_source())
