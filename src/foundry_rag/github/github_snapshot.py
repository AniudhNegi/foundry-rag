"""Authorize GitHub repository snapshots and fetch only immutable commits."""

from dataclasses import dataclass
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request

from ..catalog.cosmos_scope import access_database
from ..contracts import digest, require_text
from .github_app import GitHubDenied, GitHubUnavailable, github_opener, positive_id
from .github_webhook import branch_name

_SHA = re.compile(r'[a-f0-9]{40}')
_COMPONENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}')
MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024


def commit_sha(value):
    if not isinstance(value, str) or not _SHA.fullmatch(value) or value == '0' * 40:
        raise ValueError('expected an immutable Git commit SHA')
    return value


@dataclass(frozen=True)
class SnapshotPin:
    app: int
    installation: int
    repository: int
    account: int
    tenant: str
    collection: str
    policy: str
    epoch: int
    branch: str
    commit: str

    def __post_init__(self):
        for value in (self.app, self.installation, self.repository, self.account, self.epoch):
            positive_id(value)
        require_text(self.tenant, 'tenant')
        require_text(self.policy, 'policy')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', self.collection):
            raise ValueError('invalid snapshot collection')
        branch_name(self.branch)
        commit_sha(self.commit)

    @property
    def source_id(self):
        return digest('github-source-v1', self.app, self.installation, self.repository,
                      self.account, self.tenant, self.collection, self.policy, self.branch)

    @property
    def key(self):
        return digest('github-snapshot-v1', self.app, self.installation, self.repository,
                      self.account, self.tenant, self.collection, self.policy, self.epoch,
                      self.branch, self.commit)


def download_archive(repository_slug, commit, token, *, opener=None):
    """Follow exactly one expected codeload redirect without forwarding the installation token."""
    commit_sha(commit)
    owner, sep, repo = repository_slug.partition('/')
    if not sep or not _COMPONENT.fullmatch(owner) or not _COMPONENT.fullmatch(repo):
        raise ValueError('invalid verified GitHub repository name')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~-]{1,4096}', token):
        raise ValueError('invalid installation credential')
    path = f'/{owner}/{repo}'
    start = Request(f'https://api.github.com/repos{path}/tarball/{commit}', headers={
        'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2026-03-10', 'User-Agent': 'foundry-rag-snapshot',
    })
    try:
        opener = github_opener() if opener is None else opener
        try:
            with opener.open(start, timeout=8):
                raise ValueError('expected GitHub archive redirect')
        except HTTPError as exc:
            location = exc.headers.get('Location') if exc.code == 302 else None
            exc.close()
        if not location:
            raise ValueError('expected GitHub archive location')
        destination = urlsplit(location)
        if (destination.scheme != 'https' or destination.netloc != 'codeload.github.com'
                or destination.fragment or destination.path.lower() not in {
                    f'{path}/legacy.tar.gz/{commit}'.lower(), f'{path}/tar.gz/{commit}'.lower()}):
            raise ValueError('unexpected archive destination')
        with opener.open(Request(location, headers={'User-Agent': 'foundry-rag-snapshot'}), timeout=15) as response:
            stated = response.headers.get('Content-Length')
            if (response.status != 200 or (stated is not None and (
                    not stated.isdecimal() or not 3 <= int(stated) <= MAX_SNAPSHOT_BYTES))):
                raise ValueError('invalid archive response')
            data = response.read(MAX_SNAPSHOT_BYTES + 1)
        if not data.startswith(b'\x1f\x8b') or not 3 <= len(data) <= MAX_SNAPSHOT_BYTES:
            raise ValueError('invalid archive bytes')
        if stated is not None and len(data) != int(stated):
            raise ValueError('incomplete archive response')
        return data
    except (ValueError, OSError, URLError):
        raise GitHubUnavailable('GitHub snapshot download unavailable') from None


