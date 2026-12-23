"""Start only the protected API on the private Container Apps interface."""

import json
import os
import sys
from wsgiref.simple_server import make_server


sys.path.insert(0, "/app/foundry-t22.pyz")
from foundry_rag.contracts import digest
from foundry_rag.protected_api import from_settings
from foundry_rag.observability.telemetry import start


def traced(api, report):
    def serve(env, begin):
        path = env.get("PATH_INFO", "")
        stage = "upload" if path.endswith("/uploads") else "retrieve"
        span = start(stage, digest(path), 0)
        status = ""
        complete = False
        result = None

        def headers(code, values, exc_info=None):
            nonlocal status
            status = code
            return begin(code, [*values, ("traceparent", span.inject_queue()["traceparent"])], exc_info)

        try:
            result = api(env, headers)
            yield from result
            complete = True
        finally:
            try:
                finished = complete
                complete = False
                close = getattr(result, "close", None)
                if close is not None:
                    close()
                complete = finished
            finally:
                outcome = "failed"
                if complete:
                    if status.startswith("2"):
                        outcome = "ok"
                    elif status[:3] in ("401", "403", "404"):
                        outcome = "denied"
                record = span.finish(outcome)
                record["route_key"] = record.pop("version_key")
                report(record)

    return serve


def main():
    api = from_settings(os.environ, developer_ui=False)
    with make_server("0.0.0.0", 8000, traced(api, lambda row: print(json.dumps(row), flush=True))) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
