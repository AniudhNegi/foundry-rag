# T27 GitHub snapshot candidates

Engineering scope: local with generated data. Nothing in this task has been deployed.
GitHub App authentication remains read-only and narrowed to one authorized repository.
The desktop Sources view and snapshot Functions worker are both disabled unless
`FOUNDRY_T27_SNAPSHOTS=1` is explicitly configured in their authorized hosts.

## Contract

- The protected Sources connect route requires `Sources.Write`, an upload grant for
  the collection and policy, and the selected GitHub installation/repository/branch.
  It resolves an exact commit and reserves a durable create-only Cosmos record; the
  durable key includes the installation, repository, policy, branch, enrollment epoch
  and SHA. Neither a later push nor a worker retry can repoint this record.
- A separate default-off timer takes bounded initial jobs. The Service Bus consumer
  converts the T26 opaque job reference into a snapshot pin using the authoritative
  push record, not a SHA from the message and not a new head lookup. Superseded or
  revoked enrollment cannot queue or stage a snapshot. Blob writes are create-only,
  with a checksum and exact version/ETag acknowledgment. The archive is bounded,
  stored as opaque gzip bytes on private Blob, and is not extracted or run here.
- Sources status authenticates a reader and rechecks its policy. It returns the
  pinned SHA, current authorized branch head SHA, and separately the active indexed
  code source version, or null if not indexed. Snapshot staging never sets the
  searchable SHA. Later parsing/indexing/reconciliation tasks own publication.
- GitHub archive downloads follow only one expected HTTPS codeload redirect for the
  same verified repo and pinned commit. The installation Authorization header is
  not forwarded across the origin boundary.

## Local acceptance and deployment gates

Local HTTP acceptance uses synthetic tokens and an enrolled fixture. It verifies
baseline pinning, refusal of an unselected repository, branch movement without
changing the fetch pin, and Sources display of separate head/pin/searchable
states. Tests also check duplicate queue recovery, ETag fencing, output bounds
and actual default-off Functions binding metadata.

Hosted activation is separate: it requires restricted Entra and Blob/Cosmos
identities, a version-pinned Key Vault App PEM reference, private network access,
a queue-scoped receive grant, approved artifact size/runtime profile, and live
worker and multi-host recovery validation. Do not turn on the worker or provision
anything from local test evidence alone.
