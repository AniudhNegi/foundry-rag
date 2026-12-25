"""Exact disposable T41 inventory, expanding but not altering the T40 default."""
from dataclasses import asdict
from datetime import timedelta
import re

from t22_deadline import SUBSCRIPTION, utc
from t22_watchdog import fingerprint
from t40_inventory import inventory as t40_inventory, guid
from t40_teardown import STACKS, StagingRun, reviewed as t40_reviewed
from staging_names import names_for


# GitHub-hosted jobs have a six-hour runtime ceiling. Leave a 15-minute runner
# margin for arming and final verification, even though the owner allowed
# up to eight hours. No change to the T22/T40 or standalone T41 deadlines.
COMBINED_MAX = timedelta(hours=5, minutes=45)
COMBINED_CLEANUP = timedelta(hours=4, minutes=15)


class CombinedStagingRun(StagingRun):
    run_pattern = r"c41(?!f)[a-z0-9]{5,9}"
    @classmethod
    def new(cls, run_id, started, watch_id, watch_at, *,
            cleanup_after=COMBINED_CLEANUP, expire_after=COMBINED_MAX):
        started, watch_at = utc(started), utc(watch_at)
        if (not re.fullmatch(cls.run_pattern, run_id)
                or not isinstance(cleanup_after, timedelta) or not isinstance(expire_after, timedelta)
                or not timedelta(0) < cleanup_after <= COMBINED_CLEANUP
                or not cleanup_after + timedelta(minutes=90) <= expire_after <= COMBINED_MAX
                or not re.fullmatch(r"[a-f0-9]{32}", watch_id)
                or not started < watch_at <= started + cleanup_after):
            raise ValueError("combined staging run exceeds reviewed deadline or scope")
        names = names_for(run_id)
        return cls(run_id, names.prefix, SUBSCRIPTION, names.resource_group, started.isoformat(),
                   (started + cleanup_after).isoformat(), (started + expire_after).isoformat(),
                   watch_id, watch_at.isoformat())


class FiveModalityStagingRun(CombinedStagingRun):
    # A separate run namespace permanently binds this release profile to its
    # exact smaller inventory. Old c41 manifests can still be cleaned up.
    run_pattern = r"c41f[a-z0-9]{4,8}"

    @classmethod
    def new(cls, run_id, started, watch_id, watch_at, *,
            cleanup_after=timedelta(hours=4, minutes=5), expire_after=COMBINED_MAX):
        # The prior real protected teardown took ~88 minutes, plus external
        # credential cleanup. Reserve extra time rather than assuming fewer
        # resources guarantee faster deletion.
        if (not isinstance(cleanup_after, timedelta) or not isinstance(expire_after, timedelta)
                or expire_after - cleanup_after < timedelta(minutes=100)):
            raise ValueError("current five-modality run needs at least 100 minutes for protected teardown")
        return super().new(run_id, started, watch_id, watch_at,
                           cleanup_after=cleanup_after, expire_after=expire_after)


def run_type_for(run_id):
    if isinstance(run_id, str) and run_id.startswith("c41f"):
        return FiveModalityStagingRun
    return CombinedStagingRun if isinstance(run_id, str) and run_id.startswith("c41") else StagingRun


STAGES = {
    "foundation": STACKS["foundation"],
    "function-storage": STACKS["function-storage"],
    "publisher": STACKS["publisher"],
    "providers": {
        "Microsoft.Storage/storageAccounts", "Microsoft.VideoIndexer/accounts",
        "Microsoft.CognitiveServices/accounts", "Microsoft.Authorization/roleDefinitions",
        "Microsoft.Authorization/roleAssignments", "Microsoft.Network/privateEndpoints",
        "Microsoft.Network/privateEndpoints/privateDnsZoneGroups",
        "Microsoft.Network/privateDnsZones", "Microsoft.Network/privateDnsZones/virtualNetworkLinks",
    },
    "github-network": {
        "Microsoft.Network/privateEndpoints", "Microsoft.Network/privateEndpoints/privateDnsZoneGroups",
        "Microsoft.Network/privateDnsZones", "Microsoft.Network/privateDnsZones/virtualNetworkLinks",
    },
    "access": {
        "Microsoft.Storage/storageAccounts/blobServices/containers",
        "Microsoft.Authorization/roleAssignments", "Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments",
        "Microsoft.Network/privateEndpoints", "Microsoft.Network/privateEndpoints/privateDnsZoneGroups",
        "Microsoft.App/jobs",
    },
    "functions": STACKS["functions"],
    "runtime": STACKS["runtime"],
    "events": STACKS["events"],
}


