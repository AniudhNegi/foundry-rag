"""Start only the protected API on the private Container Apps interface."""

import os
import sys
from wsgiref.simple_server import make_server


sys.path.insert(0, "/app/foundry-t22.pyz")
from foundry_rag.protected_api import from_settings


def main():
    api = from_settings(os.environ, developer_ui=False)
    with make_server("0.0.0.0", 8000, api) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
