"""Synthetic telemetry smoke: no Azure endpoints, tenant data, or network calls."""

import json
from types import SimpleNamespace

from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion
from foundry_rag.document_flow import DocumentQuery
from foundry_rag.recovery.failure_worker import traced_attempt
from foundry_rag.operations import TokenRates, metric, observe_with, operation, usage
from foundry_rag.observability.ops_dashboard import AlertGate, AlertPolicy, dashboard, health_snapshot
from foundry_rag.pdf_ingestion import extract_pdf


def probe():
    ticks = 0
    events = []
    deliveries = []
    legacy = []
    staged = SourceVersion("synthetic", "sample", "v1", "test-policy", Modality.PDF)
    active = SourceVersion("synthetic", "sample", "v1", "test-policy", Modality.PDF, SourceState.ACTIVE)
    snippet = Chunk(Citation(active, page=2), 0, "Sample safe evidence.", "test", "test")
    config = SimpleNamespace(dimensions=1, embedding_version="test")
    ref = SimpleNamespace(source_key="a" * 64, job_id="b" * 64)
    catalog = SimpleNamespace(tenant_id="synthetic", source_id="sample",
                              active_manifest=lambda: (active, "test", frozenset({snippet.key})))
    approvals = []
    journal = SimpleNamespace(read=lambda _: None, store=SimpleNamespace(
        lookup_job=lambda *_: {"tenant": "synthetic", "source": "sample", "version": "v1"}))

    def advance(ms):
        nonlocal ticks
        ticks += ms * 1_000_000

    def retrieve(question, *, authorize, embed_query):
        assert authorize().permits(snippet)
        embed_query(question)
        advance(2300)
        return SimpleNamespace(evidence=(snippet,))

    def embed(_):
        advance(100)
        return [[0.5]]

    def generate(**kwargs):
        assert kwargs["evidence"][0]["evidence_id"] == snippet.key
        advance(200)
        usage({"usage": {"prompt_tokens": 100, "completion_tokens": 20}},
              TokenRates(2000000, 3000000))
        return [{"evidence_id": snippet.key, "quote": "Sample safe evidence."}]

    def invalid_pdf():
        try:
            extract_pdf(b"synthetic invalid pdf", staged)
        except ValueError:
            return {"state": "failed", "reason": "invalid_document"}
        raise AssertionError("invalid source was accepted")

    with observe_with(events.append, monotonic=lambda: ticks):
        traced_attempt(ref, 0, 0, journal, lambda: {"state": "transient", "retry_after": 1}, legacy.append)
        failed = traced_attempt(ref, 0, 1, journal, invalid_pdf, legacy.append)
        query = DocumentQuery(catalog, SimpleNamespace(config=config, retrieve=retrieve), None,
                              SimpleNamespace(config=config, embed=embed, choose_quotes=generate),
                              lambda _: True)
        answer = query.query("Unlogged synthetic question?")
        assert not answer.abstained and failed["reason"] == "invalid_document"
        health_snapshot(oldest_enqueued_epoch_ms=1000, now_epoch_ms=91000, queue_depth=3, dead_letters=1)
        with operation("publish"):
            metric("freshness", freshness_ms=140000)
        with operation("evaluate"):
            metric("quality", cases=29, citation_passes=17, access_failures=0)
    result = dashboard(events)
    gate = AlertGate(AlertPolicy())
    def deliver(code):
        deliveries.append(code)
        return True
    approvals.extend(gate.check(result, deliver))
    gate.check(result, deliver)
    assert approvals == deliveries
    return {"snapshot": result, "delivered": deliveries, "events": events, "legacy": legacy}


if __name__ == "__main__":
    outcome = probe()
    snapshot = outcome["snapshot"]
    print(json.dumps({"alerts_delivered_to_local_receiver": outcome["delivered"],
                      "traces": len(snapshot["traces"]), "retries": snapshot["retries"],
                      "retrieve_ms": snapshot["p95_ms_by_stage"]["retrieve"],
                      "query_ms": snapshot["p95_ms_by_stage"]["query"],
                      "tokens": snapshot["tokens"], "no_hosted_services": True}))
