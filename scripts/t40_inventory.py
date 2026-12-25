"""Create the exact disposable T40 ARM inventory before any staging resources exist."""
import argparse
from dataclasses import asdict
import json
import os
import re
import uuid

from t22_watchdog import fingerprint
from t40_teardown import StagingRun, reviewed
from staging_names import names_for


GUID_NS = uuid.UUID("11fb06fb-712d-4ddd-98c7-e71bbd588830")


def guid(*parts):
    return str(uuid.uuid5(GUID_NS, "-".join(parts)))


def inventory(run, sender_principal, *, validate_manifest=reviewed):
    if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", sender_principal):
        raise ValueError("expected the exact approved Relay sender principal")
    names = names_for(run.run_id)
    p = run.stack
    if p != names.prefix or run.resource_group != names.resource_group:
        raise ValueError("run differs from exact naming profile")
    root = f"/subscriptions/{run.subscription}"
    scope = f"{root}/resourceGroups/{run.resource_group}/providers/"
    stages = {name: [] for name in ("foundation", "function-storage", "publisher", "functions", "runtime", "events")}

    def add(stage, path, version):
        resource_id = path if path.startswith(scope) else scope + path
        stages[stage].append({"id": resource_id, "apiVersion": version})
        return resource_id

    def role(stage, target, *seed):
        return add(stage, target + "/providers/Microsoft.Authorization/roleAssignments/"
                   + guid(target, *seed), "2022-04-01")

    def blob(stage, name, children):
        base = add(stage, f"Microsoft.Storage/storageAccounts/{name}", "2023-05-01")
        service = add(stage, f"{base}/blobServices/default", "2023-05-01")
        return base, {name: add(stage, f"{service}/containers/{name}", "2023-05-01") for name in children}

    def private(stage, label, zone, *, existing_zone=False):
        ep = add(stage, f"Microsoft.Network/privateEndpoints/{names.private_endpoint(label)}", "2024-05-01")
        add(stage, ep + "/privateDnsZoneGroups/default", "2024-05-01")
        if not existing_zone:
            dns = add(stage, f"Microsoft.Network/privateDnsZones/{zone}", "2020-06-01")
            add(stage, f"{dns}/virtualNetworkLinks/{names.dns_link}", "2020-06-01")

    foundation = "foundation"
    add(foundation, f"Microsoft.Network/virtualNetworks/{names.vnet}", "2024-05-01")
    identities = {name: add(foundation, f"Microsoft.ManagedIdentity/userAssignedIdentities/{names.identity(name)}",
                            "2023-01-31") for name in ("api", "worker", "reader", "writer")}
    acr = add(foundation, f"Microsoft.ContainerRegistry/registries/{names.registry}", "2025-11-01")
    for name, rid in (("writer", "2a1e307c-b015-4ebd-883e-5b7698a07328"),
                      ("reader", "b93aa761-3e63-49ed-ac28-beffa264f7ac")):
        role(foundation, acr, identities[name], f"{root}/providers/Microsoft.Authorization/roleDefinitions/{rid}")
    _, docs = blob(foundation, names.storage, ("inputs", "derived"))
    search = add(foundation, f"Microsoft.Search/searchServices/{names.search}", "2023-11-01")
    for name, rid in (("worker", "7ca78c08-252a-4471-8644-bb5ff32d4ba0"),
                      ("worker", "8ebe5a00-799e-43f5-93ac-243d3dce84a7"),
                      ("api", "1407120a-92aa-4202-b7e9-c0e197c71c8f")):
        role(foundation, search, identities[name], rid)
    blob_w = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
    blob_r = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"
    for cont, name, rid in (("inputs", "worker", blob_r), ("inputs", "api", blob_w),
                            ("derived", "worker", blob_w), ("derived", "api", blob_r)):
        role(foundation, docs[cont], identities[name], rid)
    cosmos = add(foundation, f"Microsoft.DocumentDB/databaseAccounts/{names.cosmos}", "2024-05-15")
    database = add(foundation, cosmos + "/sqlDatabases/foundry-operations", "2024-05-15")
    for name in ("sources", "jobs", "publication"):
        add(foundation, f"{database}/containers/{name}", "2024-05-15")
    for cont, name in (("sources", "api"), ("publication", "api"), ("sources", "worker"),
                       ("jobs", "worker"), ("publication", "worker")):
        add(foundation, cosmos + "/sqlRoleAssignments/" + guid(cosmos, cont, identities[name]), "2024-05-15")
    sb = add(foundation, f"Microsoft.ServiceBus/namespaces/{names.bus}", "2024-01-01")
    add(foundation, sb + "/networkRuleSets/default", "2024-01-01")
    queue = add(foundation, sb + "/queues/blob-ingest", "2024-01-01")
    topic = add(foundation, f"Microsoft.EventGrid/systemTopics/{names.topic}", "2022-06-15")
    role(foundation, queue, topic, "69a216fc-b8fb-44d8-bc22-1f3c2cd27a39")
    role(foundation, queue, identities["worker"], "4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0")
    for label, zone in (("registry", "privatelink.azurecr.io"), ("search", "privatelink.search.windows.net"),
                        ("cosmos", "privatelink.documents.azure.com"), ("blob", "privatelink.blob.core.windows.net"),
                        ("bus", "privatelink.servicebus.windows.net")):
        private(foundation, label, zone)

    stage = "function-storage"
    host, folders = blob(stage, names.host_storage, ("function-packages", "function-incoming"))
    for rid in ("b7e6dc6d-f1e8-4753-8033-0f276bb0955b", "974c5e8b-45b9-4653-ba55-5f855dd0fb88",
                "0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3"):
        role(stage, host, identities["worker"], rid)
    role(stage, folders["function-incoming"], identities["writer"], blob_w)
    for service in ("blob", "queue", "table"):
        private(stage, "func-" + service, f"privatelink.{service}.core.windows.net",
                existing_zone=service == "blob")

    stage = "publisher"
    add(stage, f"Microsoft.App/managedEnvironments/{names.aca_env}", "2025-01-01")
    relay = add(stage, f"Microsoft.Relay/namespaces/{names.relay}", "2024-01-01")
    connection = add(stage, relay + "/hybridConnections/release", "2024-01-01")
    role(stage, connection, sender_principal, "relay-send")
    role(stage, connection, identities["writer"], "relay-listen")
    for name in ("publish", "readback"):
        add(stage, f"Microsoft.App/jobs/{names.job(name)}", "2025-01-01")

    stage = "functions"
    add(stage, f"Microsoft.Web/serverfarms/{names.function_plan}", "2024-04-01")
    function = add(stage, f"Microsoft.Web/sites/{names.function_app}", "2024-04-01")
    for channel in ("scm", "ftp"):
        add(stage, f"{function}/basicPublishingCredentialsPolicies/{channel}", "2024-04-01")
    private(stage, "func-scm", "privatelink.azurewebsites.net")
    role_name = guid(f"{root}/resourceGroups/{run.resource_group}", "t40-scm-submit")
    add(stage, f"Microsoft.Authorization/roleDefinitions/{role_name}", "2022-04-01")
    role(stage, function, identities["writer"], "t40-scm-submit")
    stage = "runtime"
    for name in ("api", "reranker"):
        add(stage, f"Microsoft.App/containerApps/{names.app(name)}", "2025-01-01")
    add(stage, f"Microsoft.App/jobs/{names.job('bootstrap')}", "2025-01-01")
    add("events", topic + "/eventSubscriptions/synthetic-inputs-created", "2022-06-15")

    m = {"run": asdict(run), "stages": stages}
    validate_manifest(m, fingerprint(m))
    return m


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("--run", "--start", "--watch-id", "--watch-at", "--sender-principal", "--output"):
        p.add_argument(name, required=True)
    a = p.parse_args()
    r = StagingRun.new(a.run, a.start, a.watch_id, a.watch_at)
    manifest = inventory(r, a.sender_principal)
    fd = os.open(a.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(manifest, f, sort_keys=True, separators=(",", ":"))
    print(fingerprint(manifest))


if __name__ == "__main__":
    main()
