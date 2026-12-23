"""Incremental Git snapshot reconciliation and fenced code publication."""

from collections import defaultdict
from dataclasses import dataclass

from ..catalog.cosmos_scope import access_database
from ..extractors.code_snapshot import CodeSnapshot, load_code_snapshot
from ..contracts import Modality, SourceState, SourceVersion, digest
from ..catalog.cosmos_publication import CatalogError, CosmosPublicationCatalog
from ..document_flow import ingest_document
from .github_app import GitHubDenied
from .github_snapshot import SnapshotPin

_PIPELINE = 'git-incremental-v1'


@dataclass(frozen=True)
class CodeDelta:
    added: tuple
    changed: tuple
    removed: tuple
    renamed: tuple
    unchanged: tuple


def file_delta(previous, current):
    """Compare retained evidence; infer only unambiguous byte-identical renames."""
    if not isinstance(current, CodeSnapshot) or (previous is not None and (
            not isinstance(previous, CodeSnapshot)
            or (previous.source.tenant_id, previous.source.source_id, previous.source.access_policy_id) != (
                current.source.tenant_id, current.source.source_id, current.source.access_policy_id))):
        raise ValueError('snapshot diff requires one trusted source and policy')

    def paths(snapshot):
        groups = defaultdict(list)
        if snapshot is not None:
            for item in snapshot.evidence:
                chunk, cite = item.chunk, item.chunk.citation
                if cite.source != snapshot.source or cite.commit != snapshot.source.version:
                    raise ValueError('snapshot evidence crosses publication scope')
                groups[cite.path].append([cite.line_start, cite.line_end, chunk.content_hash,
                                          item.language, item.symbol, item.mode])
        return {path: digest(sorted(items, key=lambda x: (x[0], x[1], x[2]))) for path, items in groups.items()}

    before, after = paths(previous), paths(current)
    common = before.keys() & after.keys()
    removed, added = before.keys() - after.keys(), after.keys() - before.keys()
    old_hashes, new_hashes = defaultdict(list), defaultdict(list)
    for path in removed:
        old_hashes[before[path]].append(path)
    for path in added:
        new_hashes[after[path]].append(path)
    renamed = tuple(sorted((old[0], new_hashes[key][0]) for key, old in old_hashes.items()
                           if len(old) == 1 and len(new_hashes[key]) == 1))
    return CodeDelta(tuple(sorted(added - {new for _, new in renamed})),
                     tuple(sorted(p for p in common if before[p] != after[p])),
                     tuple(sorted(removed - {old for old, _ in renamed})), renamed,
                     tuple(sorted(p for p in common if before[p] == after[p])))


def incremental_embed(embed, previous, current, reusable, *, embedding_version, dimensions):
    """Reuse only prior active, same-scope vectors explicitly provided by a trusted reader."""
    if not isinstance(embedding_version, str) or not embedding_version or type(dimensions) is not int or dimensions < 1:
        raise ValueError('invalid embedding settings')
    file_delta(previous, current)
    wanted = {c.text for c in current.chunks}
    eligible = {c.text for c in previous.chunks} if previous is not None else set()
    reusable = reusable or {}
    vectors = {text: tuple(value) for text, value in reusable.items() if text in eligible & wanted}
    for values in vectors.values():
        if len(values) != dimensions:
            raise ValueError('cached vector dimensions do not match')

    def apply(texts):
        missing = tuple(dict.fromkeys(text for text in texts if text not in vectors))
        if missing:
            result = tuple(embed(list(missing)))
            if len(result) != len(missing):
                raise ValueError('embedding response count does not match')
            vectors.update(zip(missing, result))
        return [vectors[text] for text in texts]

    return apply


class _GuardedCatalog:
    """Use the underlying publication-row CAS, with an authoritative ref recheck at activation."""

    def __init__(self, catalog, verify):
        self.catalog, self.verify = catalog, verify

    def stage(self, source, revision):
        return self.catalog.stage(source, revision) if self.verify() else None

    def candidate(self, source, chunks, previews):
        candidate = self.catalog.candidate(source, chunks, previews)
        verify = self.verify

        class Checked:
            def activate(self, *args, **kwargs):
                return verify() and candidate.activate(*args, **kwargs)

        return Checked()


