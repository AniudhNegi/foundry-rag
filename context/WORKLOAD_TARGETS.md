# Workload and release targets (T02)

## Development fixture baseline (not a capacity guarantee)

The local benchmark has seven Blob inputs and 29 labeled questions. The workbook has 133 pages (dataset guide) and 1,995,720 bytes. The largest Blob input is the video at 17,197,490 bytes and 922.21 seconds; the WAV is 10.06 seconds. Aggregate Blob input is 19,539,879 bytes. The two-revision Git fixture is 1,000 bytes on disk as a compressed bundle (not checkout size or a repository limit).

UK South is the region of the existing development Foundry project, not a confirmed list of allowed regions. Staging and production capacity and regions are not assumed from development.

## Targets by environment

Pending means no approved value is recorded. Owner roles below are proposed decision owners, not assigned people. Record the confirmed owner and approved value before provisioning or treating a value as a release gate. Establish representative quality and load baselines before setting staging or production thresholds.

| Target | Units and scope | Proposed owner | Development | Staging | Production |
|---|---|---|---|---|---|
| Maximum input size | MiB per file | Platform | Pending | Pending | Pending |
| Maximum PDF length | pages per file | Ingestion | Pending | Pending | Pending |
| Maximum audio and video length | minutes per file, separately | Ingestion | Pending | Pending | Pending |
| Maximum repository size | MiB per checked-out revision; files per revision | GitHub sync | Pending | Pending | Pending |
| Ingest rate | files/day by modality; GiB/day; peak jobs/min | Platform | Pending | Pending | Pending |
| Query concurrency | concurrent requests; peak requests/s | API | Pending | Pending | Pending |
| Allowed regions | Azure region list; allowed cross-region processing | Project owner | Pending | Pending | Pending |
| Retention | days by originals, derivatives, evaluations and logs | Project owner | Pending | Pending | Pending |
| Budget | currency and amount/month; alert threshold as % | Project owner | Pending | Pending | Pending |
| Freshness | p95 minutes from upload or push to searchable | Ingestion / GitHub sync | Pending | Pending | Pending |
| Availability | % per month for authenticated query API | Platform | Pending | Pending | Pending |
| Query latency | p95 seconds end-to-end at agreed load | API | Pending | Pending | Pending |
| Recovery time (RTO) | minutes to restore query and ingestion separately | Platform | Pending | Pending | Pending |
| Data loss (RPO) | minutes of source/job state loss permitted | Platform | Pending | Pending | Pending |
| Retrieval quality by modality | Recall@K, MRR and nDCG; scores 0–1; K in chunks | RAG evaluation | Pending | Pending | Pending |
| Answer and citation quality by modality | % correct, grounded and accurately cited; abstention % | RAG evaluation | Pending | Pending | Pending |

## Existing security gate

Zero unauthorized evidence may enter model context in any environment. This is a release gate from the system plan, not a measured result. T03 defines source entitlements, roles, preview checks and revocation. T38 and T42 validate quality and operating targets against representative tests.
