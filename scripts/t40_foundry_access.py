"""Exact temporary inference grants on the existing staging Foundry account."""
from fnmatch import fnmatchcase
import re
import uuid
from staging_names import names_for


FOUNDRY_SCOPE = ("resourceGroups/rag_foundry_test/providers/Microsoft.CognitiveServices/"
                 "accounts/anirudhFoundryTest")
INFERENCE_ROLE = "5e0bd9bd-7b93-4f28-af87-19fc36ad61bd"
VERSIONS = {"role": "2022-04-01", "identity": "2023-01-31"}
GUID_NS = uuid.UUID("11fb06fb-712d-4ddd-98c7-e71bbd588830")


def grants(run):
    """Only API and Durable worker; never publisher, teardown, or other identities."""
    root = f"/subscriptions/{run.subscription}"
    account = f"{root}/{FOUNDRY_SCOPE}"
    definition = f"{root}/providers/Microsoft.Authorization/roleDefinitions/{INFERENCE_ROLE}"
    for kind in ("api", "worker"):
        identity = (f"{root}/resourceGroups/{run.resource_group}/providers/"
                    f"Microsoft.ManagedIdentity/userAssignedIdentities/{names_for(run.run_id).identity(kind)}")
        aid = uuid.uuid5(GUID_NS, "-".join((account, identity, INFERENCE_ROLE)))
        yield account, definition, identity, f"{account}/providers/Microsoft.Authorization/roleAssignments/{aid}"


def verify_existing(azure, account, definition, identity, assignment, evidence, run_id):
    if evidence is None:
        return False
    got = azure.call("GET", identity, VERSIONS["identity"])
    if not isinstance(got, dict) or got.get("id", "").casefold() != identity.casefold():
        raise ValueError("cannot establish this run's identity")
    tags = got.get("tags") or {}
    if tags.get("smokeRun") != run_id or tags.get("purpose") != "foundry-rag-synthetic-t40":
        raise ValueError("wrong inference identity ownership")
    actual = evidence.get("properties") or {}
    principal = (got.get("properties") or {}).get("principalId", "")
    if (not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", principal)
            or evidence.get("id", "").casefold() != assignment.casefold()
            or actual.get("scope", "").casefold() != account.casefold()
            or actual.get("roleDefinitionId", "").casefold() != definition.casefold()
            or actual.get("principalId", "") != principal
            or actual.get("principalType", "") != "ServicePrincipal"):
        raise ValueError("unexpected Foundry grant; refusing deletion")
    return True


def assert_absent(run, azure):
    checked = tuple(grants(run))
    scope = checked[0][0]
    effective = azure.call("GET", scope + "/providers/Microsoft.Authorization/permissions", VERSIONS["role"])
    for operation in ("read", "delete"):
        action = f"microsoft.authorization/roleassignments/{operation}"
        allowed = any(
            any(fnmatchcase(action, pat.casefold()) for pat in grant.get("actions", []))
            and not any(fnmatchcase(action, pat.casefold()) for pat in grant.get("notActions", []))
            for grant in (effective or {}).get("value", [])
        )
        if not allowed:
            raise ValueError("cleanup needs separately authorized Foundry grant permissions")
    for _, _, _, assignment in checked:
        if azure.call("GET", assignment, VERSIONS["role"]) is not None:
            raise ValueError("a reviewed temporary Foundry grant already exists")


def remove_owned(run, azure):
    changed = False
    for account, definition, identity, assignment in grants(run):
        got = azure.call("GET", assignment, VERSIONS["role"])
        if verify_existing(azure, account, definition, identity, assignment, got, run.run_id):
            azure.call("DELETE", assignment, VERSIONS["role"])
            changed = True
    return changed
