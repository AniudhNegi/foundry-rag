# Source, citation, chunk and job contracts (T07)

PDF pages and text or Git lines are one-based, line ends inclusive. Repository citations pin a full commit and relative path. Image rectangles are normalized to original image dimensions. Media intervals are half-open in milliseconds. No unsupported locator type is silently accepted.

The source key binds tenant, source ID and version. Access policy is mandatory and resolved server-side; presence does not grant access. Chunk identity binds citation, ordinal, text hash, extractor and chunker versions. An embedding deployment can change without changing the chunk ID; embedding model/index version still belongs in storage configuration. Job identity binds source and pipeline version, independent of the state or attempt, making replay address the same job. Job storage and checkpoint writes are not implemented here.

A source starts staged. Publish only after verifying all required index writes and atomically switching the authoritative active source version; verify the current job target before switching. The staged record carries the intended policy but is not queryable. Revoked versions never reactivate; publish a replacement version only under current access policy. Deleted state is terminal. Enforce revocation and deletion at query and preview before reconciling index or artifact cleanup.

These are local contracts, not an implemented API authorization boundary or Azure data plane.
