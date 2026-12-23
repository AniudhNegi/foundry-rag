# T11 telemetry, offline portion

Maintain W3C traceparent through trusted broker metadata; create a child span when a worker receives a message. Never copy arbitrary baggage or caller metadata. Span records allowlist trace IDs, stage, opaque source-version key, attempt, duration and outcome. Do not pass content, signed URLs, exception text or credentials to log formatters. Instrument real entry points and configure exporters when transport and ingestion are wired.

The guarded module defines private workspace-backed Application Insights. Azure Monitor alert delivery, Private Link, exporter identity, retention inputs and all live telemetry checks are unverified. No Azure budget, billing or cost-alert configuration is included. This task implements and tests the local convention using a serialized message on an in-process queue, not Service Bus or Azure Monitor.
