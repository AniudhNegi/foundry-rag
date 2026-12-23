"""Authenticate delegated Entra tokens and scope status, answers and previews."""

from contextlib import nullcontext
from dataclasses import dataclass, fields
import json
import re
from uuid import UUID

import jwt

from .providers.azure_blob import BlobError
from .azure_models import FoundryError
from .providers.azure_search import SearchError
from .contracts import JobState, Modality
from .catalog.cosmos_publication import CatalogError
from .document_flow import DocumentQuery
from .query.rerank import RerankUnavailable
from .operations import capture_query_trace

_TOKEN = re.compile(r"(?i:Bearer) ([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)")
_SOURCE = r"/v1/collections/([a-zA-Z0-9_-]{1,64})/sources/([a-zA-Z0-9_-]{1,128})/"
_ROUTE = re.compile(_SOURCE + "status")
_QUERY_ROUTE = re.compile(_SOURCE + r"(answer|citations/([0-9a-f]{64})(/media)?)")
_STATES = {state.value for state in JobState} | {"revoked"}
_MAX_BODY = 16_384
_JSON_HEADERS = (("Content-Type", "application/json"), ("Cache-Control", "no-store"),
                 ("X-Content-Type-Options", "nosniff"))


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
                try:
                    if allowed(principal, collection, source) is True:
                        state = load(principal, collection, source)
                        if (isinstance(state, str) and state in _STATES
                                and allowed(principal, collection, source) is True):
                            status, result = "200 OK", {"source": source, "status": state}
                except CatalogError:
                    status, result = "503 Service Unavailable", {"error": "source_unavailable"}
        start_response(status, headers)
        return [json.dumps(result).encode("utf-8")]

    return app


def _question(environ):
    size = environ.get("CONTENT_LENGTH", "")
    if not re.fullmatch(r"[1-9][0-9]{0,4}", size) or int(size) > _MAX_BODY:
        raise ValueError
    if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
        raise ValueError
    raw = environ["wsgi.input"].read(int(size))
    if len(raw) != int(size):
        raise ValueError
    pairs = json.loads(raw.decode("utf-8"), object_pairs_hook=tuple)
    if not isinstance(pairs, tuple) or len(pairs) != 1 or pairs[0][0] != "question":
        raise ValueError
    question = pairs[0][1]
    if not isinstance(question, str) or not question.strip() or len(question) > 2048:
        raise ValueError
    question.encode("utf-8")
    return question.strip()


def _citation_location(citation):
    locator = {f.name: value for f in fields(citation) if f.name != "source"
               and (value := getattr(citation, f.name)) is not None}
    return {"locator": locator, "version": citation.source.version}


def document_app(tokens, *, allowed, load_status, open_catalog, can_read, search, blob, models, reranker=None, trace_receipts=False, combined_version_authorize=None):
    """Serve status, answers and previews through one tenant-bound API.

    The host supplies fresh source and version entitlements. open_catalog
    resolves a trusted binding for (tenant, collection, source); it must
    return None for unregistered bindings and must not accept client URLs.
    can_read(principal, collection, source_version) checks the published ACL.
    By default source entitlement and version access are independent checks.
    A host adapter that itself performs BOTH fresh authoritative checks in
    one operation may supply combined_version_authorize; never cache either.
    This is a trusted composition choice, not a client request parameter.
    """
    if combined_version_authorize is not None and not callable(combined_version_authorize):
        raise ValueError("combined version authorizer must be callable")
    status_route = status_app(tokens, allowed=allowed, load=load_status)

    def app(environ, start_response):
        route = _QUERY_ROUTE.fullmatch(environ.get("PATH_INFO", ""))
        if route is None:
            return status_route(environ, start_response)
        collection, source, action, evidence_id, media = route.groups()

        def send(code, payload, extra=()):
            start_response(code, list(_JSON_HEADERS + extra))
            return [json.dumps(payload).encode("utf-8")]

        def missing():
            return send("404 Not Found", {"error": "source_not_found"})

        method = "POST" if action == "answer" else "GET"
        if environ.get("REQUEST_METHOD") != method:
            return send("405 Method Not Allowed", {"error": "method_not_allowed"}, (("Allow", method),))
        try:
            principal = tokens.authenticate(environ.get("HTTP_AUTHORIZATION"))
        except Unauthorized:
            return send("401 Unauthorized", {"error": "unauthorized"}, (("WWW-Authenticate", "Bearer"),))

        def entitled():
            return allowed(principal, collection, source) is True

        def read_version(version):
            if ((media and version.modality is not Modality.AUDIO)
                    or version.tenant_id != principal.tenant_id or version.source_id != source):
                return False
            if combined_version_authorize is not None:
                return combined_version_authorize(principal, collection, version) is True
            return entitled() and can_read(principal, collection, version) is True

        try:
            if not entitled():
                return missing()
            if method == "POST":
                try:
                    question = _question(environ)
                except (ValueError, RecursionError):
                    return send("400 Bad Request", {"error": "invalid_question"})
            catalog = open_catalog(principal.tenant_id, collection, source)
            if catalog is None or (catalog.tenant_id, catalog.source_id) != (principal.tenant_id, source):
                return missing()
            query = DocumentQuery(catalog, search, blob, models, read_version, reranker=reranker)
            if method == "POST":
                with capture_query_trace() if trace_receipts else nullcontext([]) as receipt:
                    answer = query.query(question)
                if not entitled():
                    return missing()
                base = f"/v1/collections/{collection}/sources/{source}/citations/"
                extra = ()
                if trace_receipts and len(receipt) == 1:
                    extra = (("X-Foundry-Query-Trace", receipt[0]),)
                return send("200 OK", {"abstained": answer.abstained, "claims": [
                    {"quote": claim.quote, "citation_url": base + claim.evidence_id,
                     **_citation_location(claim.citation)} for claim in answer.claims
                ]}, extra)
            preview = query.resolve(evidence_id)
            if preview is None or not read_version(preview.citation.source):
                return missing()
            if preview.citation.source.modality is Modality.AUDIO:
                from .extractors.audio_ingestion import MAX_AUDIO_PREVIEW_BYTES, pcm
                try:
                    pcm(preview.content, limit=MAX_AUDIO_PREVIEW_BYTES)
                except ValueError:
                    return send("503 Service Unavailable", {"error": "audio_unavailable"})
                if media:
                    start_response("200 OK", [("Content-Type", "audio/wav"), ("Cache-Control", "no-store"),
                                               ("X-Content-Type-Options", "nosniff"),
                                               ("Content-Length", str(len(preview.content)))])
                    return [preview.content]
                return send("200 OK", {**_citation_location(preview.citation),
                                       "media_url": f"/v1/collections/{collection}/sources/{source}/citations/{evidence_id}/media"})
            return send("200 OK", {**_citation_location(preview.citation),
                                   "text": preview.content.decode("utf-8")})
        except RerankUnavailable:
            return send("503 Service Unavailable", {"error": "rerank_unavailable"})
        except (BlobError, CatalogError, FoundryError, SearchError, UnicodeDecodeError):
            return send("503 Service Unavailable", {"error": "source_unavailable"})

    return app
