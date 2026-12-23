# Local CD promotion dry run

Run the validator with six separate receipt files. The command has no
deployment side effects and returns a digest for review.

```sh
PYTHONPATH=src python -m foundry_rag.cd_dry_run \
  --request request.json --scan candidate-scan.json --package candidate-zip.json \
  --rollback-scan prior-scan.json --rollback-package prior-zip.json \
  --authority protected-authority.json
```

The caller supplies the candidate and known-good scan receipts from the
existing OCI freeze verifier. Supply matching Functions ZIP receipts normalized
to `source_commit`, `sha256` and `size` after checking the actual packages.
The request declares the action, environment, both release locks and cleanup
digest. The independent protected authority record supplies
`protected_environment`, `approval` and `armed_cleanup_digest`.

The protected operator must verify the authority and artifact receipts before
passing them in. Distinct files alone establish no provenance. Use the
protected environment's independently recorded approval digest, bound to the
canonical request. A successful dry run leaves deployment authorization false.

## Protected publisher

The owner starts the existing T40 publisher with `mode=cd-dispatch` and the
reviewed promotion request in `cd_request`. Set `cd_authority_sha` to the
SHA-256 of the exact UTF-8 bytes of the protected authority value. The bot sender still needs the
existing main SHA gate, the owner review on `t40-private-publish` and the
five-modality Relay address. Normal staging continues to use its existing mode.

For CD, the protected environment's operator supplies
`FOUNDRY_CD_PROTECTED_AUTHORITY`, `FOUNDRY_CD_ROLLBACK_SCAN` and
`FOUNDRY_CD_ROLLBACK_PACKAGE` as protected environment variables. The authority
extends the local receipt with `source_commit`, `relay_address`,
`dual_manifest_sha256` and `wire_sha256` from independently reviewed evidence.
The cleanup digest must come from the independently armed teardown for that
same run. The owner must verify the environment configuration and the source
of those receipts before approving the sender. The gate checks the values and
pins supplied through this workflow. It does not query teardown state.

The sender uses its own scan output and verified ZIP for the candidate,
matches the approved rollback ZIP against the packaged baseline, validates
the request, and checks the wire digest again at the point of send. A rebuilt
artifact that differs from its reviewed digest blocks publishing. The existing
private Relay and receiver perform the publish. The CD sender accepts promotion
only. Rollback validation is available offline and does not publish or change
traffic. The protected receipt provisioning and live rehearsal remain pending.
