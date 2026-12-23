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

Live integration still needs a trusted handoff for the scan and ZIP receipts,
authenticated protected approval and teardown evidence, and a reviewed mapping
from these pins into the existing T39/T40 private publisher. The current public
runner freezes receipts locally. This command does not change that route.