class SnapshotSource:
    """Separate an authorized head observation from fetching a previously pinned SHA."""

    def __init__(self, app, mappings, *, archive=download_archive):
        self.app, self.mappings, self.archive = app, mappings, archive

    def _selected(self, installation, repository, tenant, collection, policy, branch):
        selected = self.mappings.load(installation, repository)
        if (selected['tenant'], selected['collection'], selected['policy'], selected['branch']) != (
                tenant, collection, policy, branch_name(branch)):
            raise GitHubDenied('snapshot scope is not selected')
        return selected

    def _repo(self, installation, repository, account):
        token = self.app.installation_token(installation, repository, account)
        info = self.app._request('GET', f'/repositories/{repository}', token)
        try:
            owner, source = info['owner']['login'], info['name']
            if (type(info['id']) is not int or info['id'] != repository
                    or type(info['owner']['id']) is not int or info['owner']['id'] != account
                    or not _COMPONENT.fullmatch(owner) or not _COMPONENT.fullmatch(source)
                    or info['full_name'] != f'{owner}/{source}'):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise GitHubDenied('repository does not match approved installation') from None
        return f'{owner}/{source}', token

    def selection(self, installation, repository, tenant, collection, policy, branch):
        return self._selected(installation, repository, tenant, collection, policy, branch)

    def resolve(self, installation, repository, tenant, collection, policy, branch):
        selected = self._selected(installation, repository, tenant, collection, policy, branch)
        slug, token = self._repo(installation, repository, selected['account'])
        ref = self.app._request('GET', f'/repos/{slug}/git/ref/heads/{quote(branch, safe="/")}', token)
        try:
            if ref['ref'] != f'refs/heads/{branch}' or ref['object']['type'] != 'commit':
                raise ValueError
            commit = commit_sha(ref['object']['sha'])
        except (KeyError, TypeError, ValueError):
            raise GitHubUnavailable('GitHub branch head could not be verified') from None
        pin = SnapshotPin(self.app.app_id, installation, repository, selected['account'],
                          tenant, collection, policy, selected['epoch'], branch, commit)
        self.check(pin)
        return pin

    def check(self, pin):
        if not isinstance(pin, SnapshotPin) or pin.app != self.app.app_id:
            raise GitHubDenied('snapshot app mismatch')
        current = self._selected(pin.installation, pin.repository, pin.tenant, pin.collection, pin.policy, pin.branch)
        if (current['account'], current['epoch']) != (pin.account, pin.epoch):
            raise GitHubDenied('snapshot enrollment has changed')

    def fetch(self, pin):
        self.check(pin)
        slug, token = self._repo(pin.installation, pin.repository, pin.account)
        data = self.archive(slug, pin.commit, token)
        self.check(pin)
        return data


@dataclass(frozen=True)
class SnapshotArtifact:
    container: str
    name: str
    version: str
    etag: str
    sha256: str
    size: int


