"""Join authorized document ingestion and queries to the existing provider ports."""

from dataclasses import dataclass

from .query.answering import Answer, answer, preview
from .providers.azure_blob import MAX_AUDIO_PREVIEW_BYTES, MAX_PREVIEW_BYTES
from .contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest
from .publication import PublicationError
from .query.retrieval import Scope
from .operations import operation


def ingest_document(source, chunks, *, catalog, blob_writer, search_writer, embed,
                    expected_revision, batch_size=8, audio_preview=None):
    """Publish a staged source after the trusted caller has authorized the worker."""
    if not isinstance(source, SourceVersion) or source.state is not SourceState.STAGED:
        raise ValueError("ingestion requires a staged source")
    if type(batch_size) is not int or not 1 <= batch_size <= 8:
        raise ValueError("ingestion batch must be between 1 and 8 chunks")
    chunks = tuple(chunks)
    if not chunks or any(not isinstance(c, Chunk) or c.citation.source != source for c in chunks):
        raise ValueError("all chunks must belong to the staged source")
    if len({c.key for c in chunks}) != len(chunks):
        raise ValueError("ingestion manifest contains duplicate chunks")
    by_citation = {}
    for chunk in chunks:
        if len(chunk.text) > 8192:
            raise ValueError("chunk is too large to embed")
        by_citation.setdefault(chunk.citation, []).append(chunk.text)
    is_audio = source.modality is Modality.AUDIO
    if is_audio != callable(audio_preview):
        raise ValueError("audio publication requires an exact playable clip builder")
    previews = {}
    total_audio_bytes = 0
    limit = MAX_AUDIO_PREVIEW_BYTES if is_audio else MAX_PREVIEW_BYTES
    for cite, text in by_citation.items():
        data = audio_preview(cite) if is_audio else "\n\n".join(text).encode("utf-8")
        if not isinstance(data, bytes) or not 1 <= len(data) <= limit:
            raise ValueError("a derived preview exceeds the size limit")
        if is_audio:
            total_audio_bytes += len(data)
            if total_audio_bytes > 32 * 1024 * 1024:
                raise ValueError("audio previews exceed the per-source budget")
        previews[cite] = data
    with operation("publish", version=source.key):
        return _publish(source, chunks, previews, is_audio, catalog, blob_writer, search_writer, embed,
                        expected_revision, batch_size)


def _publish(source, chunks, previews, is_audio, catalog, blob_writer, search_writer, embed, expected_revision, batch_size):
    revision = catalog.stage(source, expected_revision)
    if revision is None:
        raise PublicationError("ingestion authorization or source revision changed")
    store = blob_writer.save_audio if is_audio else blob_writer.save
    targets = tuple(store(cite, data) for cite, data in previews.items())
    candidate = catalog.candidate(source, chunks, targets)
    def embed_batch(texts):
        with operation("embed"):
            return embed(texts)
    with operation("index"):
        return search_writer.publish(source, chunks, batch_size=batch_size, embed=embed_batch,
                                     publication=candidate, expected_revision=revision)


@dataclass(frozen=True)
class DocumentPreview:
    citation: Citation
    content: bytes


class DocumentQuery:
    """Bind the caller's current ACL to one source, not a client-selected identity."""

    def __init__(self, catalog, search, blob, models, can_read, *, reranker=None):
        if models.config.dimensions != search.config.dimensions:
            raise ValueError("query model and Search index dimensions differ")
        self.catalog, self.search, self.blob, self.models = catalog, search, blob, models
        self.can_read = can_read
        self.reranker = reranker

    def _snapshot(self):
        manifest = self.catalog.active_manifest()
        if manifest is not None:
            source, version, ids = manifest
            if version == self.search.config.embedding_version and self.can_read(source) is True:
                return Scope(source.tenant_id, (source,)), ids
        return Scope(self.catalog.tenant_id, ()), frozenset()

    def _scope(self):
        return self._snapshot()[0]

    def query(self, question):
        fields = (getattr(self.catalog, "tenant_id", None), getattr(self.catalog, "source_id", None))
        binding = digest("operator-query", *(v if isinstance(v, str) else "" for v in fields))
        with operation("query", version=binding) as run:
            result = self._query(question)
            if result.abstained:
                run.finish_as("abstain")
            return result

    def _query(self, question):
        def embed_query(query):
            with operation("embed"):
                return self.models.embed([query])[0]
        with operation("retrieve"):
            ranked = self.search.retrieve(question, authorize=self._scope, embed_query=embed_query)
        scope, ids = self._snapshot()
        eligible = [chunk for chunk in ranked.evidence if chunk.key in ids and scope.permits(chunk)]
        if not eligible:
            return Answer()
        if self.reranker is not None:
            with operation("rerank"):
                ordered = self.reranker.rank(question, eligible, self._scope)
            scope, ids = self._snapshot()
            eligible = [item.chunk for item in ordered
                        if item.chunk.key in ids and scope.permits(item.chunk)]
        with operation("generate") as stage:
            result = answer(question, eligible, authorize=self._scope, choose_quotes=self.models.choose_quotes)
            if result.abstained:
                stage.finish_as("abstain")
        if result.abstained:
            return result
        scope, ids = self._snapshot()
        current = {chunk.key for chunk in eligible if chunk.key in ids and scope.permits(chunk)}
        if not all(claim.evidence_id in current for claim in result.claims):
            return Answer()
        return result

    def resolve(self, evidence_id):
        def metadata(key):
            scope, ids = self._snapshot()
            if key not in ids:
                return None
            return self.search.find_evidence(key, scope=scope)

        def read(citation):
            target = self.catalog.lookup_preview(citation)
            if target is None:
                return None
            return DocumentPreview(citation, self.blob.read(target))

        with operation("preview") as stage:
            result = preview(evidence_id, authorize=self._scope, find_metadata=metadata, read_preview=read)
            if result is None:
                stage.finish_as("denied")
            return result
