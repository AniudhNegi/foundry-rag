"""Seed only the disposable T22 index and one synthetic collection grant."""

import argparse
from hashlib import sha256
import json
import os
import re
import sys

sys.path.insert(0, "/app/foundry-t22.pyz")
from foundry_rag.azure_demo import container_apps_token_provider
from foundry_rag.providers.azure_search import _API
from foundry_rag.blob_ingress import CosmosIngressStore
from foundry_rag.contracts import digest
from foundry_rag.catalog.cosmos_publication import _request
from foundry_rag.entra_api import guid
from foundry_rag.search_schema import index_schema
from foundry_rag.catalog.source_access import CosmosSourceAccess


COLLECTION = "synthetic-t22"


def _contains(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _contains(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(_contains(a, b) for a, b in zip(actual, expected)))
    return type(actual) is type(expected) and actual == expected


def seed(settings, *, request=_request, provider=container_apps_token_provider):
    run_id = settings["SMOKE_RUN_ID"]
    if not re.fullmatch(r"[a-z0-9]{6,12}", run_id):
        raise ValueError("expected a disposable run ID")
    stage = settings.get("SMOKE_STAGE", "t22")
    if stage not in ("t22", "t40"):
        raise ValueError("expected an explicitly supported disposable smoke stage")
    prefix = f"fdr{stage}-{run_id}"
    search = f"https://{prefix}.search.windows.net"
    cosmos = f"https://{prefix}.documents.azure.com"
    if (settings["FOUNDRY_SEARCH_ENDPOINT"].rstrip("/") != search
            or settings["FOUNDRY_COSMOS_ENDPOINT"].rstrip("/") != cosmos
            or settings["FOUNDRY_SEARCH_INDEX"] != COLLECTION
            or settings["FOUNDRY_EMBEDDING_DIMENSIONS"] != "1536"):
        raise ValueError("bootstrap only accepts its matching disposable services")
    tenant = guid(settings["ENTRA_TENANT_ID"])
    subject = guid(settings["SMOKE_SUBJECT_ID"])
    if int(subject.replace("-", ""), 16) == 0:
        raise ValueError("expected a test user object ID")

    recovery = settings.get("SMOKE_T41_RECOVERY_ENABLED", "0")
    raw_git = settings.get("SMOKE_T41_GITHUB_PIN", "")
    pin_hash = settings.get("SMOKE_T41_GITHUB_PIN_SHA256", "")
    if recovery not in ("0", "1") or ((recovery == "1" or raw_git or pin_hash) and stage != "t40"):
        raise ValueError("T41 controls require an explicit disposable stage")
    extra = []
    if raw_git or pin_hash:
        if len(raw_git) > 2048 or not re.fullmatch(r"[a-f0-9]{64}", pin_hash) or sha256(raw_git.encode()).hexdigest() != pin_hash:
            raise ValueError("expected the separately reviewed Git fixture pin")
        from foundry_rag.github.github_snapshot import SnapshotPin
        from foundry_rag.github.github_webhook import mapping_records, _object
        from foundry_rag.github.repository_entitlements import grant_record
        pin = SnapshotPin(**json.loads(raw_git, object_pairs_hook=_object))
        if (pin.tenant != tenant or pin.collection != COLLECTION or pin.policy != COLLECTION
                or pin.branch != "main" or pin.account != 69972736 or pin.repository == 1499772511
                or pin.epoch != 1 or str(pin.app) != settings.get("SMOKE_T41_GITHUB_APP_ID")):
            raise ValueError("Git fixture outside the approved synthetic scope")
        extra.extend(mapping_records(pin.app, pin.installation, pin.repository, pin.account,
                                     tenant, COLLECTION, COLLECTION, "main", pin.epoch))
        extra.append(grant_record(pin, subject))

    schema = index_schema(COLLECTION, 1536)
    url = f"{search}/indexes/{COLLECTION}?api-version={_API}"
    search_token = provider(settings, resource="https://search.azure.com")
    headers = {"Authorization": f"Bearer {search_token()}", "Content-Type": "application/json"}
    status, result = request("PUT", url, {**headers, "If-None-Match": "*"}, json.dumps(schema).encode())
    if status in (409, 412):
        status, result = request("GET", url, headers, None)
        if status != 200 or not _contains(result, schema):
            raise RuntimeError("conflicting synthetic Search schema")
    elif status != 201:
        raise RuntimeError("synthetic Search index creation failed")

    access = CosmosSourceAccess(cosmos, provider(settings, resource="https://cosmos.azure.com"), request=request)
    store = CosmosIngressStore(access)
    purposes = ("reader", "uploader", "operator") if recovery == "1" else ("reader", "uploader")
    for purpose in purposes:
        key = digest(purpose, tenant, COLLECTION, subject)
        grant = {"id": key, "sourceKey": key, "tenant": tenant, "collection": COLLECTION,
                 "subject": subject, "policies": [COLLECTION]}
        actual = store.create("sources", grant)
        if not _contains(actual, grant):
            raise RuntimeError("conflicting synthetic source grant")
    for grant in extra:
        actual = store.create("sources", grant)
        if not _contains(actual, grant):
            raise RuntimeError("conflicting synthetic Git fixture control record")
    return {"status": "seeded", "index": COLLECTION, "access_records": len(purposes) + len(extra)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    if not parser.parse_args().execute:
        parser.error("live data-plane calls require --execute")
    try:
        print(json.dumps(seed(os.environ)))
    except (RuntimeError, ValueError, KeyError) as error:
        print(json.dumps({"status": "failed", "error_type": type(error).__name__}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
