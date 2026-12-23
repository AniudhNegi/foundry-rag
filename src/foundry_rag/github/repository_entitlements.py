"""Server-owned repository grants and durable, fail-closed disconnect controls."""

from ..contracts import digest, require_text
from ..catalog.cosmos_publication import CatalogError
from .github_app import GitHubDenied, positive_id

_SCOPE = ('app_id', 'installation', 'account', 'tenant', 'collection', 'policy', 'epoch')
_REPO = (*_SCOPE, 'repository', 'branch')


def _scope(row, repository=False):
    fields = _REPO if repository else _SCOPE
    result = {field: row[field] for field in fields}
    for field in ('app_id', 'installation', 'account', 'epoch') + (('repository',) if repository else ()):
        positive_id(result[field])
    for field in ('tenant', 'collection', 'policy') + (('branch',) if repository else ()):
        require_text(result[field], field)
    return result


def pin_scope(pin):
    from .github_snapshot import SnapshotPin
    if not isinstance(pin, SnapshotPin):
        raise ValueError('expected an immutable GitHub pin')
    return dict(app_id=pin.app, installation=pin.installation, account=pin.account,
                repository=pin.repository, tenant=pin.tenant, collection=pin.collection,
                policy=pin.policy, epoch=pin.epoch, branch=pin.branch)


def source_for(row):
    return digest('github-source-v1', row['app_id'], row['installation'], row['repository'],
                  row['account'], row['tenant'], row['collection'], row['policy'], row['branch'])


def _record(kind, scope, **fields):
    identifier = digest(kind, sorted(scope.items()), sorted(fields.items()))
    return {**scope, **fields, 'id': identifier, 'sourceKey': identifier, 'kind': kind}


def grant_record(pin, subject):
    """Create a server-owned, exact-repository grant for a verified Entra object ID."""
    require_text(subject, 'principal')
    record = _record('github_reader', pin_scope(pin), subject=subject)
    record['enabled'] = True
    return record


def _block(scope, repository=False):
    return _record('github_repo_block' if repository else 'github_install_block', _scope(scope, repository))


def _blocked(access, expected):
    present = access._read(expected['id'])
    if present is None:
        return False
    if any(present.get(k) != v for k, v in expected.items()):
        raise CatalogError('GitHub control record is inconsistent')
    return True


def enforce_controls(access, row, *, repository=False):
    if _blocked(access, _block(row)) or (repository and _blocked(access, _block(row, True))):
        raise GitHubDenied('repository enrollment has been disconnected')


class RepositoryEntitlements:
    def __init__(self, access):
        self.access = access

    def _current(self, row):
        from .github_webhook import InstallationMap
        expected = _scope(row, True)
        current = InstallationMap(self.access, expected['app_id']).load(
            expected['installation'], expected['repository'])
        if any(current.get(k) != v for k, v in expected.items()):
            raise GitHubDenied('repository enrollment no longer matches')
        return expected

    def reader(self, principal, row):
        try:
            expected = self._current(row)
            if principal.tenant_id != expected['tenant']:
                return False
            require_text(principal.object_id, 'principal')
            exact = _record('github_reader', expected, subject=principal.object_id)
            grant = self.access._read(exact['id'])
            return bool(grant and grant.get('enabled') is True
                        and all(grant.get(k) == v for k, v in exact.items()))
        except (GitHubDenied, KeyError, TypeError, ValueError):
            return False

    def _write_block(self, expected):
        from ..blob_ingress import CosmosIngressStore
        row = CosmosIngressStore(self.access).create('sources', expected)
        if any(row.get(k) != v for k, v in expected.items()):
            raise CatalogError('repository access fence was not confirmed')

    def disconnect(self, principal, pin):
        row = pin_scope(pin)
        if (principal.tenant_id != row['tenant']
                or not self.access.can_replay(principal, row['collection'], row['policy'])):
            raise GitHubDenied('operator required for repository disconnect')
        wanted = _block(row, True)
        if not _blocked(self.access, wanted):
            self._current(row)
            if not self.access.can_replay(principal, row['collection'], row['policy']):
                raise GitHubDenied('operator access has changed')
            self._write_block(wanted)
        # The tombstone is authoritative even if the publication pointer retry is interrupted.
        catalog = self.access.open_catalog(row['tenant'], row['collection'], pin.source_id)
        if catalog is not None and not catalog.is_revoked():
            if not catalog.revoke(catalog.revision()) and not catalog.is_revoked():
                raise CatalogError('repository fence is active; publication retirement needs retry')

    def lifecycle(self, outbox, key):
        """Consume only an already authenticated T26 control row; events never restore access."""
        from .github_webhook import GitHubOutbox
        row = GitHubOutbox.validate(outbox.read(key))
        if row['id'] != key:
            raise GitHubDenied('lifecycle identity mismatch')
        action = (row['event'], row['action'])
        if row['phase'] == 'canceled' or action not in {
            ('installation', 'deleted'), ('installation', 'suspend'),
            ('installation', 'new_permissions_accepted'), ('installation_repositories', 'removed'),
        }:
            return False
        expected = _scope(row)
        # Installation-repositories deliveries intentionally omit removed repo lists in
        # durable T26 jobs. Quarantine that installation epoch, never grant blindly.
        self._write_block(_block(expected))
        return True
