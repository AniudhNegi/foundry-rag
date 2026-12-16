# Local development (T05)

This bootstrap uses Python 3.9 or newer and only the standard library. There are no third-party dependencies to install or pin at this step. No credentials, private fixtures, account access or Azure provisioning are required.

From the project root, set `export PYTHONPATH="$PWD/src"` and optionally load the port settings with `set -a; . ./.env.example; set +a`. Run these in separate terminals with the same setup:

- API: `python3 -m foundry_rag api`, health at `http://127.0.0.1:8000/healthz`.
- Worker: `python3 -m foundry_rag worker`, health at `http://127.0.0.1:8001/healthz`.
- Web: `python3 -m foundry_rag web`, landing page at `http://127.0.0.1:8002/`, health at `http://127.0.0.1:8002/healthz`.

Check endpoints with `curl --fail http://127.0.0.1:8000/healthz` (repeat for 8001 and 8002). Run `python3 -m unittest discover -s tests -v` from the project root. The tests use temporary loopback ports.

These are local process entry points, not a production server or readiness check. The worker does not consume a queue yet, the API does not answer RAG requests, and the web page does not upload files. The Azure-first architecture and citation, security, retrieval and evaluation milestones are unchanged.
