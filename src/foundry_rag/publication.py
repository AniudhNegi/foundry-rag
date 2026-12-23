"""Publish a complete version through injected, independently authorized ports."""

from dataclasses import dataclass
from math import isfinite
from time import sleep

from .contracts import Chunk, SourceState, SourceVersion


class PublicationError(RuntimeError):
    """The staged version was not published."""


class PublicationNotVisible(PublicationError):
    """An acknowledged write has not reached the verified Search view yet."""


@dataclass(frozen=True)
class IndexedChunk:
    chunk: Chunk
    embedding: tuple
    embedding_version: str


def publish(source, chunks, *, dimensions, embedding_version, batch_size, embed, index,
            publication, expected_revision, visibility_delays=(), visibility_wait=sleep):
    """Stage verified chunks then atomically activate using a publication CAS.

    Index methods: present_ids(key, embedding_version), upsert(records) returning
    an explicit Boolean per ID. present_ids must verify the expected metadata
    and embedding version, not just bare document IDs. Readers must enforce the
    publication pointer, not Search visibility. The publication adapter must
    atomically compare expected_revision and current authorization before changing
    the active pointer; both replay and concurrent newer publications are safe
    only if that adapter honors this contract.
    """
    if not isinstance(source, SourceVersion) or source.state is not SourceState.STAGED:
        raise PublicationError("only staged source versions can be published")
    if any(type(v) is not int or v < 1 for v in (dimensions, batch_size)):
        raise ValueError("batch size and embedding dimension must be positive integers")
    if not isinstance(embedding_version, str) or not embedding_version.strip():
        raise ValueError("embedding version required")
    # Default is one immediate post-write observation. A reviewed caller may
    # request at most five additional read-only observations / 30s total wait.
    # Provider request timeouts remain separately bounded by the index adapter.
    if (not isinstance(visibility_delays, tuple) or len(visibility_delays) > 5
            or any(type(delay) is not int or delay < 1 for delay in visibility_delays)
            or sum(visibility_delays) > 30 or not callable(visibility_wait)):
        raise ValueError("visibility polling is outside the bounded policy")

    manifest = {}
    for chunk in chunks:
        if not isinstance(chunk, Chunk) or chunk.citation.source != source:
            raise PublicationError("chunk source or policy differs from the staged version")
        if chunk.key in manifest:
            raise PublicationError("duplicate chunk in manifest")
        manifest[chunk.key] = chunk
    if not manifest:
        raise PublicationError("empty manifest cannot become active")

    expected = set(manifest)
    present = set(index.present_ids(source.key, embedding_version))
    if not present <= expected:
        raise PublicationError("index contains unexpected IDs for this staged version")
    missing = [key for key in manifest if key not in present]
    for offset in range(0, len(missing), batch_size):
        ids = missing[offset:offset + batch_size]
        vectors = list(embed([manifest[key].text for key in ids]))
        if len(vectors) != len(ids):
            raise PublicationError("embedding batch count differs from input")
        rows = []
        for key, vector in zip(ids, vectors):
            vector = tuple(vector)
            if len(vector) != dimensions or not all(
                type(value) in (int, float) and isfinite(value) for value in vector
            ):
                raise PublicationError("invalid embedding dimension or numeric value")
            rows.append(IndexedChunk(manifest[key], vector, embedding_version))
        statuses = index.upsert(rows)
        if set(statuses) != set(ids) or any(statuses[key] is not True for key in ids):
            raise PublicationError("one or more index writes failed; previous version remains active")

    # Accepted writes may not be immediately searchable. Only repeat exact
    # verified reads, never re-enter embedding, upsert or preview publication.
    # Adapter read tokens retain their authorization/cutoff checks; pointer CAS
    # below still checks the current fence. Any unexpected row is terminal.
    for delay in (0, *visibility_delays):
        if delay:
            visibility_wait(delay)
        observed = set(index.present_ids(source.key, embedding_version))
        if not observed <= expected:
            raise PublicationError("indexed IDs do not match staged manifest")
        if observed == expected:
            break
    else:
        raise PublicationNotVisible("indexed IDs do not match staged manifest yet")
    if not publication.activate(source, expected_revision, frozenset(expected), embedding_version):
        raise PublicationError("source was revoked or publication revision changed")
    return frozenset(expected)