class GitReconciler:
    """A webhook starts a reconcile; it is never the authority for current head."""

    def __init__(self, workflow, catalog_for, *, stage_binding=None, parse=load_code_snapshot):
        self.workflow, self.catalog_for, self.stage_binding, self.parse = workflow, catalog_for, stage_binding, parse

    def _head(self, pin):
        self.workflow.source.check(pin)
        head = self.workflow.source.resolve(pin.installation, pin.repository, pin.tenant,
                                            pin.collection, pin.policy, pin.branch)
        if head.source_id != pin.source_id or head.epoch != pin.epoch:
            raise GitHubDenied('Git reconciliation scope changed')
        return head

    def observe(self, pin):
        if not isinstance(pin, SnapshotPin):
            raise ValueError('expected a registered snapshot pin')
        catalog = self.catalog_for(pin)
        for _ in range(4):
            # Capture the revision BEFORE asking GitHub; an older response cannot overwrite a newer observation.
            revision = catalog.revision()
            head = self._head(pin)
            source = SourceVersion(head.tenant, head.source_id, head.commit, head.policy, Modality.CODE, SourceState.STAGED)
            row = catalog.observe(source, head.commit, _PIPELINE, revision)
            if row is None:
                continue
            if row.get('revoked') or not row.get('desired'):
                return None
            if self.stage_binding is not None:
                self.stage_binding(head)
            self.workflow.catalog.reserve(head)
            return head, row['desired']['epoch']
        raise CatalogError('Git desired commit changed concurrently')

    def apply(self, pin, *, blob_writer, search_writer, embed, previous=None,
              read_active_vectors=None, excludes=(), dimensions=1536, embedding_version='default'):
        observed = self.observe(pin)
        if observed is None:
            return 'revoked', None
        head, epoch = observed
        if head.key != pin.key:
            return 'superseded', head
        catalog = self.catalog_for(head)
        catalog.fence_epoch = epoch
        active = catalog.active_source()
        if active is not None and active.version == head.commit:
            return 'current', head
        if previous is not None and (active is None or previous.source.key != active.key
                                     or previous.source.access_policy_id != active.access_policy_id):
            raise ValueError('incremental comparison requires the actual active snapshot')
        if self.workflow.process(head.key) is None:
            return 'revoked', head
        current = self.parse(head.key, workflow=self.workflow, excludes=excludes)
        if (current.source.version, current.source.source_id, current.source.tenant_id,
                current.source.access_policy_id) != (head.commit, head.source_id, head.tenant, head.policy):
            raise CatalogError('Parsed evidence does not match desired Git snapshot')
        revision = catalog.revision()

        def verify():
            wanted = self._head(head)
            return wanted.key == head.key and catalog.permits(current.source, epoch)

        delta = file_delta(previous, current)
        if not current.chunks:
            # A positively observed empty safe manifest must not leave removed code searchable.
            if not verify() or not catalog.clear_active_for_desired(current.source, epoch, revision):
                raise CatalogError('Empty Git snapshot lost its publication fence')
            return 'empty', delta
        cached = read_active_vectors(previous, embedding_version) if previous is not None and read_active_vectors else None
        ingest_document(current.source, current.chunks, catalog=_GuardedCatalog(catalog, verify),
                        blob_writer=blob_writer, search_writer=search_writer,
                        embed=incremental_embed(embed, previous, current, cached,
                                                embedding_version=embedding_version, dimensions=dimensions),
                        expected_revision=revision)
        return 'published', delta


def cosmos_catalog_for(access):
    return lambda pin: CosmosPublicationCatalog(access.endpoint, pin.tenant, pin.source_id,
                                                 access.get_token, request=access.request, database=access_database(access))


def connect_source_binding(access, pin):
    """Create-only protected Sources binding; never revive or overwrite another binding."""
    from ..blob_ingress import CosmosIngressStore
    if not isinstance(pin, SnapshotPin):
        raise ValueError('invalid Git source binding')
    from .repository_entitlements import pin_scope
    key = digest('source', pin.tenant, pin.source_id)
    expected = dict(**pin_scope(pin), id=key, sourceKey=key, source=pin.source_id,
                    kind='github_source', status='queued')
    existing = access._read(key)
    row = existing if existing is not None else CosmosIngressStore(access).create('sources', expected)
    if (not isinstance(row, dict) or row.get('status') not in ('queued', 'ready')
            or any(row.get(k) != v for k, v in expected.items() if k != 'status')):
        raise CatalogError('Git source binding conflicts with the authorized selection')
    return pin.source_id
