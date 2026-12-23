"""Build the synthetic smoke fixture; the default CLI stays offline."""

import argparse
import json
import math
from dataclasses import replace

from .query.answering import answer, preview
from .extractors.chunking import PdfBlock, pdf_chunks
from .contracts import Modality, SourceState, SourceVersion
from .publication import publish
from .query.rerank import RerankConfig, rerank
from .query.retrieval import Scope, hybrid_retrieve

QUESTION = "What is the BM25 score for document D?"


class DemoIndex:
    def __init__(self):
        self.rows = {}

    def present_ids(self, source_key, version):
        return {
            key for key, row in self.rows.items()
            if row.chunk.citation.source.key == source_key and row.embedding_version == version
        }

    def upsert(self, rows):
        self.rows.update((row.chunk.key, row) for row in rows)
        return {row.chunk.key: True for row in rows}


class DemoPublication:
    active = None

    def activate(self, source, expected_revision, expected_ids, embedding_version):
        if self.active is not expected_revision or not expected_ids:
            return False
        self.active = replace(source, state=SourceState.ACTIVE)
        return True


class DemoSession:
    """An immutable synthetic corpus for the local development entry points."""

    def __init__(self, *, models=None):
        self._models = models
        source = SourceVersion("demo", "synthetic-pdf", "v1", "public-fixture", Modality.PDF)
        extract = [
            PdfBlock(62, "Other evidence", "Document C | 0.81", "Document | Score"),
            PdfBlock(63, "BM25 scores", "Document D | 1.29", "Document | Score"),
        ]
        chunks = tuple(pdf_chunks(source, extract, limit=200, extractor_version="fixture",
                                  chunker_version="v1"))
        index, publication = DemoIndex(), DemoPublication()
        dimensions = models.config.dimensions if models is not None else 2
        version = models.config.embedding_deployment if models is not None else "synthetic-v1"
        embed = models.embed if models is not None else lambda texts: [(0.1, 0.2) for _ in texts]
        publish(
            source, chunks, dimensions=dimensions, embedding_version=version, batch_size=2,
            embed=embed, index=index, publication=publication, expected_revision=None,
        )
        self._active = publication.active
        self._chunks = {key: row.chunk for key, row in index.rows.items()}
        self._selected = tuple(self._chunks.values())
        self._rows = tuple(index.rows.values())

    def _scope(self):
        return Scope("demo", (self._active,))

    def _dense(self, question):
        if self._models is None:
            return tuple(reversed(self._selected))
        vector, = self._models.embed([question])
        magnitude = math.hypot(*vector)

        def score(row):
            row_magnitude = math.hypot(*row.embedding)
            if magnitude == 0 or row_magnitude == 0:
                return 0.0
            return sum((a / magnitude) * (b / row_magnitude)
                       for a, b in zip(vector, row.embedding))

        return tuple(row.chunk for row in sorted(self._rows, key=lambda row: (-score(row), row.chunk.key)))

    def query(self, question):
        # Keyword ordering and reranker scores are fixtures, not Azure Search.
        ranked = hybrid_retrieve(
            question, authorize=self._scope, bm25=lambda *args: self._selected,
            dense=lambda query, *_: self._dense(query),
        )
        ordered = rerank(
            question, ranked.evidence, config=RerankConfig("synthetic-v1"), authorize=self._scope,
            score_pairs=lambda pairs, **settings: [
                1.0 if "Document D | 1.29" in text else 0.0 for _, text in pairs
            ],
            report=lambda stage, outcome: None,
        )

        def quotes(*, system_rule, question, evidence):
            if question != QUESTION:
                return []
            return [
                {"evidence_id": item["evidence_id"], "quote": "Document D | 1.29"}
                for item in evidence if "Document D | 1.29" in item["untrusted_text"]
            ][:1]

        return answer(question, (item.chunk for item in ordered), authorize=self._scope,
                      choose_quotes=self._models.choose_quotes if self._models is not None else quotes)

    def resolve(self, evidence_id, *, revoked=False):
        return preview(
            evidence_id, authorize=(lambda: Scope("demo", ())) if revoked else self._scope,
            find_metadata=self._chunks.get,
            read_preview=lambda locator: {"source": locator.source.source_id, "page": locator.page},
        )


def run(question=QUESTION, revoke_preview=False):
    session = DemoSession()
    result = session.query(question)
    if result.abstained:
        return {"mode": "synthetic", "status": "insufficient_evidence"}
    hit = result.claims[0]
    target = session.resolve(hit.evidence_id, revoked=revoke_preview)
    return {"mode": "synthetic", "status": "answered", "quote": hit.quote,
            "preview_status": "ok" if target is not None else "denied",
            "page": target["page"] if target is not None else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", default=QUESTION)
    parser.add_argument("--revoke-preview", action="store_true")
    opts = parser.parse_args()
    print(json.dumps(run(opts.question, opts.revoke_preview), indent=2))


if __name__ == "__main__":
    main()