class SnapshotBlobStore:
    """Stage only opaque bounded archive bytes. Never extract or execute repository content."""

    def __init__(self, endpoint, get_token, *, put=None, get=None):
        from ..providers.azure_blob import _ENDPOINT, _get
        from ..providers.azure_blob_writer import _put
        if not isinstance(endpoint, str) or not _ENDPOINT.fullmatch(endpoint):
            raise ValueError('expected an Azure Blob HTTPS endpoint')
        self.endpoint, self.get_token = endpoint.rstrip('/'), get_token
        self.put, self.get = put or _put, get or _get

    def save(self, pin, data):
        from base64 import b64encode
        from hashlib import md5, sha256
        from ..providers.azure_blob import _ETAG, _VERSION, BlobError, _headers
        if (not isinstance(pin, SnapshotPin) or not isinstance(data, bytes)
                or not 3 <= len(data) <= MAX_SNAPSHOT_BYTES or not data.startswith(b'\x1f\x8b')):
            raise ValueError('expected a pinned bounded gzip archive')
        checksum = b64encode(md5(data, usedforsecurity=False).digest()).decode('ascii')
        name = f'github/{pin.key}/{pin.commit}.tar.gz'
        url = f'{self.endpoint}/snapshots/{name}'
        common = _headers(self.get_token)
        status, headers = self.put(url, {
            **common, 'If-None-Match': '*', 'x-ms-blob-type': 'BlockBlob',
            'Content-Type': 'application/gzip', 'Content-Length': str(len(data)),
            'Content-MD5': checksum,
        }, data)
        duplicate = status in (409, 412)
        if duplicate:
            status, headers, previous = self.get(url, common, len(data))
            if status != 200 or previous != data:
                raise BlobError('Existing snapshot does not match the pinned archive')
        elif status != 201:
            raise BlobError('Snapshot write was not acknowledged')
        lower = {k.lower(): v for k, v in (headers or {}).items()}
        version, etag = lower.get('x-ms-version-id', ''), lower.get('etag', '')
        if (not _VERSION.fullmatch(version) or not _ETAG.fullmatch(etag)
                or (not duplicate and lower.get('content-md5') != checksum)):
            raise BlobError('Snapshot write did not confirm checksum and version')
        return SnapshotArtifact('snapshots', name, version, etag, sha256(data).hexdigest(), len(data))


    def read_pinned(self, pin, artifact):
        """Verify exact private Blob version, conditional ETag, size and content digest."""
        from hashlib import sha256
        from urllib.parse import quote
        from ..providers.azure_blob import BlobError, _headers
        CosmosSnapshotCatalog._validate_artifact(pin, artifact)
        url = (f'{self.endpoint}/{artifact.container}/{artifact.name}'
               f'?versionid={quote(artifact.version, safe="")}')
        status, headers, data = self.get(url, {**_headers(self.get_token), 'If-Match': artifact.etag}, artifact.size)
        observed = {key.lower(): value for key, value in (headers or {}).items()}
        if (status != 200 or observed.get('etag') != artifact.etag
                or observed.get('x-ms-version-id') != artifact.version
                or not isinstance(data, bytes) or len(data) != artifact.size
                or sha256(data).hexdigest() != artifact.sha256):
            raise BlobError('Snapshot read did not match its pinned version')
        return data


class SnapshotWorkflow:
    """Application-facing control and worker boundary; the catalog owns statuses."""

    def __init__(self, access, source, catalog, artifacts):
        self.access, self.source, self.catalog, self.artifacts = access, source, catalog, artifacts

    def connect(self, principal, collection, policy, installation, repository, branch):
        require_text(policy, 'snapshot policy')
        if not self.access.can_upload(principal, collection, policy):
            raise GitHubDenied('snapshot connection is not authorized')
        selected = self.source.selection(installation, repository, principal.tenant_id, collection, policy, branch)
        if not self.access.can_read_github(principal, selected):
            raise GitHubDenied('repository entitlement required for snapshot')
        pin = self.source.resolve(installation, repository, principal.tenant_id, collection, policy, branch)
        from .repository_entitlements import pin_scope
        if (not self.access.can_upload(principal, collection, policy)
                or not self.access.can_read_github(principal, pin_scope(pin))):
            raise GitHubDenied('snapshot connection is no longer authorized')
        self.catalog.reserve(pin)
        return pin

    def accept_push(self, raw_message, outbox, *, handle_control=None):
        """Translate an opaque T26 broker message using its authoritative catalog job."""
        import json
        from .github_webhook import GitHubOutbox, _object
        if not isinstance(raw_message, bytes) or not 2 <= len(raw_message) <= 1024:
            raise GitHubDenied('invalid snapshot broker message')
        try:
            envelope = json.loads(raw_message, object_pairs_hook=_object)
            if (not isinstance(envelope, dict) or set(envelope) != {'source_key', 'job_id'}
                    or envelope['source_key'] != envelope['job_id']
                    or not isinstance(envelope['job_id'], str)
                    or not re.fullmatch(r'[a-f0-9]{64}', envelope['job_id'])):
                raise ValueError
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise GitHubDenied('invalid snapshot broker message') from None
        row = GitHubOutbox.validate(outbox.read(envelope['job_id']))
        if row['id'] != envelope['job_id']:
            raise GitHubDenied('snapshot broker job does not match')
        if row['phase'] == 'canceled':
            return None
        if row['event'] != 'push':
            if handle_control is not None:
                handle_control(outbox, row['id'])
            return None
        if row['action'] != 'sync':
            return None
        pin = SnapshotPin(row['app_id'], row['installation'], row['repository'], row['account'],
                          row['tenant'], row['collection'], row['policy'], row['epoch'],
                          row['branch'], row['commit'])
        try:
            self.source.check(pin)
        except GitHubDenied:
            return None  # A revoked or replaced enrollment cannot queue another snapshot.
        self.catalog.reserve(pin)
        return pin

    def process(self, key):
        pin = self.catalog.load_pin(key)
        if not isinstance(pin, SnapshotPin) or pin.key != key:
            raise GitHubDenied('snapshot job identity does not match')
        try:
            self.source.check(pin)
            existing = self.catalog.staged_artifact(pin)
            if existing is not None:
                return existing
            data = self.source.fetch(pin)
            self.source.check(pin)
            artifact = self.artifacts.save(pin, data)
            self.source.check(pin)
            self.catalog.mark_staged(pin, artifact)
            # Do not mark searchable until a downstream publisher verifies indexing.
            return artifact
        except GitHubDenied:
            self.catalog.cancel(pin)
            return None



