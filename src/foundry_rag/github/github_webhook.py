"""Authenticate raw GitHub deliveries and durably reserve one scoped outbox job."""

import hashlib
import hmac
from itertools import islice
import json
import re
from uuid import UUID

from ..catalog.cosmos_scope import access_database
from ..contracts import digest, require_text
from ..catalog.cosmos_publication import CatalogError, cosmos_headers, _ETAG
from .github_app import GitHubDenied, positive_id

MAX_BODY = 1024 * 1024
_SHA = re.compile(r'[a-f0-9]{40}')
_PHASES = {'pending', 'sent', 'canceled'}
_FIELDS = ('id', 'sourceKey', 'kind', 'app_id', 'installation', 'repository', 'account', 'tenant',
           'collection', 'policy', 'branch', 'epoch', 'event', 'action', 'commit', 'payload_hash',
           'trace_id', 'phase', 'ttl')


def branch_name(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 200 or value.startswith(('/', '-'))
            or value == '@' or value.endswith(('/', '.')) or any(s in value for s in ('..', '@{', '//', '\\'))
            or any(part.startswith('.') or part.endswith('.lock') for part in value.split('/'))
            or re.search(r'[\x00-\x20\x7f~^:?*\[]', value)):
        raise ValueError('invalid selected branch')
    return value


class InstallationMap:
    """Only the trusted control catalog can enroll an installation/repository."""

    def __init__(self, access, app_id):
        self.access, self.app_id = access, positive_id(app_id)

    def load(self, installation, repository=None):
        installation = positive_id(installation)
        key = digest('github_installation', self.app_id, installation)
        row = self.access._read(key)
        if (not row or row.get('kind') != 'github_installation' or row.get('app_id') != self.app_id
                or row.get('installation') != installation or row.get('enabled') is not True
                or type(row.get('epoch')) is not int or row['epoch'] < 1):
            raise GitHubDenied('installation not enrolled')
        positive_id(row['account'])
        for field in ('tenant', 'collection', 'policy'):
            require_text(row[field], 'installation scope')
        from .repository_entitlements import enforce_controls
        if repository is None:
            enforce_controls(self.access, row)
            return row
        repository = positive_id(repository)
        selection = self.access._read(digest('github_repository', self.app_id, installation, repository))
        if (not selection or selection.get('kind') != 'github_repository' or selection.get('enabled') is not True
                or selection.get('repository') != repository or selection.get('installation') != installation
                or selection.get('app_id') != self.app_id or any(selection.get(k) != row[k] for k in
                    ('tenant', 'collection', 'policy', 'account', 'epoch'))):
            raise GitHubDenied('repository not selected')
        branch_name(selection['branch'])
        enforce_controls(self.access, selection, repository=True)
        return selection

    def current(self, job):
        try:
            row = self.load(job['installation'], job['repository'])
            return job['app_id'] == self.app_id and all(row.get(k) == job[k] for k in ('account', 'tenant', 'collection', 'policy', 'epoch')) and (
                job['repository'] is None or row['branch'] == job['branch'])
        except GitHubDenied:
            return False


def mapping_records(app_id, installation, repository, account, tenant, collection, policy, branch, epoch=1):
    """Offline control-plane configuration; never call from a webhook or repository content."""
    for value in (app_id, installation, repository, account, epoch):
        positive_id(value)
    require_text(tenant, 'tenant')
    require_text(policy, 'policy')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', collection):
        raise ValueError('invalid collection')
    branch_name(branch)
    common = dict(app_id=app_id, installation=installation, account=account, tenant=tenant,
                  collection=collection, policy=policy, epoch=epoch, enabled=True)
    install = digest('github_installation', app_id, installation)
    repo = digest('github_repository', app_id, installation, repository)
    return ({**common, 'id': install, 'sourceKey': install, 'kind': 'github_installation'},
            {**common, 'id': repo, 'sourceKey': repo, 'kind': 'github_repository',
             'repository': repository, 'branch': branch})


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON field')
        result[key] = value
    return result


