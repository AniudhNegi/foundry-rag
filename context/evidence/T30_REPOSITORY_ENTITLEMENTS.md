# T30 repository entitlements

Local engineering acceptance using generated records and mocked providers. No
live Azure, GitHub App permissions, subscriptions, or billing settings were
changed for this task.

A GitHub source must have an exact current enrollment plus both a collection
reader policy and a server-owned repository reader grant. The grant scopes
the Entra subject to the tenant, collection, policy, installation, repository,
branch, and enrollment epoch. Missing, disabled, mismatched, or unreadable
records fail closed. Do not infer a repository grant from repo visibility or
an Entra token claim supplied by a client. Selection additionally requires the
upload policy and rechecks the repository grant before queuing.

Answers, the hybrid prefilter, reranker/evidence checks and the citation
preview use the same strong access path. The document API rechecks entitlement
before releasing text; a grant revoked during byte retrieval suppresses the
response. An authorized citation continues to show its indexed commit and
physical line range.

An operator with a write token can disconnect the selected repository in
Sources. The create-only repository tombstone takes effect before retiring
its publication pointer and prevents a stale in-flight worker from reusing
the disconnected scope. Retrying the same disconnect is safe. Signed T26
installation removal, suspension, removed repository access and permission
change events become durable block records for the authenticated installation
epoch. Because the T26 durable event intentionally drops removal lists, a
removal conservatively blocks that installation's enrolled scope until an
authorized control-plane process reconciles it. Re-add, create, and unsuspend
events never restore access automatically.

Local tests use two callers with the same coarse collection policy but
different repository grants. They verify no search or Blob read for the
unauthorized caller, exact code citations for the authorized one, access
revocation during preview, operator-only disconnect, and fail-closed
installation lifecycle handling. Hosted rollout must provision the verified
server-owned grants, recheck private runtime latency and lifecycle delivery,
and explicitly authorize any persistence cleanup or reenrollment. A block
stops query access immediately when observed; it does not physically delete
retained Search rows or Blob objects.
