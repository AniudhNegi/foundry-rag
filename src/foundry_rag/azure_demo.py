"""Run the public synthetic RAG fixture using Azure models and a managed identity."""

import argparse
import ipaddress
import json
import os
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .azure_models import FoundryConfig, FoundryError, FoundryModels, _NoRedirect
from .demo import DemoSession, QUESTION

_CLIENT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


def _read_token(request):
    # A managed identity header must never travel via a proxy or a redirect.
    with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=5) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise FoundryError("Managed identity response exceeds size limit")
    return json.loads(raw)["access_token"]


def container_apps_token_provider(settings, *, read_token=_read_token, resource="https://ai.azure.com"):
    """Get an allowlisted service token from the local platform identity endpoint."""
    if resource not in ("https://ai.azure.com", "https://search.azure.com",
                        "https://storage.azure.com/", "https://cosmos.azure.com"):
        raise ValueError("unexpected managed identity audience")
    endpoint = settings.get("IDENTITY_ENDPOINT", "")
    header = settings.get("IDENTITY_HEADER", "")
    client = settings.get("AZURE_CLIENT_ID", "")
    if (not endpoint or not endpoint.isascii()
            or any(ord(char) < 33 or ord(char) == 127 for char in endpoint)):
        raise ValueError("Container Apps identity endpoint is missing or invalid")
    parsed = urlsplit(endpoint)
    if (parsed.scheme != "http" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment or not parsed.path):
        raise ValueError("expected a local Container Apps identity endpoint")
    if parsed.hostname != "localhost":
        try:
            address = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            raise ValueError("expected a local Container Apps identity endpoint") from None
        if not (address.is_loopback or address.is_link_local):
            raise ValueError("expected a local Container Apps identity endpoint")
    if (not header or not header.isascii()
            or any(ord(char) < 33 or ord(char) == 127 for char in header)
            or not _CLIENT_ID.fullmatch(client)):
        raise ValueError("Container Apps identity header or managed identity client ID is invalid")
    params = urlencode({"resource": resource, "api-version": "2019-08-01",
                        "client_id": client})

    def get_token():
        req = Request(endpoint + "?" + params, headers={"X-IDENTITY-HEADER": header})
        try:
            return read_token(req)
        except Exception:
            raise FoundryError("Container Apps managed identity token request failed") from None

    return get_token


def run_synthetic(models):
    session = DemoSession(models=models)
    outcome = session.query(QUESTION)
    for claim in outcome.claims:
        locator = session.resolve(claim.evidence_id)
        if locator and locator["page"] == 63 and "Document D | 1.29" in claim.quote:
            return {"mode": "synthetic_with_azure_models", "status": "answered",
                    "dimensions": models.config.dimensions, "page": locator["page"]}
    return {"mode": "synthetic_with_azure_models", "status": "expected_citation_not_verified"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Allow three synthetic model requests")
    args = parser.parse_args(argv)
    if not args.execute:
        parser.error("Use --execute to opt in to the Azure model requests")
    try:
        config = FoundryConfig(os.environ.get("FOUNDRY_OPENAI_ENDPOINT", ""),
                               os.environ.get("FOUNDRY_EMBEDDING_DEPLOYMENT", ""),
                               os.environ.get("FOUNDRY_ANSWER_DEPLOYMENT", ""),
                               int(os.environ.get("FOUNDRY_EMBEDDING_DIMENSIONS", "1536")))
        models = FoundryModels(config, container_apps_token_provider(os.environ))
    except ValueError:
        parser.error("Azure model or managed identity configuration is missing or invalid")
    try:
        result = run_synthetic(models)
    except FoundryError as error:
        print(json.dumps({"status": "provider_error", "http_status": error.status}))
        return 1
    print(json.dumps(result))
    return 0 if result["status"] == "answered" else 1


if __name__ == "__main__":
    raise SystemExit(main())
