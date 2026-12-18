"""Exercise the executable image with real public weights and synthetic pairs."""

from http.client import HTTPConnection
import json
import os
import subprocess
import sys
import time

MODEL = "ms-marco-MiniLM-L6-v2-eeed17e-fp32"
TOKEN = "S" * 43
BUNDLE = "/app/foundry-t22.pyz"


def request(method, path, body=None, credential=None):
    c = HTTPConnection("127.0.0.1", 8001, timeout=8)
    try:
        headers = {"Content-Type": "application/json"}
        if credential:
            headers["Authorization"] = "Bearer " + credential
        c.request(method, path, body=body, headers=headers)
        response = c.getresponse()
        return response.status, json.loads(response.read())
    finally:
        c.close()


def main():
    assert os.getuid() == 10001
    with subprocess.Popen([sys.executable, BUNDLE, "reranker"],
                          env={**os.environ, "FOUNDRY_RERANK_TOKEN": TOKEN}) as child:
        try:
            for _ in range(150):
                if child.poll() is not None:
                    raise RuntimeError("pinned model server exited before readiness")
                try:
                    if request("GET", "/healthz") == (200, {"ready": True, "model": MODEL}):
                        break
                except ConnectionRefusedError:
                    pass
                time.sleep(.2)
            else:
                raise TimeoutError("pinned model never became ready")
            q = "What is the capital of France?"
            payload = json.dumps({"model": MODEL, "pairs": [
                [q, "Paris is the capital of France."],
                [q, "The pull request revised a database migration."],
            ]})
            assert request("POST", "/v1/score", payload)[0] == 401
            assert request("POST", "/v1/score", "{}", TOKEN)[0] == 400
            status, result = request("POST", "/v1/score", payload, TOKEN)
            assert status == 200 and result["model"] == MODEL
            relevant, unrelated = result["scores"]
            assert relevant > unrelated
            print("Pinned model ranks relevant evidence first; anonymous scoring is denied.")
        finally:
            child.terminate()
            child.wait(timeout=10)


if __name__ == "__main__":
    main()
