"""Authenticated failure inspection and operator-only, one-job replay requests."""

import json
import re

from ..contracts import digest
from ..durable_pdf_worker import PdfJobRef
from ..entra_api import Unauthorized
from .job_failures import REASONS, ReplayConflict

_ROUTE = re.compile(r"/v1/collections/([A-Za-z0-9_-]{1,64})/sources/([A-Za-z0-9_-]{1,128})/failures(?:/([a-f0-9]{64})/replay)?")


def failure_routes(fallback, *, readers, writers, access, journal, replay_allowed):
    def app(env, start):
        match = _ROUTE.fullmatch(env.get("PATH_INFO", ""))
        if not match:
            return fallback(env, start)

        def reply(code, body):
            start(code, [("Content-Type", "application/json"), ("Cache-Control", "no-store")])
            return [json.dumps(body).encode()]

        collection, source, job_id = match.groups()
        method = "POST" if job_id else "GET"
        if env.get("REQUEST_METHOD") != method or env.get("QUERY_STRING"):
            return reply("400 Bad Request", {"error": "invalid_failure_request"})
        try:
            user = (writers if job_id else readers).authenticate(env.get("HTTP_AUTHORIZATION"))
        except Unauthorized:
            return reply("401 Unauthorized", {"error": "unauthorized"})
        try:
            if not access.allowed(user, collection, source):
                return reply("404 Not Found", {"error": "not_available"})
            binding = access.source_binding(user.tenant_id, collection, source)
            if not binding:
                return reply("404 Not Found", {"error": "not_available"})
            catalog = access.open_catalog(user.tenant_id, collection, source)
            if catalog is None or catalog.is_revoked():
                return reply("404 Not Found", {"error": "not_available"})
            partition = digest("source", user.tenant_id, source)
            operator = access.can_replay(user, collection, binding["policy"])
            if job_id:
                if not operator:
                    return reply("403 Forbidden", {"error": "operator_required"})
                if env.get("CONTENT_TYPE") != "application/json":
                    raise ValueError
                size = int(env.get("CONTENT_LENGTH", "0"))
                if not 0 < size <= 128:
                    raise ValueError
                raw = env["wsgi.input"].read(size)
                if len(raw) != size:
                    raise ValueError
                body = json.loads(raw)
                if not isinstance(body, dict) or set(body) != {"generation"}:
                    raise ValueError
                ref = PdfJobRef(partition, job_id)
                row = journal.read(ref)
                if (not row or (row["tenant"], row["source"], row["collection"], row["policy"]) !=
                        (user.tenant_id, source, collection, binding["policy"])):
                    return reply("404 Not Found", {"error": "not_available"})
                if not replay_allowed(ref):
                    return reply("409 Conflict", {"error": "source_changed_or_revoked"})
                if not access.allowed(user, collection, source) or not access.can_replay(user, collection, binding["policy"]):
                    return reply("404 Not Found", {"error": "not_available"})
                saved = journal.replay(ref, body["generation"])
                return reply("202 Accepted", {"job_id": job_id, "generation": saved["generation"],
                                                "state": saved["phase"], "trace_id": saved["trace_id"]})
            values = []
            for row in journal.query(partition):
                if (row["tenant"], row["source"], row["collection"], row["policy"]) != (
                        user.tenant_id, source, collection, binding["policy"]):
                    continue
                values.append({**{k: row[k] for k in ("job_id", "generation", "phase", "reason", "trace_id")},
                               "message": REASONS[row["reason"]] if row["phase"] == "failed" else row["phase"]})
            if not access.allowed(user, collection, source):
                return reply("404 Not Found", {"error": "not_available"})
            return reply("200 OK", {"failures": values, "can_replay": operator})
        except ReplayConflict:
            return reply("409 Conflict", {"error": "replay_conflict"})
        except (ValueError, TypeError, KeyError, RecursionError):
            return reply("400 Bad Request", {"error": "invalid_failure_request"})
        except Exception:
            return reply("503 Service Unavailable", {"error": "failure_service_unavailable"})

    return app