RECOVERY_STAGE_TYPES = {
    "Microsoft.DocumentDB/databaseAccounts/sqlDatabases",
    "Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers",
    "Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments",
    "Microsoft.Storage/storageAccounts/blobServices/containers",
    "Microsoft.Authorization/roleAssignments",
}


def stage_types_for(run):
    if isinstance(run, CombinedStagingRun):
        return {**STAGES, "github-network": STAGES["github-network"] | {
            "Microsoft.KeyVault/vaults", "Microsoft.Authorization/roleAssignments"},
            "recovery-data": RECOVERY_STAGE_TYPES}
    return STAGES


def additions(run):
    names = names_for(run.run_id)
    group = f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}"
    root = group + "/providers/"
    providers, github_network, access = [], [], []
    def add(rows, path, version):
        resource = path if path.startswith(root) else root + path
        rows.append({"id": resource, "apiVersion": version})
        return resource
    def role(rows, parent, *seeds):
        return add(rows, parent + "/providers/Microsoft.Authorization/roleAssignments/" + guid(parent, *seeds),
                   "2022-04-01")
    def endpoint(rows, label):
        ep = add(rows, f"Microsoft.Network/privateEndpoints/{names.private_endpoint(label)}", "2024-05-01")
        add(rows, ep + "/privateDnsZoneGroups/default", "2024-05-01")
    worker = root + f"Microsoft.ManagedIdentity/userAssignedIdentities/{names.identity('worker')}"
    api = root + f"Microsoft.ManagedIdentity/userAssignedIdentities/{names.identity('api')}"
    blob_w = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
    if not isinstance(run, FiveModalityStagingRun):
        vstore = add(providers, "Microsoft.Storage/storageAccounts/" + names.video_storage, "2023-05-01")
        video = add(providers, f"Microsoft.VideoIndexer/accounts/{names.video}", "2025-04-01")
        role(providers, vstore, video, blob_w)
        add(providers, "Microsoft.Authorization/roleDefinitions/" + guid(group, "t41-video-token"), "2022-04-01")
        role(providers, video, worker, "t41-video-token")
    for name, role_id in (("speech", "f2dc8367-1007-4938-bd23-fe263f013447"),
                          ("ocr", "a97b65f3-24c7-4388-baec-2e87135dc908")):
        account = add(providers, f"Microsoft.CognitiveServices/accounts/{getattr(names, name)}", "2023-05-01")
        role(providers, account, worker, role_id)
    for zone in (("privatelink.cognitiveservices.azure.com",) if isinstance(run, FiveModalityStagingRun) else
                 ("privatelink.cognitiveservices.azure.com", "privatelink.api.videoindexer.ai")):
        base = add(providers, "Microsoft.Network/privateDnsZones/" + zone, "2020-06-01")
        add(providers, base + "/virtualNetworkLinks/" + names.dns_link, "2020-06-01")
    for label in (("speech", "ocr") if isinstance(run, FiveModalityStagingRun) else ("speech", "ocr", "vi")):
        endpoint(providers, label)
    if isinstance(run, CombinedStagingRun):
        vault = add(github_network, "Microsoft.KeyVault/vaults/" + names.vault, "2023-07-01")
        for identity in (api, worker):
            role(github_network, vault, identity, "4633458b-17de-408a-b874-0445c86b69e6")
    endpoint(github_network, "github-vault")
    vault_dns = add(github_network, "Microsoft.Network/privateDnsZones/privatelink.vaultcore.azure.net", "2020-06-01")
    add(github_network, vault_dns + "/virtualNetworkLinks/" + names.dns_link, "2020-06-01")
    store = root + "Microsoft.Storage/storageAccounts/" + names.storage
    topic = root + f"Microsoft.EventGrid/systemTopics/{names.topic}"
    cosmos = root + f"Microsoft.DocumentDB/databaseAccounts/{names.cosmos}"
    failed = add(access, store + "/blobServices/default/containers/eventgrid-failed", "2023-05-01")
    role(access, failed, topic, blob_w)
    role(access, failed, worker, "b7e6dc6d-f1e8-4753-8033-0f276bb0955b")
    role(access, store, worker, "974c5e8b-45b9-4653-ba55-5f855dd0fb88")
    endpoint(access, "input-queue")
    add(access, cosmos + "/sqlRoleAssignments/" + guid(cosmos, "jobs", api), "2024-05-15")
    snapshot = add(access, store + "/blobServices/default/containers/snapshots", "2023-05-01")
    role(access, snapshot, worker, blob_w)
    add(access, f"Microsoft.App/jobs/{names.job('git-fixture')}", "2025-01-01")
    result = {"providers": providers, "github-network": github_network, "access": access}
    if isinstance(run, CombinedStagingRun):
        recovery = []
        database_name = "foundry-recovery-" + run.run_id
        database = add(recovery, cosmos + "/sqlDatabases/" + database_name, "2024-05-15")
        for name in ("sources", "jobs", "publication"):
            add(recovery, database + "/containers/" + name, "2024-05-15")
        for name, identity in (("sources", api), ("publication", api), ("sources", worker),
                               ("jobs", worker), ("publication", worker)):
            add(recovery, cosmos + "/sqlRoleAssignments/" + guid(cosmos, database_name, name, identity),
                "2024-05-15")
        derived = add(recovery, store + "/blobServices/default/containers/derived-t43", "2023-05-01")
        role(recovery, derived, worker, blob_w)
        role(recovery, derived, api, "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1")
        result["recovery-data"] = recovery
    return result


