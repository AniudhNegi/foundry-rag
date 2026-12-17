"""Authenticate the API's delegated Entra tokens and authorize source status lookups."""

from dataclasses import dataclass
import json
import re
from uuid import UUID

import jwt

_TOKEN = re.compile(r"(?i:Bearer) ([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)")
_ROUTE = re.compile(r"/v1/collections/([a-zA-Z0-9_-]{1,64})/sources/([a-zA-Z0-9_-]{1,128})/status")
_STATES = {"queued", "extracting", "indexing", "ready", "failed", "revoked"}


class Unauthorized(ValueError):
    """Reject invalid identity without including any token or signature detail."""


def guid(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value:
        raise ValueError("expected a canonical UUID")
    return value


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    object_id: str


class EntraAccessTokens:
    """Validate v2 access tokens for one API, one tenant, and approved client apps."""

    def __init__(self, tenant, audience, clients, *, scope="Sources.Read", select_key=None):
        self.tenant = guid(tenant)
        self.audience = guid(audience)
        self.clients = frozenset(guid(client) for client in clients)
        if not self.clients or not re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{0,63}", scope):
            raise ValueError("missing allowed clients or scope")
        self.scope = scope
        self.issuer = f"https://login.microsoftonline.com/{self.tenant}/v2.0"
        if select_key is None:
            endpoint = f"https://login.microsoftonline.com/{self.tenant}/discovery/v2.0/keys"
            keys = jwt.PyJWKClient(endpoint, cache_keys=False, lifespan=300, timeout=5)
            select_key = lambda token: keys.get_signing_key_from_jwt(token).key
        self.select_key = select_key

    def authenticate(self, header):
        match = _TOKEN.fullmatch(header) if isinstance(header, str) and len(header) <= 16384 else None
        if match is None:
            raise Unauthorized("Authorization required")
        try:
            token = match[1]
            signing = jwt.get_unverified_header(token)
            kid = signing.get("kid")
            if (signing.get("alg") != "RS256" or not isinstance(kid, str)
                    or not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", kid)):
                raise ValueError("unsupported signing header")
            claims = jwt.decode(
                token, self.select_key(token), algorithms=["RS256"], audience=self.audience,
                issuer=self.issuer, options={"strict_aud": True,
                    "require": ["exp", "nbf", "iat", "iss", "aud", "ver", "tid", "oid", "azp", "scp"]},
            )
            scopes = claims["scp"]
            if (claims["ver"] != "2.0" or claims["tid"] != self.tenant
                    or not isinstance(claims["azp"], str) or claims["azp"] not in self.clients
                    or not isinstance(scopes, str) or self.scope not in scopes.split()
                    or claims.get("idtyp") == "app"):
                raise ValueError("wrong access token")
            return Principal(self.tenant, guid(claims["oid"]))
        except (jwt.PyJWTError, ValueError, TypeError, KeyError, OSError):
            raise Unauthorized("Authorization required") from None


def status_app(tokens, *, allowed, load):
    """Mount a read-only WSGI endpoint with server-owned entitlement and status lookups.

    allowed(principal, collection, source) must refresh the authoritative entitlement
    and fail closed. load(principal, collection, source) must use the trusted tenant.
    The token's groups, roles and all request headers besides Authorization are ignored.
    """
    def app(environ, start_response):
        status, result = "404 Not Found", {"error": "source_not_found"}
        headers = [("Content-Type", "application/json"), ("Cache-Control", "no-store")]
        route = _ROUTE.fullmatch(environ.get("PATH_INFO", ""))
        if environ.get("REQUEST_METHOD") == "GET" and route:
            try:
                principal = tokens.authenticate(environ.get("HTTP_AUTHORIZATION"))
            except Unauthorized:
                status, result = "401 Unauthorized", {"error": "unauthorized"}
                headers.append(("WWW-Authenticate", "Bearer"))
            else:
                collection, source = route.groups()
                if allowed(principal, collection, source) is True:
                    state = load(principal, collection, source)
                    if (isinstance(state, str) and state in _STATES
                            and allowed(principal, collection, source) is True):
                        status, result = "200 OK", {"source": source, "status": state}
        start_response(status, headers)
        return [json.dumps(result).encode("utf-8")]

    return app
