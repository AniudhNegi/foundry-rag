"""Exercise the real process entry point using isolated loopback ports."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen


class LocalHealthTests(unittest.TestCase):
    def test_health_for_each_service(self):
        src = Path(__file__).resolve().parents[1] / "src"
        env = dict(os.environ, PYTHONPATH=str(src))
        for service in ("api", "worker", "web"):
            with self.subTest(service=service):
                with subprocess.Popen(
                    [sys.executable, "-m", "foundry_rag", service, "--port", "0"],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                ) as process:
                    try:
                        line = process.stdout.readline()
                        self.assertIn("listening on", line)
                        address = "http://" + line.strip().rsplit(" ", 1)[-1]
                        with urlopen(address + "/healthz", timeout=3) as response:
                            self.assertEqual(response.status, 200)
                            self.assertEqual(json.load(response), {"status": "ok", "service": service})
                        with self.assertRaises(HTTPError) as missing:
                            urlopen(address + "/missing", timeout=3)
                        self.assertEqual(missing.exception.code, 404)
                        if service == "web":
                            with urlopen(address + "/", timeout=3) as response:
                                self.assertIn(b"Foundry RAG", response.read())
                    finally:
                        process.terminate()
                        process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