def inventory(run, sender_principal):
    kind = run_type_for(run.run_id)
    base = t40_inventory(run, sender_principal,
                         validate_manifest=lambda m, pin: t40_reviewed(m, pin, run_type=kind))["stages"]
    base.update(additions(run))
    result = {"run": asdict(run), "stages": {stage: base[stage] for stage in stage_types_for(run)}}
    reviewed(result, fingerprint(result))
    return result


def reviewed(manifest, pin):
    kind = run_type_for(manifest.get("run", {}).get("run_id"))
    run_record = kind.from_record(manifest["run"])
    run, stages = t40_reviewed(manifest, pin, stage_types=stage_types_for(run_record), max_resources=180 if isinstance(run_record, CombinedStagingRun) else 160, run_type=kind)
    if utc(run.expires) - utc(run.cleanup) < timedelta(minutes=90):
        raise ValueError("T41 requires at least 90 minutes of independent teardown")
    for stage, exact in additions(run).items():
        if {tuple(sorted(row.items())) for row in stages[stage]} != {tuple(sorted(row.items())) for row in exact}:
            raise ValueError("T41 extra stage differs from its exact inventory: " + stage)
    if isinstance(run, FiveModalityStagingRun):
        # The base manifest also must not hide a replacement or extra provider
        # under another stage type. Only the Relay sender grant's opaque UUID
        # depends on an externally approved principal; its scope/type stays exact.
        placeholder = "00000000-0000-0000-0000-000000000000"
        base = t40_inventory(run, placeholder, validate_manifest=lambda m, p: t40_reviewed(m, p, run_type=kind))["stages"]
        relay = (f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/"
                 f"Microsoft.Relay/namespaces/{names_for(run.run_id).relay}/hybridConnections/release")
        sender = {"id": relay + "/providers/Microsoft.Authorization/roleAssignments/" + guid(relay, placeholder, "relay-send"),
                  "apiVersion": "2022-04-01"}
        for stage, rows in base.items():
            expected = {tuple(sorted(r.items())) for r in rows if r != sender}
            actual = {tuple(sorted(r.items())) for r in stages[stage]}
            if stage == "publisher":
                other = actual - expected
                if len(other) != 1 or not expected <= actual:
                    raise ValueError("current provider manifest changed Relay scope")
                entry = dict(next(iter(other)))
                prefix = relay + "/providers/Microsoft.Authorization/roleAssignments/"
                if (entry.get("apiVersion") != "2022-04-01" or not entry.get("id", "").startswith(prefix)
                        or not re.fullmatch(r"[a-f0-9-]{36}", entry["id"][len(prefix):])):
                    raise ValueError("current provider manifest changed Relay sender scope")
            elif actual != expected:
                raise ValueError("current base stage differs from exact five-modality inventory: " + stage)
        if sum(map(len, stages.values())) != 134:
            raise ValueError("current five-modality inventory must contain exactly 134 resources")
    return run, stages