def job_for(raw, event, delivery, mappings):
    body = json.loads(raw, object_pairs_hook=_object)
    if not isinstance(body, dict):
        raise ValueError('invalid webhook shape')
    if event == 'ping':
        positive_id(body['hook']['app_id'])
        if body['hook']['app_id'] != mappings.app_id:
            raise GitHubDenied('wrong App')
        return None
    installation = positive_id(body['installation']['id'])
    repository = positive_id(body['repository']['id']) if event == 'push' else None
    selected = mappings.load(installation, repository)
    commit, branch, action = None, None, None
    if event == 'push':
        if body['repository']['owner']['id'] != selected['account']:
            raise GitHubDenied('repository owner changed')
        branch = selected['branch']
        if body['ref'] != 'refs/heads/' + branch:
            return None  # No tags or unselected branches.
        commit = body['after']
        if not isinstance(commit, str) or not _SHA.fullmatch(commit) or type(body['deleted']) is not bool:
            raise ValueError('invalid push commit')
        if body['deleted'] != (commit == '0' * 40):
            raise ValueError('invalid deletion commit')
        action = 'branch_deleted' if body['deleted'] else 'sync'
    else:
        if body['installation'].get('app_id', mappings.app_id) != mappings.app_id or body['installation'].get('account', {'id': selected['account']})['id'] != selected['account']:
            raise GitHubDenied('wrong installation identity')
        action = body['action']
        allowed = {'installation': {'created', 'deleted', 'suspend', 'unsuspend', 'new_permissions_accepted'},
                   'installation_repositories': {'added', 'removed'}}
        if action not in allowed[event]:
            raise ValueError('unsupported installation action')
        # T30 will resolve live permissions for all selected repositories; never persist raw repo lists.
    key = digest('github_delivery', mappings.app_id, delivery)
    return {'id': key, 'sourceKey': key, 'kind': 't26_github', 'app_id': mappings.app_id,
            'installation': installation, 'repository': repository, 'account': selected['account'],
            'tenant': selected['tenant'], 'collection': selected['collection'], 'policy': selected['policy'],
            'branch': branch, 'epoch': selected['epoch'], 'event': event, 'action': action, 'commit': commit,
            'payload_hash': hashlib.sha256(raw).hexdigest(), 'trace_id': digest('github_trace', key)[:32],
            'phase': 'pending', 'ttl': -1}


class GitHubOutbox:
    def __init__(self, store, *, scan=None):
        self.store, self.access, self.scan = store, store.access, scan

    @staticmethod
    def validate(row):
        if (not isinstance(row, dict) or any(k not in row for k in _FIELDS)
                or row['kind'] != 't26_github' or row['id'] != row['sourceKey']
                or not isinstance(row['id'], str) or not re.fullmatch(r'[a-f0-9]{64}', row['id']) or row['phase'] not in _PHASES
                or row['trace_id'] != digest('github_trace', row['id'])[:32] or row['ttl'] != -1
                or not isinstance(row['payload_hash'], str) or not re.fullmatch(r'[a-f0-9]{64}', row['payload_hash'])
                or not isinstance(row.get('_etag'), str) or not _ETAG.fullmatch(row['_etag'])):
            raise CatalogError('invalid GitHub outbox record')
        try:
            for field in ('app_id', 'installation', 'account', 'epoch'):
                positive_id(row[field])
            for field in ('tenant', 'collection', 'policy'):
                require_text(row[field], 'GitHub job scope')
            if row['event'] == 'push':
                positive_id(row['repository'])
                branch_name(row['branch'])
                if (not isinstance(row['commit'], str) or not _SHA.fullmatch(row['commit'])
                        or row['action'] not in {'sync', 'branch_deleted'}
                        or (row['action'] == 'branch_deleted') != (row['commit'] == '0' * 40)):
                    raise ValueError
            elif row['event'] in {'installation', 'installation_repositories'}:
                allowed = {'installation': {'created', 'deleted', 'suspend', 'unsuspend', 'new_permissions_accepted'},
                           'installation_repositories': {'added', 'removed'}}
                if row['action'] not in allowed[row['event']] or any(row[k] is not None for k in ('repository', 'branch', 'commit')):
                    raise ValueError
            else:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise CatalogError('invalid GitHub outbox scope') from None
        return row

    def persist(self, job):
        # A redelivery can reuse the strong point-read instead of attempting a
        # write known to conflict. Conditional create still handles racing first deliveries.
        existing = self.store.lookup_job(job['sourceKey'], job['id'])
        row = self.validate(existing if existing is not None else self.store.create('jobs', job))
        if any(row[k] != job[k] for k in _FIELDS if k != 'phase'):
            raise GitHubDenied('delivery identity conflict')
        return row

    def read(self, key):
        row = self.store.lookup_job(key, key)
        if row is None:
            raise CatalogError('GitHub outbox record unavailable')
        return self.validate(row)

    def finish(self, row, phase):
        if phase not in {'sent', 'canceled'}:
            raise ValueError('invalid terminal outbox phase')
        headers = cosmos_headers(self.access.get_token, row['sourceKey'], strong=False)
        headers.update({'If-Match': row['_etag'], 'Content-Type': 'application/json'})
        payload = {k: row[k] for k in _FIELDS}
        payload['phase'] = phase
        status, result = self.access.request('PUT', self.access.endpoint +
            f'/dbs/{access_database(self.access)}/colls/jobs/docs/' + row['id'], headers, json.dumps(payload).encode())
        if status == 412:
            return False  # A parallel drain may already have acknowledged the same stable message.
        if status != 200:
            raise CatalogError('GitHub dispatch acknowledgement unavailable')
        observed = self.validate(result)
        if any(observed[k] != v for k, v in payload.items()):
            raise CatalogError('GitHub dispatch acknowledgement differs')
        return True

    def drain(self, mappings, send):
        if self.scan is None:
            raise CatalogError('GitHub outbox scan not configured')
        count = 0
        for candidate in islice(self.scan(), 20):
            self.validate(candidate)
            row = self.read(candidate['id'])
            if row['phase'] != 'pending':
                continue
            if not mappings.current(row):
                self.finish(row, 'canceled')
                continue
            # Broker acknowledgement must precede the conditional sent marker.
            send(row['id'], row['trace_id'])
            self.finish(row, 'sent')
            count += 1
        return count


