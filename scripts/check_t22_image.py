"""Smoke the packaged API and worker without real credentials or Azure access."""

import os
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def main(bundle):
    command = [sys.executable, bundle]
    worker = subprocess.check_output([*command, "worker", "--help"])
    assert b"inventory,consume" in worker
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    env = {
        "PATH": os.environ.get("PATH", ""),
        "FOUNDRY_API_PORT": str(port),
        "FOUNDRY_LOCAL_BROWSER": "1",
        "IDENTITY_ENDPOINT": "http://127.0.0.1/identity",
        "IDENTITY_HEADER": "synthetic",
        "AZURE_CLIENT_ID": "00000000-0000-0000-0000-000000000001",
        "ENTRA_TENANT_ID": "00000000-0000-0000-0000-000000000002",
        "ENTRA_API_CLIENT_ID": "00000000-0000-0000-0000-000000000003",
        "ENTRA_ALLOWED_CLIENT_IDS": "00000000-0000-0000-0000-000000000004",
        "FOUNDRY_COSMOS_ENDPOINT": "https://synthetic.documents.azure.com",
        "FOUNDRY_SEARCH_ENDPOINT": "https://synthetic.search.windows.net",
        "FOUNDRY_SEARCH_INDEX": "synthetic-index",
        "FOUNDRY_EMBEDDING_VERSION": "synthetic",
        "FOUNDRY_OPENAI_ENDPOINT": "https://synthetic.openai.azure.com",
        "FOUNDRY_EMBEDDING_DEPLOYMENT": "synthetic-embedding",
        "FOUNDRY_ANSWER_DEPLOYMENT": "synthetic-answer",
        "FOUNDRY_BLOB_ENDPOINT": "https://synthetic.blob.core.windows.net",
    }
    if os.environ.get("PYTHONPATH") == "/opt/deps":
        env["PYTHONPATH"] = "/opt/deps"
    root = f"http://127.0.0.1:{port}"
    child = subprocess.Popen([*command, "api"], env=env)
    try:
        for _ in range(50):
            if child.poll() is not None:
                raise RuntimeError("packaged API exited")
            try:
                with urlopen(root + "/", timeout=1) as result:
                    assert b"Local browser test" in result.read()
                break
            except URLError as error:
                if isinstance(error, HTTPError):
                    raise
                time.sleep(0.1)
        else:
            raise RuntimeError("packaged API did not start")
        with urlopen(root + "/assets/foundry-flow.js", timeout=2) as result:
            assert b"upload" in result.read()
        try:
            with urlopen(root + "/v1/collections/test/sources/test/status", timeout=2):
                raise AssertionError("anonymous status request was accepted")
        except HTTPError as error:
            assert error.code == 401
    finally:
        child.terminate()
        child.wait(timeout=10)
    print("Verified packaged worker command, browser assets, and anonymous API denial.")


if __name__ == "__main__":
    main(sys.argv[1])
