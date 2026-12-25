"""Exact cleanup checks for T41's two temporary vault secret-reader grants.

Never retrieve secrets, change the vault firewall, or delete any existing vault
role or private endpoint connection whose exact run ownership is not proved.
"""
from fnmatch import fnmatchcase

from t22_watchdog import Unavailable
from t40_foundry_access import verify_existing
from t40_inventory import guid
from t41_inventory import CombinedStagingRun
from staging_names import names_for

VAULT_ROLE = "4633458b-17de-408a-b874-0445c86b69e6"
ARM = "2022-04-01"
VAULT_VERSION = "2023-07-01"


def vault(run):
    if isinstance(run, CombinedStagingRun):
        return (f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/"
                f"Microsoft.KeyVault/vaults/{names_for(run.run_id).vault}")
    return f"/subscriptions/{run.subscription}/resourceGroups/rag_foundry_test/providers/Microsoft.KeyVault/vaults/fdr-github-9c5ce900"


def secret_scope(run):
    return f"{vault(run)}/secrets/t41-github-{run.run_id}"


def endpoint(run):
    return (f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/"
            f"Microsoft.Network/privateEndpoints/{names_for(run.run_id).private_endpoint('github-vault')}")


def grants(run):
    root = f"/subscriptions/{run.subscription}"
    secret = secret_scope(run)
    role = root + "/providers/Microsoft.Authorization/roleDefinitions/" + VAULT_ROLE
    for name in ("api", "worker"):
        ident = (f"{root}/resourceGroups/{run.resource_group}/providers/Microsoft.ManagedIdentity/"
                 f"userAssignedIdentities/{names_for(run.run_id).identity(name)}")
        assignment = f"{secret}/providers/Microsoft.Authorization/roleAssignments/{guid(secret, ident, VAULT_ROLE)}"
        yield secret, role, ident, assignment


def connection_absent(run, azure):
    row = azure.call("GET", vault(run), VAULT_VERSION)
    if not isinstance(row, dict) or row.get("id", "").casefold() != vault(run).casefold():
        raise Unavailable("existing vault identity not confirmed")
    listing = azure.call("GET", vault(run) + "/privateEndpointConnections", VAULT_VERSION)
    connections = (listing or {}).get("value")
    if not isinstance(connections, list) or listing.get("nextLink"):
        raise Unavailable("vault private connection inventory unavailable")
    for entry in connections:
        if entry.get("properties", {}).get("privateEndpoint", {}).get("id", "").casefold() == endpoint(run).casefold():
            raise Unavailable("temporary vault private connection still present")


def preflight(run, azure):
    if isinstance(run, CombinedStagingRun):
        if azure.call("GET", vault(run), VAULT_VERSION) is not None:
            raise ValueError("temporary credential vault already exists")
        return
    connection_absent(run, azure)
    # Exact secret-scoped RBAC management permission is required. Never log
    # or read the secret value; ARM permissions are management metadata only.
    effective = azure.call("GET", secret_scope(run) + "/providers/Microsoft.Authorization/permissions", ARM)
    for operation in ("read", "delete"):
        action = "microsoft.authorization/roleassignments/" + operation
        if not any(any(fnmatchcase(action, p.casefold()) for p in row.get("actions", []))
                   and not any(fnmatchcase(action, p.casefold()) for p in row.get("notActions", []))
                   for row in (effective or {}).get("value", [])):
            raise ValueError("exact synthetic secret-grant cleanup permissions unavailable")
    for _, _, _, assignment in grants(run):
        if azure.call("GET", assignment, ARM) is not None:
            raise ValueError("temporary vault grant already exists before arming")


def remove(run, azure):
    if isinstance(run, CombinedStagingRun):
        # Vault and its two grants are in the reviewed stack, not persistent.
        return False
    changed = False
    for scope, role, identity, assignment in grants(run):
        evidence = azure.call("GET", assignment, ARM)
        if verify_existing(azure, scope, role, identity, assignment, evidence, run.run_id):
            azure.call("DELETE", assignment, ARM)
            changed = True
    return changed


def final_absence(run, azure):
    if isinstance(run, CombinedStagingRun):
        if azure.call("GET", vault(run), VAULT_VERSION) is not None:
            raise Unavailable("disposable credential vault remains")
        return
    connection_absent(run, azure)
    for _, _, _, assignment in grants(run):
        if azure.call("GET", assignment, ARM) is not None:
            raise Unavailable("temporary vault secret-reader grant remains")
