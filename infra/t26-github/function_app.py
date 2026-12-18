"""Separate signed GitHub webhook candidate. No deployed endpoint is created here."""

import os
import azure.functions as func

app = func.FunctionApp()

if os.environ.get('FOUNDRY_T26_GITHUB') == '1':
    from foundry_rag.github_runtime import receive, drain

    @app.route(route='hooks/github', methods=['POST'], auth_level=func.AuthLevel.ANONYMOUS)
    def github_webhook(req: func.HttpRequest, context: func.Context):
        return receive(req, context, os.environ)

    @app.timer_trigger(arg_name='tick', schedule='*/30 * * * * *', use_monitor=True)
    def github_outbox(tick: func.TimerRequest):
        try:
            drain(os.environ)
        except Exception:
            raise RuntimeError('GitHub outbox dispatch not confirmed') from None
