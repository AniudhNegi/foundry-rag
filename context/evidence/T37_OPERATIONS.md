# T37: Operational traces, workbook and alert test

The `foundry.ops.v1` schema sends only stage names, numeric observations,
bounded outcome codes and opaque W3C IDs. No prompt, content, token, Blob URL,
raw user identity, or exception message is emitted. A sink failure must not
change an application result. Query spans correlate retrieval, embedding,
reranking and generation (with citation preview separately instrumented).
PDF worker attempts keep the trusted T24 trace ID across retries and time
extraction, chunking, publication, indexing and embedding. Media extraction
has an explicit span. Successful Blob publication can report the difference
between source modification and activation. Reported model-consumption
counts come from the provider usage object, not guessed token counts.
Cost is an optional estimate using explicitly supplied rates in a single
operator-selected currency; no rate means unavailable, not zero. It does
not modify or read the billing configuration.

`infra/telemetry/t37-panels.json` contains the seven workbook views and three
candidate alert query definitions. `scripts/t37_render_workbook.py` renders the
serialized workbook locally using the Azure Monitor
[workbook format](https://learn.microsoft.com/azure/azure-monitor/visualize/workbooks-automate)
and the workspace
[AppTraces schema](https://learn.microsoft.com/azure/azure-monitor/reference/tables/apptraces).
Queue age and dead letters require a trusted complete queue snapshot. A missing
snapshot is not a zero backlog. The p95 and backlog cutoffs in this fixture
are test values, not production SLOs. No Azure alerts, workbooks, exporters,
queue collectors, Action Groups or subscription/billing changes were made.
Before deployment, wire the trusted health sampler to complete queue inventory,
route the structured INFO sink into workspace AppTraces, validate the KQL against
the actual ingestion mapping, and approve the thresholds and recipients.

## Offline acceptance

`PYTHONPATH=src python scripts/t37_local_probe.py` runs a failed PDF job and a
slow query through the instrumented paths. The traces show a throttled retry
followed by invalid extraction, and a 2.6-second synthetic query with 2.4
seconds attributed to retrieval (including its embedding substage).
The local alert receiver accepted backlog and latency notifications once per
active condition and was quiet on a repeated sample. No live outage or Azure
notification was involved.
