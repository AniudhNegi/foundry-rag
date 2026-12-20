"""Temporary operator-only T22 relay through the authenticated Container Apps console."""

import base64
from io import BytesIO
import json
import re
import shlex
import time
from types import SimpleNamespace

_REMOTE = """
import base64,http.client,json,sys,tty
tty.setraw(0)
print("T22READY",flush=True)
try:
    request=json.loads(sys.stdin.buffer.readline(17000000))
    conn=http.client.HTTPSConnection(HOST,timeout=25)
    conn.request(request["method"],request["path"],body=base64.b64decode(request["body"]),headers=request["headers"])
    response=conn.getresponse()
    data=response.read(2097153)
    if len(data)>2097152: raise ValueError()
    print(json.dumps({"status":response.status,"body":base64.b64encode(data).decode()}),flush=True)
    conn.close()
except Exception:
    print('{"status":502,"body":"e30="}',flush=True)
"""


def start_shell(connection, command):
    for _ in range(64):
        frame = connection.recv()
        if not isinstance(frame, bytes) or not frame or frame[0] == 2:
            raise OSError("console connection failed")
        if frame[0] == 1 and b"Successfully connected to container:" in frame:
            connection.send(b'\x00\x04{"Width":120,"Height":30}')
            connection.send(b"\x00\x00" + command.encode())
            return
    raise OSError("console connection not ready")


def socket_factory(host, worker, *, group="rag_foundry_test", check_app=None, python_executable="python"):
    # Use the already authenticated local Azure CLI context. No client secret or second image.
    from azure.cli.core import get_default_cli
    from azure.cli.command_modules.containerapp._clients import ContainerAppClient
    from azure.cli.command_modules.containerapp._ssh_utils import WebSocketConnection

    cli = get_default_cli()
    from azure.cli.core._profile import Profile
    if Profile(cli_ctx=cli).get_subscription()["id"] != "9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9":
        raise ValueError("unexpected Azure context")
    cmd = SimpleNamespace(cli_ctx=cli)
    app = ContainerAppClient.show(cmd, group, worker)
    if check_app is not None:
        check_app(app)
    revision = app["properties"]["latestReadyRevisionName"]
    replicas = ContainerAppClient.list_replicas(cmd, group, worker, revision)
    replica, = replicas
    detail = ContainerAppClient.get_replica(cmd, group, worker, revision, replica["name"])
    container, = detail["properties"]["containers"]
    connection = WebSocketConnection(cmd, group, worker, revision, replica["name"], container["name"], "sh")
    connection._socket.settimeout(30)
    program = _REMOTE.replace("HOST", repr(host))
    if python_executable not in ("python", "python3"):
        raise ValueError("unsupported Python executable")
    command = f"stty -echo; exec {python_executable} -u -c " + shlex.quote(program) + "\n"
    try:
        start_shell(connection, command)
    except BaseException:
        connection.disconnect()
        raise
    return connection


class ConsoleConnection:
    def __init__(self, host, worker, *, connect=socket_factory):
        match = re.fullmatch(r"(fdrt22-[a-z0-9]{6,12})-api\.[a-z0-9.-]+\.azurecontainerapps\.io", host)
        if not match or worker != match[1] + "-worker":
            raise ValueError("expected matching disposable API and worker")
        self.host, self.worker, self.connect = host, worker, connect
        self.socket = None

    def _line(self, limit):
        output = bytearray()
        while b"\n" not in output:
            frame = self.socket.recv()
            if not isinstance(frame, bytes) or not frame:
                raise OSError("console closed")
            if frame[0] == 1:
                continue
            if frame[:2] != b"\x00\x01":
                raise OSError("unexpected console channel")
            output.extend(frame[2:])
            if len(output) > limit:
                raise OSError("console response exceeds limit")
        return bytes(output)

    def request(self, method, path, body=None, headers=None):
        if (not path.startswith("/v1/collections/synthetic-t22/") or "?" in path
                or ".." in path or method not in ("GET", "POST")):
            raise ValueError("unsupported synthetic route")
        try:
            self.socket = self.connect(self.host, self.worker)
            # Wait until terminal echo is disabled before sending any delegated credential.
            for _ in range(64):
                if b"T22READY\n" in self._line(8192).replace(b"\r\n", b"\n"):
                    break
            else:
                raise OSError("console never became ready")
            message = json.dumps({"method": method, "path": path, "headers": headers or {},
                                  "body": base64.b64encode(body or b"").decode()}).encode() + b"\n"
            if len(message) > 17000000:
                raise ValueError("request exceeds limit")
            # The hosted terminal can drop large or rapidly queued input frames.
            # Keep each write small and allow its input consumer to drain.
            for start in range(0, len(message), 1024):
                self.socket.send(b"\x00\x00" + message[start:start + 1024])
                time.sleep(0.005)
        except Exception:
            self.close()
            raise OSError("private console relay unavailable") from None

    def getresponse(self):
        try:
            row = json.loads(self._line(3000000))
            body = base64.b64decode(row["body"], validate=True)
            if type(row["status"]) is not int or len(body) > 2097152:
                raise ValueError
            return SimpleNamespace(status=row["status"], read=BytesIO(body).read)
        except Exception:
            raise OSError("invalid private console response") from None

    def close(self):
        if self.socket is not None:
            self.socket.disconnect()
            self.socket = None
