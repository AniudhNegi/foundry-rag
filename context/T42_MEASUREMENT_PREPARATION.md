# T42 measurement preparation (offline only)

T42 depends on the accepted T38 targets and T40 proof. This work prepares
numeric receipt processing without moving T41's live gate or authorizing new
Azure resources. No load has been applied to Azure. No target is newly approved.

`PYTHONPATH=src python scripts/t42_measure.py input.json output.json` reads numeric
observations outside the repository and writes a new private result. It does
not query Azure, generate fake trace IDs, authorize spend, or mark staging done.

Input contract: `environment` (`local` or `staging`), exact 40-character `commit`,
run ID, `start_ms` and `end_ms` (UTC epoch milliseconds), approved `concurrency`
(1–8), and these lists:

- `queries`: distinct real trace IDs, request start/end timestamps, outcome
  (`ok`, `expected_denial`, `error`, `timeout`). Report successful p95 and
  separately disclose failures. Only successful requests overlapping a measured
  eight-request window count toward the T38 p95 sample; a brief peak does not
  qualify unrelated requests.
- `ingestions`: distinct real trace IDs, immutable version keys, upload/push
  start and Ready/error/timeout end, modality, bytes, actual audio/video duration
  in `media_ms` (null otherwise), and operator-reviewed normal-size classification.
- `queue_snapshots`: strictly ordered `at_ms`, `depth`, `oldest_ms`, `dead_letters`.
  Backlog drain is the observed interval from a positive sample to an empty one;
  a remaining backlog or missing samples is not a successful recovery.
- `cost`: read-only Cost Management posted project `posted_paise`, conservative
  `unsettled_reserve_paise` and `tax_reserve_paise`, `currency` INR and `settled`
  boolean. The historical default is 500000 paise; an exact combined-run
  approval fingerprint can select 700000, or 750000 for the current
  `c41f...` five-input profile only (`release_profile` at record root must
  be `five-modalities-video-parked`). Unsettled 750000 receipts preserve at
  least 150000 paise prior reserve and 50000 paise tax reserve. This is an
  observation, not a billing control or spend approval; the independent
  launch gate still accounts for the full run allowance.

Before a real T42 run: review the exact file sizes, durations and ingestion burst
because T02 leaves those limits pending; use the already approved T38 staging
sample targets (300 at eight concurrent requests, 30 normal-sized ingestions).
Only run inside an explicitly approved time/cost-bounded private environment
with independent cleanup already armed. Collect actual browser/API and worker
traces and Cost Management readbacks. The receipt processor validates structure,
not authenticity. Keep the original user corpus and all raw receipts out of Git.
Record observed errors, workload coverage, unsettled usage, and all unmet targets
before promotion. T41 acceptance and T42 staging load remain open.
