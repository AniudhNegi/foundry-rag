# T29 incremental Git reconciliation

Engineering acceptance uses a generated local checkout and disposable local
bare Git remote. There is no hosted GitHub registration, upload or Azure
deployment for this task. The service candidate remains default-off.

- Signed T26 pushes wake reconciliation rather than asserting that a commit is
  current. A bounded periodic inventory of explicitly configured and still
  authorized repositories uses the same exact ref lookup, covering missed
  deliveries and non-descendant force-pushes.
- The worker captures a Cosmos publication ETag before rereading branch truth,
  records the desired SHA and epoch conditionally, and rechecks the same Git
  head, authorization, and epoch around staging and activation. A race against
  a newer observation leaves the previous complete manifest readable. GitHub
  and Cosmos cannot be transacted together; inventory converges on a new ref.
- Reconciliation generates a path comparison for additions, changes, deleted
  files, and only unambiguous identical-content renames. A trusted prior-active
  vector reader, when supplied, can reuse matching content under the same
  embedding model. The default hosted candidate conservatively embeds the new
  manifest; previous-version documents are not query-visible once replaced.
- An authorized empty manifest clears old searchable evidence with the same
  publication fence. Physical old-version cleanup and account/repo permission
  lifecycle are separate; a provider failure is not treated as deletion.

The local test pushes limit 8, then limit 12 with the tie-break file renamed
and the pilot file removed. A late baseline delivery does not reactivate old
evidence. It also tests a non-descendant force-push, a missed webhook,
verified content-vector reuse, an empty snapshot, and a branch change during
indexing. Hosted acceptance with an explicitly authorized disposable GitHub
repo, private runtime, managed identity, and load/recovery validation remains
separate. Do not infer current-plan spending authority from this file.
