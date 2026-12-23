"""Separate signed GitHub webhook candidate. No deployed endpoint is created here."""

import os
import azure.functions as func

app = func.FunctionApp()

if os.environ.get('FOUNDRY_T26_GITHUB') == '1':
    from foundry_rag.github.github_runtime import receive, drain

    @app.route(route='hooks/github', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
    def github_webhook(req: func.HttpRequest, context: func.Context):
        return receive(req, context, os.environ)

    @app.timer_trigger(arg_name='tick', schedule='*/30 * * * * *', use_monitor=True)
    def github_outbox(tick: func.TimerRequest):
        try:
            drain(os.environ)
        except Exception:
            raise RuntimeError('GitHub outbox dispatch not confirmed') from None


if os.environ.get('FOUNDRY_T29_GIT_SYNC') == '1' and os.environ.get('FOUNDRY_T27_SNAPSHOTS') != '1':
    raise ValueError('Incremental Git sync requires snapshot processing')


if os.environ.get('FOUNDRY_T27_SNAPSHOTS') == '1':
    from contextlib import contextmanager
    from foundry_rag.blob_ingress import CosmosIngressStore
    from foundry_rag.github.github_runtime import worker_identity
    from foundry_rag.github.github_snapshot import workflow_from_settings
    from foundry_rag.github.github_webhook import GitHubOutbox
    from foundry_rag.recovery.job_failures import FailureQuery

    @contextmanager
    def snapshot_services():
        identity = worker_identity(os.environ['AZURE_CLIENT_ID'])
        workflow = workflow_from_settings(os.environ, identity)
        yield workflow, identity

    @app.service_bus_queue_trigger(arg_name='msg', queue_name='github-sync',
                                   connection='FoundryServiceBus', auto_complete_messages=True)
    def github_snapshot_push(msg: func.ServiceBusMessage):
        try:
            with snapshot_services() as (workflow, identity):
                outbox = GitHubOutbox(CosmosIngressStore(workflow.access))
                from foundry_rag.github.repository_entitlements import RepositoryEntitlements
                lifecycle = RepositoryEntitlements(workflow.access).lifecycle
                pin = workflow.accept_push(msg.get_body(), outbox, handle_control=lifecycle)
                if pin is not None:
                    if os.environ.get('FOUNDRY_T29_GIT_SYNC') == '1':
                        from foundry_rag.github.git_incremental_runtime import GitSyncRuntime
                        GitSyncRuntime(os.environ, workflow, identity).apply(pin)
                    else:
                        workflow.process(pin.key)
        except Exception:
            raise RuntimeError('GitHub snapshot push not confirmed') from None

    @app.timer_trigger(arg_name='tick', schedule='0 */2 * * * *', use_monitor=True)
    def github_snapshot_initial(tick: func.TimerRequest):
        try:
            with snapshot_services() as (workflow, identity):
                if os.environ.get('FOUNDRY_T29_GIT_SYNC') == '1':
                    from foundry_rag.github.git_incremental_runtime import GitSyncRuntime
                    GitSyncRuntime(os.environ, workflow, identity).inventory()
                    return
                query = FailureQuery(workflow.access.endpoint, identity)
                try:
                    candidates = query("SELECT TOP 2 c.id FROM c WHERE c.kind = 't27_snapshot' "
                                       "AND c.phase = 'queued' ORDER BY c._ts ASC", None)
                    failed = False
                    for candidate in candidates:
                        try:
                            workflow.process(candidate['id'])
                        except Exception:
                            failed = True
                    if failed:
                        raise RuntimeError('One or more pinned snapshots need retry')
                finally:
                    query.close()
        except Exception:
            raise RuntimeError('GitHub snapshot queue not confirmed') from None
