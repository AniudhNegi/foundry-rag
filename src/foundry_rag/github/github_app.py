"""Read-only GitHub App authentication using version-pinned Key Vault credentials."""

from datetime import datetime, timezone
import json
import re
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, Request, build_opener

import certifi
import jwt

from ..azure_models import _NoRedirect

_VERSION = '2026-03-10'
_VAULT = re.compile(r'https://[a-z][a-z0-9-]{1,22}[a-z0-9]\.vault\.azure\.net/secrets/[A-Za-z0-9-]{1,127}/[a-f0-9]{32}')
_PERMISSIONS = {'contents': 'read', 'metadata': 'read'}


class GitHubUnavailable(RuntimeError):
    """Provider failures never contain credentials, request URLs or response bodies."""


class GitHubDenied(ValueError):
    pass


def positive_id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError('invalid GitHub identifier')
    return value


def github_opener():
    """Use the pinned public roots for GitHub and reject automatic redirects."""
    context = ssl.create_default_context(cafile=certifi.where())
    return build_opener(HTTPSHandler(context=context), _NoRedirect())


def transport(method, url, headers, body=None):
    data = json.dumps(body).encode() if body is not None else None
    try:
        req = Request(url, method=method, headers=headers, data=data)
        target = urlsplit(url)
        # Key Vault also uses this JSON transport. Leave its platform trust intact.
        opener = (github_opener() if target.scheme == 'https' and target.netloc == 'api.github.com'
                  else build_opener(_NoRedirect()))
        with opener.open(req, timeout=5) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError
        return json.loads(raw)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, RecursionError) as error:
        if isinstance(error, HTTPError):
            error.close()
        raise GitHubUnavailable('GitHub App credential request unavailable') from None


def secret_reference(reference):
    if not isinstance(reference, str) or not _VAULT.fullmatch(reference):
        raise ValueError('expected a version-pinned Azure Key Vault secret reference')
    return reference


class VaultSecrets:
    def __init__(self, get_token, *, request=transport):
        self.get_token, self.request = get_token, request

    def read(self, reference):
        secret_reference(reference)
        try:
            token = self.get_token()
            if not isinstance(token, str) or not token.isascii() or not token or any(ord(c) < 33 or ord(c) == 127 for c in token):
                raise ValueError
            row = self.request('GET', reference + '?api-version=2025-07-01', {'Authorization': 'Bearer ' + token})
            attrs = row['attributes']
            if (row.get('id') != reference or attrs.get('enabled') is not True
                    or ('exp' in attrs and (type(attrs['exp']) is not int or attrs['exp'] <= time.time()))
                    or ('nbf' in attrs and (type(attrs['nbf']) is not int or attrs['nbf'] > time.time()))
                    or not isinstance(row['value'], str) or not 1 <= len(row['value']) <= 20_000):
                raise ValueError
            return row['value']
        except Exception:
            raise GitHubUnavailable('Key Vault credential unavailable') from None


def read_only(permissions):
    return isinstance(permissions, dict) and permissions == _PERMISSIONS


class GitHubApp:
    def __init__(self, app_id, vault, private_key_reference, *, request=transport, clock=time.time):
        self.app_id = positive_id(app_id)
        secret_reference(private_key_reference)
        self.vault, self.key_reference, self.request, self.clock = vault, private_key_reference, request, clock

    def _request(self, method, path, token, body=None):
        try:
            return self.request(method, 'https://api.github.com' + path, {
                'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                'X-GitHub-Api-Version': _VERSION, 'User-Agent': 'foundry-rag-github-app',
                'Content-Type': 'application/json',
            }, body)
        except Exception:
            raise GitHubUnavailable('GitHub App request unavailable') from None

    def _jwt(self):
        try:
            now = int(self.clock())
            return jwt.encode({'iat': now - 60, 'exp': now + 540, 'iss': str(self.app_id)},
                              self.vault.read(self.key_reference), algorithm='RS256')
        except Exception:
            raise GitHubUnavailable('GitHub App signing unavailable') from None

    def installation_token(self, installation_id, repository_id, account_id):
        installation_id, repository_id, account_id = map(positive_id, (installation_id, repository_id, account_id))
        token = self._jwt()
        app = self._request('GET', '/app', token)
        installation = self._request('GET', f'/app/installations/{installation_id}', token)
        try:
            if (app['id'] != self.app_id or not read_only(app['permissions'])
                    or installation['id'] != installation_id or installation['app_id'] != self.app_id
                    or installation['account']['id'] != account_id or installation['suspended_at'] is not None
                    or installation['repository_selection'] != 'selected'
                    or not read_only(installation['permissions'])):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise GitHubDenied('installation is not an approved read-only selection') from None
        row = self._request('POST', f'/app/installations/{installation_id}/access_tokens', token,
                            {'repository_ids': [repository_id], 'permissions': dict(_PERMISSIONS)})
        try:
            expires_at = datetime.fromisoformat(row['expires_at'].replace('Z', '+00:00'))
            if expires_at.tzinfo is None:
                raise ValueError
            expires = expires_at.astimezone(timezone.utc).timestamp()
            # Treat opaque and stateless GitHub credentials alike; allow only safe header characters.
            if (not read_only(row['permissions']) or not 60 < expires - self.clock() <= 3600
                    or [r['id'] for r in row['repositories']] != [repository_id]
                    or not isinstance(row['token'], str) or not re.fullmatch(r'[A-Za-z0-9._~-]{1,4096}', row['token'])):
                raise ValueError
            return row['token']  # Ephemeral, narrowed to exactly one selected repository. Never persisted.
        except (ValueError, TypeError, KeyError, AttributeError):
            raise GitHubDenied('installation token scope is not the selected read-only repository') from None


def app_manifest(name, webhook_url):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9 -]{3,60}', name):
        raise ValueError('invalid App name')
    if (not isinstance(webhook_url, str) or not re.fullmatch(
            r'https://[a-z0-9][a-z0-9.-]+/hooks/github', webhook_url)
            or '..' in webhook_url):
        raise ValueError('expected the approved HTTPS webhook endpoint')
    return {'name': name, 'url': 'https://github.com/AniudhNegi/foundry-rag', 'public': False,
            'hook_attributes': {'url': webhook_url, 'active': True},
            'default_permissions': dict(_PERMISSIONS), 'default_events': ['push'],
            'request_oauth_on_install': False}