class CosmosSnapshotCatalog:
    """Create a durable, immutable pin and conditionally attach the staged artifact."""

    def __init__(self, access):
        from ..blob_ingress import CosmosIngressStore
        self.access, self.store = access, CosmosIngressStore(access)

    @staticmethod
    def _row(pin):
        from dataclasses import asdict
        return {'id': pin.key, 'sourceKey': pin.key, 'kind': 't27_snapshot',
                'pin': asdict(pin), 'phase': 'queued', 'ttl': -1}

    def _parse(self, row, key):
        from ..catalog.cosmos_publication import CatalogError, _ETAG
        try:
            pin = SnapshotPin(**row['pin'])
            if (pin.key != key or row['id'] != key or row['sourceKey'] != key
                    or row['kind'] != 't27_snapshot' or row['ttl'] != -1
                    or row['phase'] not in ('queued', 'staged', 'canceled')
                    or not isinstance(row['_etag'], str) or not _ETAG.fullmatch(row['_etag'])):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise CatalogError('Snapshot pin record is unavailable or invalid') from None
        return pin

    def reserve(self, pin):
        from ..catalog.cosmos_publication import CatalogError
        row = self.store.create('jobs', self._row(pin))
        if self._parse(row, pin.key) != pin:
            raise CatalogError('Stored snapshot pin differs from reservation')

    def _read(self, key):
        if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{64}', key):
            raise ValueError('invalid snapshot key')
        return self.store.lookup_job(key, key)

    def load_pin(self, key):
        return self._parse(self._read(key), key)

    def status(self, key):
        row = self._read(key)
        return (self._parse(row, key), row['phase']) if row is not None else None

    @staticmethod
    def _validate_artifact(pin, artifact):
        from ..catalog.cosmos_publication import _ETAG
        from ..providers.azure_blob import _VERSION
        if (not isinstance(artifact, SnapshotArtifact) or artifact.container != 'snapshots'
                or artifact.name != f'github/{pin.key}/{pin.commit}.tar.gz'
                or not _VERSION.fullmatch(artifact.version) or not _ETAG.fullmatch(artifact.etag)
                or not re.fullmatch(r'[a-f0-9]{64}', artifact.sha256)
                or type(artifact.size) is not int or not 3 <= artifact.size <= MAX_SNAPSHOT_BYTES):
            raise ValueError('invalid snapshot artifact pin')
        return artifact

    def staged_artifact(self, pin):
        from ..catalog.cosmos_publication import CatalogError
        row = self._read(pin.key)
        if self._parse(row, pin.key) != pin:
            raise CatalogError('Snapshot pin changed')
        if row['phase'] == 'canceled':
            raise GitHubDenied('snapshot job is canceled')
        if row['phase'] == 'staged':
            try:
                return self._validate_artifact(pin, SnapshotArtifact(**row['artifact']))
            except (KeyError, TypeError, ValueError):
                raise CatalogError('Snapshot artifact metadata is invalid') from None
        return None

    def cancel(self, pin):
        self._transition(pin, 'canceled')

    def mark_staged(self, pin, artifact):
        from dataclasses import asdict
        self._transition(pin, 'staged', asdict(self._validate_artifact(pin, artifact)))

    def _transition(self, pin, phase, details=None):
        import json
        from ..catalog.cosmos_publication import CatalogError, cosmos_headers
        url = self.access.endpoint + f'/dbs/{access_database(self.access)}/colls/jobs/docs/' + pin.key
        for _ in range(3):
            row = self._read(pin.key)
            if self._parse(row, pin.key) != pin:
                raise CatalogError('Snapshot pin changed')
            if row['phase'] == phase:
                if row.get('artifact') != details:
                    raise CatalogError('Snapshot attachment conflicts with stored version')
                return
            if phase == 'staged' and row['phase'] == 'canceled':
                raise GitHubDenied('snapshot job is canceled')
            payload = {**self._row(pin), 'phase': phase}
            if details is not None:
                payload['artifact'] = details
            headers = cosmos_headers(self.access.get_token, pin.key, strong=False)
            headers.update({'If-Match': row['_etag'], 'Content-Type': 'application/json'})
            status, saved = self.access.request('PUT', url, headers, json.dumps(payload).encode())
            if status == 412:
                continue
            if (status != 200 or self._parse(saved, pin.key) != pin
                    or saved['phase'] != phase or saved.get('artifact') != details):
                raise CatalogError('Snapshot staging was not acknowledged')
            return
        raise CatalogError('Snapshot staging encountered concurrent changes')


