"""Create version-pinned derived previews using a worker's Entra identity."""

import base64
import hashlib
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .azure_blob import MAX_PREVIEW_BYTES, BlobError, BlobSlice, _CONTAINER, _ENDPOINT, _get, _headers
from .azure_models import _NoRedirect
from .contracts import Citation, SourceState
from .provider_retry import retry_after_seconds


def _put(url, headers, data):
    request = Request(url, data=data, headers=headers, method="PUT")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            return response.status, response.headers
    except HTTPError as error:
        status = error.code
        retry_after = retry_after_seconds(error.headers)
        error.close()
        if status in (409, 412):
            return status, {}
        raise BlobError(f"Blob write returned HTTP {status}", status=status, retry_after=retry_after) from None
    except (URLError, TimeoutError, OSError):
        raise BlobError("Blob write could not complete", transient=True) from None


class AzureBlobWriter:
    """Write only to a trusted derived container and never replace an existing blob."""

    def __init__(self, endpoint, derived_container, get_token, *, put=_put, get=_get):
        if not isinstance(endpoint, str) or not _ENDPOINT.fullmatch(endpoint):
            raise ValueError("expected an Azure Blob HTTPS endpoint")
        if not isinstance(derived_container, str) or not _CONTAINER.fullmatch(derived_container):
            raise ValueError("expected a valid derived Blob container")
        self.endpoint = endpoint.rstrip("/")
        self.container = derived_container
        self.get_token = get_token
        self.put = put
        self.get = get

    def save(self, citation, data):
        """Stage a complete bounded artifact; keep its locator in a trusted catalog."""
        if not isinstance(citation, Citation) or citation.source.state is not SourceState.STAGED:
            raise ValueError("preview writes require a staged citation")
        if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_PREVIEW_BYTES:
            raise ValueError("preview must be nonempty bytes within the preview limit")
        name = f"previews/{citation.source.key}/{citation.key}/{hashlib.sha256(data).hexdigest()}"
        url = f"{self.endpoint}/{self.container}/{name}"
        common = _headers(self.get_token)
        # MD5 verifies transport integrity. SHA-256 names the artifact.
        checksum = base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode("ascii")
        status, headers = self.put(url, {
            **common, "x-ms-blob-type": "BlockBlob", "If-None-Match": "*",
            "Content-Type": "application/octet-stream", "Content-Length": str(len(data)),
            "Content-MD5": checksum,
        }, data)
        replay = status in (409, 412)
        if replay:
            # Retry after a duplicate or an ambiguous prior write. Only an exact byte match
            # with a returned version ID is eligible; never retry as an unconditional write.
            status, headers, existing = self.get(url, common, len(data))
            if status != 200 or not isinstance(existing, bytes) or existing != data:
                raise BlobError("Existing Blob does not match the staged preview")
        elif status != 201:
            raise BlobError("Blob write was not acknowledged")
        if headers is None:
            raise BlobError("Blob write did not return version metadata")
        headers = {key.lower(): value for key, value in headers.items()}
        if not replay and headers.get("content-md5") != checksum:
            raise BlobError("Blob did not confirm the uploaded checksum")
        try:
            return BlobSlice(citation.key, self.container, name, headers.get("x-ms-version-id"),
                             headers.get("etag"), 0, len(data))
        except ValueError:
            raise BlobError("Blob did not return a valid version and ETag") from None
