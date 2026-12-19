# T39 Azure Relay synthetic proof

The reviewed scope is a two-hour, ₹100 synthetic test in UK South. The
provider can be registered without starting that window. The probe sends a
fixed dummy message and returns a SHA-256 acknowledgment. It cannot send
archives or invoke a registry. The receiver uses its dedicated managed
identity and the protected runner uses a separate sender identity. Relay
still supports SAS; this proof does not read, issue, or export SAS keys.
Test rejection of a no-credential request before running the sender.

The default-off draft creates one authenticated Relay connection, one
internal Consumption Apps environment and one manual 10-minute job without
ingress, a delegated subnet, and strictly scoped Sender and Listener roles.
The job fetches only three public source files from a pinned commit and
verifies the expected hashes before building with locked dependencies.
Use a digest-pinned SDK image. No live authentication has been verified.

Before provisioning, verify project spend and exact reviewed resource IDs.
Use only the isolated resource group named for this run, with the
fdrt39r-<run>-proof form, never the existing Foundry group. Add the isolated
group and its exact Container Apps managed-infrastructure group to the
cumulative Foundry cost query without changing any billing setting.
The cleanup identity holds deletion rights only inside the isolated group.
Verify a separate read-only check of the generated infrastructure group
can run independently before provisioning. If its scope is not verifiable,
leave the workload off.
Arm an independent protected GitHub cleanup run first and verify its scope,
permissions, digest and deadline. The watcher refuses unreviewed resources
and only verifies success when both the reviewed stack and the generated
infrastructure group are absent. Teardown starts no later than +75 min and
must finish by +120 min. Delete only the pinned temporary resources; no
broad resource-group deletion, no Azure plan or billing changes, no ACR or
real image upload. Clean up temporary GitHub configuration and federation
separately after verifying the cloud inventory.