def webhook_app(mappings, outbox, webhook_secrets):
    def app(env, start):
        def reply(code, data):
            start(code, [('Content-Type', 'application/json'), ('Cache-Control', 'no-store'),
                         ('X-Content-Type-Options', 'nosniff')])
            return [json.dumps(data).encode()]
        if env.get('PATH_INFO') != '/hooks/github':
            return reply('404 Not Found', {'error': 'not_found'})
        if env.get('REQUEST_METHOD') != 'POST':
            return reply('405 Method Not Allowed', {'error': 'method_not_allowed'})
        try:
            size = env.get('CONTENT_LENGTH', '')
            if not re.fullmatch(r'[1-9][0-9]{0,7}', size):
                raise ValueError
            if int(size) > MAX_BODY:
                return reply('413 Content Too Large', {'error': 'delivery_too_large'})
            if env.get('CONTENT_TYPE', '').split(';', 1)[0].strip() != 'application/json':
                raise ValueError
            signature = env.get('HTTP_X_HUB_SIGNATURE_256', '')
            if not re.fullmatch(r'sha256=[a-f0-9]{64}', signature):
                return reply('401 Unauthorized', {'error': 'invalid_signature'})
            raw = env['wsgi.input'].read(int(size))
            if len(raw) != int(size):
                raise ValueError
            secrets = tuple(webhook_secrets())
            if not 1 <= len(secrets) <= 2 or any(not isinstance(s, str) or not 32 <= len(s) <= 512 for s in secrets):
                raise RuntimeError('webhook credentials unavailable')
            valid = False
            for secret in secrets:  # At most current and previous pinned Key Vault versions during rotation.
                expected = 'sha256=' + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
                valid = hmac.compare_digest(expected, signature) or valid
            if not valid:
                return reply('401 Unauthorized', {'error': 'invalid_signature'})
            delivery = env.get('HTTP_X_GITHUB_DELIVERY', '')
            if len(delivery) != 36 or str(UUID(delivery)) != delivery:
                raise ValueError
            event = env.get('HTTP_X_GITHUB_EVENT')
            if event not in {'push', 'installation', 'installation_repositories', 'ping'}:
                return reply('400 Bad Request', {'error': 'unsupported_event'})
            job = job_for(raw, event, delivery, mappings)
            if job is None:
                return reply('202 Accepted', {'state': 'ignored'})
            saved = outbox.persist(job)
            return reply('202 Accepted', {'job_id': saved['id'], 'state': saved['phase'], 'trace_id': saved['trace_id']})
        except GitHubDenied:
            return reply('403 Forbidden', {'error': 'delivery_not_enrolled_or_conflicting'})
        except (ValueError, TypeError, KeyError, RecursionError, UnicodeError):
            return reply('400 Bad Request', {'error': 'invalid_delivery'})
        except Exception:
            return reply('503 Service Unavailable', {'error': 'webhook_unavailable'})
    return app
