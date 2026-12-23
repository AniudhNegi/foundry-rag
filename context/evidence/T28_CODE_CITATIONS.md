# T28 code citation extraction

Local generated-fixture acceptance only. No live Azure deployment.

The parser consumes the immutable private Blob snapshot from T27. The loader
matches the pinned version, ETag, length, and SHA-256 and rechecks installation
enrollment before returning results. It never writes repository files to disk
or executes them. The archive has compressed, expanded, per-file, member, and
evidence limits. Unsafe paths, duplicate names, and corrupt archives fail the
whole parse; links, unsupported formats and binaries do not enter evidence.

Python definitions and classes get AST labels; JavaScript/TypeScript declaration
labels are best effort. Syntax failures and other supported languages fall back
to physical lines. Each evidence item has a language, optional symbol,
repository-relative path, complete commit and inclusive one-based line range.
The browser formats those coordinates without treating them as markup.

Trusted configured exclusions, conservative secret-path rules, and known
credential signatures/assignments are applied before chunking or model calls.
A file with detected secret content is excluded entirely. This is a defense
layer, not proof that a repository contains no secrets. Follow-on activation
must retain authorization, revocation and source-version checks.

The synthetic fixture retrieves and previews `retrieval.py` at the pinned commit,
lines 3–4. It excludes the binary, symlink, configured generated file and
synthetic secrets; collects usable lines from a deliberately broken Python
file; and rejects a mismatched Blob digest or truncated archive. T29 owns
incremental synchronization, reconciliation and publication; T28 does not
make code searchable by itself.
