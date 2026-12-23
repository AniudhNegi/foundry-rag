"""Read Entra-authorized, version-pinned Blob bytes for citation previews."""

from dataclasses import dataclass
from email.utils import formatdate
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, build_opener

from .provider_retry import retry_after_seconds
from ..query.answering import preview
from ..azure_models import _NoRedirect
from ..contracts import Citation

_ENDPOINT = re.compile(r"https://[a-z0-9]{3,24}\.blob\.core\.windows\.net/?")
_CONTAINER = re.compile(r"[a-z0-9](?:[a-z0-9]|-(?!-)){1,61}[a-z0-9]")
_ID = re.compile(r"[a-f0-9]{64}")
_VERSION = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]{8,20}Z")
_ETAG = re.compile(r'"[A-Za-z0-9._-]{1,128}"')
_RANGE = re.compile(r"bytes (\d{1,20})-(\d{1,20})/(\d{1,20})")
_API = "2023-11-03"
MAX_PREVIEW_BYTES = 65536
MAX_AUDIO_PREVIEW_BYTES = 384044



class BlobError(RuntimeError):
    """A redacted storage failure."""

    def __init__(self, message, *, status=None, retry_after=0, transient=False):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.transient = transient


def _headers(get_token):
    try:
        token = get_token()
    except Exception:
        raise BlobError("Could not acquire an Entra token for Blob") from None
    if (not isinstance(token, str) or not token or not token.isascii()
            or any(ord(ch) < 33 or ord(ch) == 127 for ch in token)):
        raise BlobError("Blob Entra token is missing or invalid")
    return {"Authorization": "Bearer " + token, "x-ms-version": _API,
            "x-ms-date": formatdate(usegmt=True)}


def _get(url, headers, size):
    request = Request(url, headers=headers, method="GET")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            return response.status, response.headers, response.read(size + 1)
    except HTTPError as error:
        retry_after = retry_after_seconds(error.headers)
        error.close()
        raise BlobError(f"Blob read returned HTTP {error.code}", status=error.code, retry_after=retry_after) from None
    except (URLError, TimeoutError, OSError):
        raise BlobError("Blob read could not complete", transient=True) from None


@dataclass(frozen=True)
class BlobSlice:
    """A trusted server-side byte range in an immutable preview artifact."""

    citation_key: str
    container: str
    name: str
    version_id: str
    etag: str
    offset: int
    length: int

    def __post_init__(self):
        if not isinstance(self.citation_key, str) or not _ID.fullmatch(self.citation_key):
            raise ValueError("invalid citation key")
        if not isinstance(self.container, str) or not _CONTAINER.fullmatch(self.container):
            raise ValueError("invalid Blob container")
        if (not isinstance(self.name, str) or not 1 <= len(self.name) <= 1024
                or any(part in ("", ".", "..") for part in self.name.split("/"))
                or any(ord(ch) < 32 or ord(ch) == 127 or ch == "\\" for ch in self.name)):
            raise ValueError("invalid Blob object name")
        if not isinstance(self.version_id, str) or not _VERSION.fullmatch(self.version_id):
            raise ValueError("Azure Blob version ID is required")
        if not isinstance(self.etag, str) or not _ETAG.fullmatch(self.etag):
            raise ValueError("a strong Blob ETag is required")
        limit = MAX_AUDIO_PREVIEW_BYTES if self.name.startswith("audio-previews/") else MAX_PREVIEW_BYTES
        if (type(self.offset) is not int or type(self.length) is not int
                or self.offset < 0 or not 1 <= self.length <= limit
                or self.offset + self.length > 2 ** 63):
            raise ValueError("invalid Blob preview range")


class AzureBlob:
    def __init__(self, endpoint, allowed_containers, get_token, *, get=_get):
        if not isinstance(endpoint, str) or not _ENDPOINT.fullmatch(endpoint):
            raise ValueError("expected an Azure Blob HTTPS endpoint")
        if (not isinstance(allowed_containers, frozenset) or not allowed_containers
                or any(not isinstance(name, str) or not _CONTAINER.fullmatch(name)
                       for name in allowed_containers)):
            raise ValueError("expected a nonempty fixed allowlist of Blob containers")
        self.endpoint = endpoint.rstrip("/")
        self.allowed_containers = allowed_containers
        self.get_token = get_token
        self.get = get

    def read(self, target):
        if not isinstance(target, BlobSlice) or target.container not in self.allowed_containers:
            raise BlobError("Blob container is not available to this reader")
        end = target.offset + target.length - 1
        encoded_name = quote(target.name, safe="/")
        query = urlencode({"versionid": target.version_id})
        url = f"{self.endpoint}/{target.container}/{encoded_name}?{query}"
        status, headers, data = self.get(url, {
            **_headers(self.get_token),
            "x-ms-range": f"bytes={target.offset}-{end}", "If-Match": target.etag,
        }, target.length)
        # urllib headers are case-insensitive, but injected transports may use a dict.
        headers = {key.lower(): value for key, value in headers.items()}
        byte_range = _RANGE.fullmatch(headers.get("content-range", ""))
        if (status != 206 or byte_range is None or
                tuple(map(int, byte_range.groups()[:2])) != (target.offset, end)
                or int(byte_range[3]) <= end or headers.get("etag") != target.etag
                or headers.get("x-ms-version-id", target.version_id) != target.version_id
                or not isinstance(data, bytes) or len(data) != target.length):
            raise BlobError("Blob response did not match the pinned preview range")
        return data


def resolve_blob_preview(evidence_id, *, authorize, find_metadata, lookup_blob, blob):
    """Fetch only a server-mapped preview artifact and recheck access afterward."""

    def read(citation):
        target = lookup_blob(citation)
        if not isinstance(citation, Citation) or not isinstance(target, BlobSlice):
            return None
        if target.citation_key != citation.key:
            return None
        return blob.read(target)

    return preview(evidence_id, authorize=authorize, find_metadata=find_metadata, read_preview=read)
