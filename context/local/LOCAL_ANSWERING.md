# T21 offline citation and answer guardrails

Evidence is structured untrusted text with an opaque ID. The local answering adapter selects short verbatim quotes; extra action fields, unknown IDs and quotes absent from cited evidence cause abstention. No tools are exposed by the adapter interface. Recheck access before returning an answer and before serving any citation preview. The preview reader receives the server-owned citation rather than a client path or URL.

The synthetic page-63 test returns 1.29, verifies the preview locator, and rejects a restricted citation, fabricated quote and a tool-style output. A revoked preview never reads evidence bytes. Literal validation does not establish full semantic correctness or immunity to prompt injection; the live adapter, workbook benchmark, model evaluations, and authenticated preview HTTP endpoint remain pending.

The protected answer API returns each checked quote with its source version,
physical locator and relative citation URL. These fields come from the
retrieved record, not from the answer model. The current publication manifest
is checked again before releasing claims. Citation opens still reauthorize
and read the version-pinned preview. The answer path remains extractive:
free-form generated explanations and the authentic Azure workbook run are
not signed off by these tests.
