"""Run the public synthetic RAG fixture using Azure models and a managed identity."""

import argparse
from base64 import urlsafe_b64decode
from dataclasses import dataclass
import ipaddress
import json
import os
import re
from threading import Lock
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .azure_models import FoundryConfig, FoundryError, FoundryModels, _NoRedirect
from .demo import DemoSession, QUESTION

_CLIENT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


@dataclass(frozen=True, repr=False)
class _IdentityLease:
    token: str
    expires_on: object


def _expiry(lease):
    """Read cache lifetime only, never authenticate/authorize from parsed claims."""
    value = lease.expires_on
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}", value):
        return int(value)
    # Some platform identity responses use formatted dates. JWT exp is a
    # conservative cache hint from the trusted local endpoint, not a validation.
    try:
        raw = lease.token.split(".")[1]
        if len(raw) > 16384:
            return None
        claim = json.loads(urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        exp = claim.get("exp")
        return exp if type(exp) is int and exp > 0 else None
    except (IndexError, ValueError, TypeError, AttributeError, UnicodeDecodeError):
        return None


def _read_token(request):
    # A managed identity header must never travel via a proxy or a redirect.
    with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=5) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise FoundryError("Managed identity response exceeds size limit")
    row = json.loads(raw)
    return _IdentityLease(row["access_token"], row.get("expires_on"))


def container_apps_token_provider(settings, *, read_token=_read_token, resource="https://ai.azure.com",
                                  wall_clock=time.time, monotonic=time.monotonic):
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

    # A closure is created for one exact local endpoint, identity and audience.
    # Never cache user/delegated tokens, ACL results, document access or HTTP
    # responses. Bound cache lifetime to 120 seconds and refresh 120 seconds
    # before the trusted lease expiry. The lock collapses concurrent refreshes.
    lock = Lock()
    cached = None
    expires = 0
    refresh_at = 0

    def get_token():
        nonlocal cached, expires, refresh_at
        with lock:
            if cached is not None and monotonic() < refresh_at and wall_clock() + 120 < expires:
                return cached
            # Do not fall back to stale credentials when refresh fails.
            cached = None
            req = Request(endpoint + "?" + params, headers={"X-IDENTITY-HEADER": header})
            try:
                lease = read_token(req)
                token = lease.token if isinstance(lease, _IdentityLease) else lease
                if (not isinstance(token, str) or not token or len(token) > 65536
                        or not token.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in token)):
                    raise ValueError("invalid managed identity token")
                if isinstance(lease, _IdentityLease):
                    expiry = _expiry(lease)
                    if expiry is not None:
                        remaining = expiry - wall_clock()
                        if remaining <= 0:
                            raise ValueError("expired managed identity token")
                        ttl = min(120, remaining - 120)
                        if ttl > 0:
                            cached, expires, refresh_at = token, expiry, monotonic() + ttl
                return token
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