def snapshot_status(head, searchable_commit):
    """The active index version must come from the publication catalog, not an observed head."""
    if not isinstance(head, SnapshotPin):
        raise ValueError('expected an authorized snapshot head')
    if searchable_commit is not None:
        commit_sha(searchable_commit)
    return {'head_sha': head.commit, 'searchable_sha': searchable_commit}


def workflow_from_settings(settings, identity, *, clock=None):
    """Compose default-off adapters; callers own the managed-identity lifetime."""
    from .github_app import GitHubApp, VaultSecrets
    from .github_webhook import InstallationMap
    from ..catalog.source_access import CosmosSourceAccess
    from ..catalog.cosmos_scope import PRIMARY, database_from_settings
    if database_from_settings(settings) != PRIMARY:
        raise ValueError('GitHub snapshots must not target recovery database')
    if settings.get('FOUNDRY_T27_SNAPSHOTS') != '1':
        raise ValueError('GitHub snapshots are disabled')

    def token(resource):
        return lambda: identity.get_token(resource + '/.default').token

    access = CosmosSourceAccess(settings['FOUNDRY_COSMOS_ENDPOINT'], token('https://cosmos.azure.com'))
    vault = VaultSecrets(token('https://vault.azure.net'))
    app = GitHubApp(int(settings['FOUNDRY_GITHUB_APP_ID']), vault,
                    settings['FOUNDRY_GITHUB_APP_PEM_REF'], **({'clock': clock} if clock is not None else {}))
    source = SnapshotSource(app, InstallationMap(access, app.app_id))
    artifacts = SnapshotBlobStore(settings['FOUNDRY_BLOB_ENDPOINT'], token('https://storage.azure.com'))
    return SnapshotWorkflow(access, source, CosmosSnapshotCatalog(access), artifacts)
