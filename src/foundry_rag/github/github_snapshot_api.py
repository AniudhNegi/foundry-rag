"""Protected Sources endpoints for exact GitHub snapshot selection and status."""

import json
import re

from ..contracts import Modality
from ..entra_api import Unauthorized
from .github_app import GitHubDenied, GitHubUnavailable
from .github_webhook import _object
from ..catalog.cosmos_publication import CatalogError
from .github_snapshot import snapshot_status
from .repository_entitlements import RepositoryEntitlements, pin_scope

_ROUTE = re.compile(r'/v1/collections/([A-Za-z0-9_-]{1,64})/sources/github(?:/([a-f0-9]{64})(/disconnect)?)?')


def snapshot_routes(fallback, *, readers, writers, access, workflow):
    def app(env, start):
        match = _ROUTE.fullmatch(env.get('PATH_INFO', ''))
        if not match:
            return fallback(env, start)

        def reply(code, body, extra=()):
            start(code, [('Content-Type', 'application/json'), ('Cache-Control', 'no-store'), *extra])
            return [json.dumps(body).encode()]

        collection, job_id, disconnect = match.groups()
        method = 'GET' if job_id and not disconnect else 'POST'
        if env.get('REQUEST_METHOD') != method:
            return reply('405 Method Not Allowed', {'error': 'method_not_allowed'}, [('Allow', method)])
        if env.get('QUERY_STRING'):
            return reply('400 Bad Request', {'error': 'invalid_snapshot_request'})
        try:
            person = (readers if method == 'GET' else writers).authenticate(env.get('HTTP_AUTHORIZATION'))
        except Unauthorized:
            return reply('401 Unauthorized', {'error': 'unauthorized'}, [('WWW-Authenticate', 'Bearer')])
        missing = {'error': 'snapshot_not_available'}
        try:
            if not job_id:
                size = env.get('CONTENT_LENGTH', '')
                if (not re.fullmatch(r'[1-9][0-9]{0,3}', size) or int(size) > 1024
                        or env.get('CONTENT_TYPE', '').split(';', 1)[0].strip() != 'application/json'):
                    raise ValueError
                raw = env['wsgi.input'].read(int(size))
                if len(raw) != int(size):
                    raise ValueError
                form = json.loads(raw, object_pairs_hook=_object)
                if not isinstance(form, dict) or set(form) != {'installation', 'repository', 'branch', 'policy'}:
                    raise ValueError
                pin = workflow.connect(person, collection, form['policy'],
                                       form['installation'], form['repository'], form['branch'])
                return reply('202 Accepted', {'job_id': pin.key, 'pinned_sha': pin.commit})
            state = workflow.catalog.status(job_id)
            if state is None:
                return reply('404 Not Found', missing)
            pin, phase = state
            if pin.tenant != person.tenant_id or pin.collection != collection:
                return reply('404 Not Found', missing)
            if disconnect:
                size = env.get('CONTENT_LENGTH', '')
                if (not re.fullmatch(r'[1-9][0-9]?', size) or int(size) > 16
                        or env.get('CONTENT_TYPE', '').split(';', 1)[0].strip() != 'application/json'):
                    raise ValueError
                raw = env['wsgi.input'].read(int(size))
                if len(raw) != int(size) or json.loads(raw, object_pairs_hook=_object) != {}:
                    raise ValueError
                RepositoryEntitlements(access).disconnect(person, pin)
                return reply('200 OK', {'disconnected': True})
            if (not access.can_read_policy(person, collection, pin.policy)
                    or not access.can_read_github(person, pin_scope(pin))):
                return reply('404 Not Found', missing)
            workflow.source.check(pin)
            head = workflow.source.resolve(pin.installation, pin.repository, pin.tenant,
                                           pin.collection, pin.policy, pin.branch)
            version = None
            catalog = access.open_catalog(pin.tenant, pin.collection, pin.source_id)
            candidate = catalog.active_source() if catalog and not catalog.is_revoked() else None
            if (candidate and candidate.tenant_id == pin.tenant and candidate.source_id == pin.source_id
                    and candidate.access_policy_id == pin.policy and candidate.modality is Modality.CODE
                    and access.can_read(person, collection, candidate)):
                version = candidate.version
            if (not access.can_read_policy(person, collection, pin.policy)
                    or not access.can_read_github(person, pin_scope(pin))):
                return reply('404 Not Found', missing)
            workflow.source.check(pin)
            return reply('200 OK', {'job_id': job_id, 'pinned_sha': pin.commit, 'phase': phase,
                                    'can_disconnect': access.can_replay(person, collection, pin.policy) is True,
                                    **snapshot_status(head, version)})
        except GitHubDenied:
            return reply('404 Not Found' if job_id else '403 Forbidden', missing)
        except (ValueError, TypeError, KeyError, RecursionError):
            return reply('400 Bad Request', {'error': 'invalid_snapshot_request'})
        except (CatalogError, GitHubUnavailable):
            return reply('503 Service Unavailable', {'error': 'snapshot_unavailable'})

    return app
