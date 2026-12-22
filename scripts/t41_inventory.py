"""Exact disposable T41 inventory, expanding but not altering the T40 default."""
from dataclasses import asdict
from datetime import timedelta

from t22_deadline import utc
from t22_watchdog import fingerprint
from t40_inventory import inventory as t40_inventory, guid
from t40_teardown import STACKS, reviewed as t40_reviewed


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


def additions(run):
    prefix = run.stack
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
        ep = add(rows, f"Microsoft.Network/privateEndpoints/{prefix}-{label}", "2024-05-01")
        add(rows, ep + "/privateDnsZoneGroups/default", "2024-05-01")
    worker = root + f"Microsoft.ManagedIdentity/userAssignedIdentities/{prefix}-worker"
    api = root + f"Microsoft.ManagedIdentity/userAssignedIdentities/{prefix}-api"
    blob_w = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
    vstore = add(providers, "Microsoft.Storage/storageAccounts/fdrt41vi" + run.run_id, "2023-05-01")
    video = add(providers, f"Microsoft.VideoIndexer/accounts/{prefix}-vi", "2025-04-01")
    role(providers, vstore, video, blob_w)
    add(providers, "Microsoft.Authorization/roleDefinitions/" + guid(group, "t41-video-token"), "2022-04-01")
    role(providers, video, worker, "t41-video-token")
    for name, role_id in (("speech", "f2dc8367-1007-4938-bd23-fe263f013447"),
                          ("ocr", "a97b65f3-24c7-4388-baec-2e87135dc908")):
        account = add(providers, f"Microsoft.CognitiveServices/accounts/{prefix}-{name}", "2023-05-01")
        role(providers, account, worker, role_id)
    for zone in ("privatelink.cognitiveservices.azure.com", "privatelink.api.videoindexer.ai"):
        base = add(providers, "Microsoft.Network/privateDnsZones/" + zone, "2020-06-01")
        add(providers, base + "/virtualNetworkLinks/" + prefix, "2020-06-01")
    for label in ("speech", "ocr", "vi"):
        endpoint(providers, label)
    endpoint(github_network, "github-vault")
    vault_dns = add(github_network, "Microsoft.Network/privateDnsZones/privatelink.vaultcore.azure.net", "2020-06-01")
    add(github_network, vault_dns + "/virtualNetworkLinks/" + prefix, "2020-06-01")
    store = root + "Microsoft.Storage/storageAccounts/fdrt40" + run.run_id
    topic = root + f"Microsoft.EventGrid/systemTopics/{prefix}-blob"
    cosmos = root + f"Microsoft.DocumentDB/databaseAccounts/{prefix}"
    failed = add(access, store + "/blobServices/default/containers/eventgrid-failed", "2023-05-01")
    role(access, failed, topic, blob_w)
    role(access, failed, worker, "b7e6dc6d-f1e8-4753-8033-0f276bb0955b")
    role(access, store, worker, "974c5e8b-45b9-4653-ba55-5f855dd0fb88")
    endpoint(access, "input-queue")
    add(access, cosmos + "/sqlRoleAssignments/" + guid(cosmos, "jobs", api), "2024-05-15")
    snapshot = add(access, store + "/blobServices/default/containers/snapshots", "2023-05-01")
    role(access, snapshot, worker, blob_w)
    add(access, f"Microsoft.App/jobs/{prefix}-git-fixture", "2025-01-01")
    return {"providers": providers, "github-network": github_network, "access": access}


def inventory(run, sender_principal):
    base = t40_inventory(run, sender_principal)["stages"]
    base.update(additions(run))
    result = {"run": asdict(run), "stages": {stage: base[stage] for stage in STAGES}}
    reviewed(result, fingerprint(result))
    return result


def reviewed(manifest, pin):
    run, stages = t40_reviewed(manifest, pin, stage_types=STAGES, max_resources=160)
    if utc(run.expires) - utc(run.cleanup) < timedelta(minutes=90):
        raise ValueError("T41 requires at least 90 minutes of independent teardown")
    for stage, exact in additions(run).items():
        if {tuple(sorted(row.items())) for row in stages[stage]} != {tuple(sorted(row.items())) for row in exact}:
            raise ValueError("T41 extra stage differs from its exact inventory: " + stage)
    return run, stages
