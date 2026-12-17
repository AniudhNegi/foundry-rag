# One-off private T12 verification

This gated UK South template is separate from the full development deployment.
It creates one private, disposable test environment for a fixed synthetic
document: one Basic Search unit, versioned LRS blobs, one 400 RU/s Cosmos
publication container, and a single manually triggered Consumption job.
Search, Blob and Cosmos use private endpoints, private DNS, and Entra data-plane
roles; the job has no public ingress. It reuses the specified existing worker
identity, Foundry model deployments and Application Insights component. The
query identity receives only data-read roles. No real source files are packaged.
No Event Grid, Service Bus, Durable Functions, or always-on application is
created by this template.

Review the cost and approved runtime before enabling `deployApproved`.
Build locally and submit Azure deployment validation before provisioning.
Package the reviewed Python sources with `PYTHONPATH=src python3
scripts/t12_job_entry.py --package`, and provide the result as the secure
`runner` parameter. Keep actual Azure configuration in a temporary parameter
file outside the repository. Treat `expiresUtc` as a verification deadline,
not as an automatic Azure TTL.

Use a resource-group deployment stack with `deleteResources` and no deny
settings, in the existing project budget scope. Before creation, verify that
the run prefix and the three exact private DNS zones do not already exist
in the group. Log the stack name, run tag and deadline, supervise cleanup
on success or failure, and verify the temporary resources are gone by tag
and exact name. Never delete the project resource group or existing services.
Verify the run ID in the Application Insights trace before marking T12
live validation complete.
