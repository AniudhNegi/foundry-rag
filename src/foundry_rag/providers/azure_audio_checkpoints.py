"""Create-only, version-pinned private Blob store for timed media evidence."""

from hashlib import sha256
import re

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError

from .azure_blob import BlobError, _ETAG, _VERSION

_MAX = 128 * 1024


class _AzureMediaCheckpoints:
    def __init__(self, blobs):
        self.blobs = blobs

    def _client(self, key, version=None):
        if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{64}', key):
            raise ValueError('invalid media checkpoint key')
        return self.blobs.get_blob_client('derived', self.directory + key, version_id=version)

    def load(self, key):
        try:
            props = self._client(key).get_blob_properties(timeout=15)
        except ResourceNotFoundError:
            return None
        try:
            version, etag, size = props.version_id, props.etag, props.size
            checksum = props.metadata['sha256']
            if (not _VERSION.fullmatch(version) or not _ETAG.fullmatch(etag) or type(size) is not int
                    or not 1 <= size <= _MAX or not re.fullmatch(r'[a-f0-9]{64}', checksum)):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError):
            raise BlobError('invalid pinned media checkpoint metadata') from None
        response = self._client(key, version).download_blob(
            offset=0, length=size + 1, timeout=15, max_concurrency=1,
            etag=etag, match_condition=MatchConditions.IfNotModified)
        data = response.readall()
        if (getattr(response.properties, 'etag', None) != etag
                or getattr(response.properties, 'version_id', None) != version
                or not isinstance(data, bytes) or len(data) != size or sha256(data).hexdigest() != checksum):
            raise BlobError('media checkpoint did not match its pinned version')
        return data

    def save(self, key, data):
        if not isinstance(data, bytes) or not 1 <= len(data) <= _MAX:
            raise ValueError('invalid media checkpoint')
        try:
            answer = self._client(key).upload_blob(data, timeout=15, overwrite=False,
                                                  metadata={'sha256': sha256(data).hexdigest()})
        except (ResourceExistsError, ResourceModifiedError):
            # An acknowledged winner may differ linguistically but its original segment is
            # validated by the caller. Always use that immutable result, not uncommitted text.
            existing = self.load(key)
            if existing is None:
                raise BlobError('media checkpoint conflict has no stable version') from None
            return existing
        try:
            if not _VERSION.fullmatch(answer['version_id']) or not _ETAG.fullmatch(answer['etag']):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise BlobError('media checkpoint did not acknowledge version and ETag') from None
        return data


class AzureAudioCheckpoints(_AzureMediaCheckpoints):
    directory = 'audio-checkpoints/'


class AzureVideoCheckpoints(_AzureMediaCheckpoints):
    directory = 'video-checkpoints/'


class AzureImageCheckpoints(_AzureMediaCheckpoints):
    directory = 'image-checkpoints/'
