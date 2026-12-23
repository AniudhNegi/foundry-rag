"""Default-off composition for a separate signed webhook endpoint and outbox timer."""

from contextlib import ExitStack, contextmanager
from functools import lru_cache
import json
import re

from azure.identity import ManagedIdentityCredential
from azure.servicebus import ServiceBusClient, ServiceBusMessage

from ..blob_ingress import CosmosIngressStore
from .github_app import VaultSecrets, positive_id, secret_reference
from .github_webhook import GitHubOutbox, InstallationMap, webhook_app
from ..recovery.job_failures import FailureQuery
from ..catalog.source_access import CosmosSourceAccess


@lru_cache(maxsize=1)
def worker_identity(client_id):
    """Reuse the SDK's identity connection and token cache; never cache webhook secrets."""
    return ManagedIdentityCredential(client_id=client_id, connection_timeout=2, read_timeout=3, retry_total=0)


@contextmanager
def services(settings, *, scan_jobs=False):
    from ..catalog.cosmos_scope import PRIMARY, database_from_settings
    if database_from_settings(settings) != PRIMARY:
        raise ValueError('GitHub webhook must not target recovery database')
    if settings.get('FOUNDRY_T26_GITHUB') != '1':
        raise ValueError('GitHub App integration is disabled')
    app_id = positive_id(int(settings['FOUNDRY_GITHUB_APP_ID']))
    refs = settings['FOUNDRY_GITHUB_WEBHOOK_SECRET_REFS'].split(',')
    if not 1 <= len(refs) <= 2:
        raise ValueError('configure at most two pinned webhook secret references')
    for reference in refs:
        secret_reference(reference)
    credential = worker_identity(settings['AZURE_CLIENT_ID'])
    access = CosmosSourceAccess(settings['FOUNDRY_COSMOS_ENDPOINT'],
                                lambda: credential.get_token('https://cosmos.azure.com/.default').token)
    with ExitStack() as stack:
        pending = None
        if scan_jobs:
            query = FailureQuery(access.endpoint, credential, database=access.database)
            stack.callback(query.close)

            def pending():
                return query.container.query_items(
                    query="SELECT TOP 20 * FROM c WHERE c.kind = 't26_github' AND c.phase = 'pending' ORDER BY c._ts ASC",
                    enable_cross_partition_query=True, max_item_count=20)

        mappings = InstallationMap(access, app_id)
        outbox = GitHubOutbox(CosmosIngressStore(access), scan=pending)
        vault = VaultSecrets(lambda: credential.get_token('https://vault.azure.net/.default').token)
        yield (mappings, outbox, lambda: [vault.read(ref) for ref in refs], credential)


def receive(req, context, settings):
    import azure.functions as func
    try:
        with services(settings) as (mappings, outbox, secrets, _):
            return func.WsgiMiddleware(webhook_app(mappings, outbox, secrets)).handle(req, context)
    except Exception:
        return func.HttpResponse('{"error":"webhook_unavailable"}', status_code=503,
                                 headers={'Cache-Control': 'no-store'}, mimetype='application/json')


def drain(settings):
    namespace = settings['FOUNDRY_SERVICEBUS_NAMESPACE']
    if not re.fullmatch(r'[a-z0-9-]+\.servicebus\.windows\.net', namespace):
        raise ValueError('expected Service Bus namespace')
    with services(settings, scan_jobs=True) as (mappings, outbox, _, credential):
        with ServiceBusClient(namespace, credential, logging_enable=False) as client:
            with client.get_queue_sender('github-sync') as sender:
                def send(key, trace):
                    message = ServiceBusMessage(json.dumps({'source_key': key, 'job_id': key}), message_id=key,
                        content_type='application/json', application_properties={
                            'traceparent': '00-' + trace + '-0000000000000001-01',
                        })
                    sender.send_messages(message)
                return outbox.drain(mappings, send)
