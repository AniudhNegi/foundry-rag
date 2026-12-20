"""Seed only the disposable T22 index and one synthetic collection grant."""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, "/app/foundry-t22.pyz")
from foundry_rag.azure_demo import container_apps_token_provider
from foundry_rag.azure_search import _API
from foundry_rag.blob_ingress import CosmosIngressStore
from foundry_rag.contracts import digest
from foundry_rag.cosmos_publication import _request
from foundry_rag.entra_api import guid
from foundry_rag.search_schema import index_schema
from foundry_rag.source_access import CosmosSourceAccess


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
    for purpose in ("reader", "uploader"):
        key = digest(purpose, tenant, COLLECTION, subject)
        grant = {"id": key, "sourceKey": key, "tenant": tenant, "collection": COLLECTION,
                 "subject": subject, "policies": [COLLECTION]}
        actual = store.create("sources", grant)
        if not _contains(actual, grant):
            raise RuntimeError("conflicting synthetic source grant")
    return {"status": "seeded", "index": COLLECTION, "access_records": 2}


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
