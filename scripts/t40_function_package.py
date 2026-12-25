"""Build the exact T40 Durable Functions ZIP or split its bounded Relay frame."""
import argparse
import hashlib
import http.client
import ipaddress
import io
import json
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import zipfile


MAX_ZIP = 32 * 1024 * 1024
MAX_WIRE = 512 * 1024 * 1024
CHUNK = 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]
SHA = re.compile(r"[a-f0-9]{64}")
COMMIT = re.compile(r"[a-f0-9]{40}")


def command(*args):
    return subprocess.check_output(args, cwd=ROOT)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(commit, output):
    if not COMMIT.fullmatch(commit) or command("git", "rev-parse", "HEAD").decode().strip() != commit:
        raise ValueError("use the exact reviewed git commit")
    if output.exists():
        raise FileExistsError(output)

    def tracked(name):
        return command("git", "show", f"{commit}:{name}")

    with tempfile.TemporaryDirectory(prefix="t40-functions-") as scratch:
        root = Path(scratch)
        for name in ("host.json", "function_app.py"):
            (root / name).write_bytes(tracked(f"infra/t23-worker/{name}"))
        flags = json.loads((root / "host.json").read_text())["extensions"]["serviceBus"]
        if flags.get("maxConcurrentSessions") != 1 or flags.get("prefetchCount") != 0:
            raise ValueError("invalid session worker limits")
        paths = command("git", "ls-tree", "-r", "--name-only", "-z", commit, "src/foundry_rag")
        for raw in paths.decode().split("\0"):
            if not re.fullmatch(r"src/foundry_rag/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py", raw):
                continue
            dest = root / raw.removeprefix("src/")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(tracked(raw))
        lock = root / "requirements.txt"
        lock.write_bytes(tracked("infra/t40-staging/functions-linux.lock"))
        deps = root / ".python_packages/lib/site-packages"
        subprocess.run([
            sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check",
            "--no-cache-dir", "install", "--index-url", "https://pypi.org/simple",
            "--no-deps", "--require-hashes", "--only-binary=:all:", "--no-compile",
            "--platform", "manylinux2014_x86_64", "--platform", "manylinux_2_28_x86_64",
            "--implementation", "cp", "--python-version", "3.12", "--abi", "cp312",
            "--target", str(deps), "-r", str(lock),
        ], check=True, stdout=sys.stderr)
        objects = list(deps.rglob("*.so"))
        if not objects:
            raise ValueError("missing Linux native dependencies")
        for member in objects:
            with member.open("rb") as f:
                header = f.read(20)
            if header[:6] != b"\x7fELF\x02\x01" or int.from_bytes(header[18:20], "little") != 62:
                raise ValueError("non-amd64 dependency in worker package")
        (root / "FOUNDRY_SOURCE_COMMIT").write_text(commit + "\n")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for f in sorted(root.rglob("*")):
                name = f.relative_to(root).as_posix()
                if f.is_symlink() or "__pycache__" in name:
                    raise ValueError("unsafe package member")
                if f.is_file() and not name.startswith(".python_packages/lib/site-packages/bin/"):
                    item = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                    item.external_attr = (stat.S_IFREG | 0o644) << 16
                    z.writestr(item, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
        if not 0 < buffer.tell() <= MAX_ZIP:
            raise ValueError("Durable package exceeds the approved transport size")
        with output.open("xb") as f:
            f.write(buffer.getbuffer())


def split(source, images, package, package_size, package_sha, image_size, commit):
    """Expose neither output until the exact package pin and frame length pass."""
    if not SHA.fullmatch(package_sha) or not COMMIT.fullmatch(commit) or not (
        0 < package_size <= MAX_ZIP and 0 < image_size <= MAX_WIRE - package_size
    ):
        raise ValueError("invalid protected package pin")
    if source.is_symlink() or not source.is_file() or source.stat().st_size != image_size + package_size:
        raise ValueError("unexpected Relay frame length")
    if images.parent != package.parent:
        raise ValueError("expected one private staging directory")
    with tempfile.TemporaryDirectory(dir=images.parent, prefix=".t40-wire-") as folder:
        oi, zp = Path(folder) / "images", Path(folder) / "package"
        with source.open("rb") as src:
            for target, n in ((oi, image_size), (zp, package_size)):
                with target.open("xb") as output:
                    while n:
                        chunk = src.read(min(n, CHUNK))
                        if not chunk:
                            raise ValueError("truncated Relay frame")
                        output.write(chunk)
                        n -= len(chunk)
            if src.read(1):
                raise ValueError("trailing bytes in Relay frame")
        if digest(zp) != package_sha:
            raise ValueError("Functions package does not match the protected digest")
        with zipfile.ZipFile(zp) as bundle:
            pins = [entry for entry in bundle.infolist() if entry.filename == "FOUNDRY_SOURCE_COMMIT"]
            if len(pins) != 1 or pins[0].file_size != 41 or bundle.read(pins[0]) != (commit + "\n").encode():
                raise ValueError("Functions package belongs to a different commit")
        # Callers use a fresh, private directory; never replace an existing artifact.
        if images.exists() or package.exists() or images.is_symlink() or package.is_symlink() or images == package:
            raise FileExistsError("output already exists")
        oi.rename(images)
        zp.rename(package)


SCM_ENDPOINT_SUBNET = ipaddress.ip_network("10.53.0.64/26")


def submit_private_push(package, package_sha, run_id, expires, token_provider, *,
                        connect=http.client.HTTPSConnection, resolve=socket.getaddrinfo,
                        open_socket=socket.create_connection, clock=time.time):
    """Submit once via private SCM, never treating HTTP 202 as a healthy runtime."""
    if not re.fullmatch(r"[a-z0-9]{8,12}", run_id) or not SHA.fullmatch(package_sha):
        raise ValueError("invalid protected T40 push pins")
    if not 90 < expires - clock() <= 4 * 60 * 60:
        raise ValueError("outside private push deadline")
    if package.is_symlink() or not package.is_file():
        raise ValueError("missing private package")
    with package.open("rb") as stream:
        data = stream.read(MAX_ZIP + 1)
    if not 0 < len(data) <= MAX_ZIP or hashlib.sha256(data).hexdigest() != package_sha:
        raise ValueError("private package digest mismatch")
    # In the private publisher the shared module is independently hash-pinned
    # and downloaded alongside this script, not inferred from the registry.
    if Path(__file__).with_name("staging_names.py").is_file():
        from staging_names import names_for
    else:
        sys.path.insert(0, str(ROOT / "src"))
        from foundry_rag.staging_names import names_for
    host = names_for(run_id).function_app + ".scm.azurewebsites.net"
    ips = {ipaddress.ip_address(result[4][0]) for result in resolve(host, 443, type=socket.SOCK_STREAM)}
    if len(ips) != 1 or not all(ip in SCM_ENDPOINT_SUBNET for ip in ips):
        raise ValueError("SCM DNS did not resolve to exactly one private endpoint address")
    private_ip = str(next(iter(ips)))
    token = token_provider()
    if not 90 < expires - clock() or not re.fullmatch(r"[A-Za-z0-9_.~-]+", token):
        raise ValueError("missing identity token or insufficient time to deploy")
    connection = connect(host, timeout=75)
    # Pin the resolved private IP for this one request while retaining the
    # public SCM hostname for normal TLS certificate verification and SNI.
    def dial(address, timeout, source_address=None):
        return open_socket((private_ip, address[1]), timeout, source_address)
    connection._create_connection = dial
    try:
        connection.request("POST", "/api/publish?RemoteBuild=false&Deployer=az_cli", body=data,
                           headers={"Authorization": "Bearer " + token,
                                    "Content-Type": "application/zip", "Cache-Control": "no-cache"})
        result = connection.getresponse()
        if result.status != 202:
            raise ValueError(f"private SCM package submission returned HTTP {result.status}")
    finally:
        connection.close()


def managed_identity_token():
    return subprocess.check_output([
        "az", "account", "get-access-token", "--resource", "https://management.azure.com/",
        "--query", "accessToken", "--output", "tsv", "--only-show-errors",
    ], text=True, timeout=20).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    build_cmd = modes.add_parser("build")
    build_cmd.add_argument("commit")
    build_cmd.add_argument("output", type=Path)
    split_cmd = modes.add_parser("split")
    for name in ("source", "images", "package"):
        split_cmd.add_argument(name, type=Path)
    split_cmd.add_argument("package_size", type=int)
    split_cmd.add_argument("package_sha")
    split_cmd.add_argument("image_size", type=int)
    split_cmd.add_argument("commit")
    push_cmd = modes.add_parser("submit-private")
    push_cmd.add_argument("package", type=Path)
    push_cmd.add_argument("package_sha")
    push_cmd.add_argument("run_id")
    push_cmd.add_argument("expires", type=int)
    args = parser.parse_args()
    if args.mode == "build":
        build(args.commit, args.output)
        print(f"package-bytes={args.output.stat().st_size}")
        print(f"package-sha256={digest(args.output)}")
    elif args.mode == "submit-private":
        submit_private_push(args.package, args.package_sha, args.run_id, args.expires, managed_identity_token)
        print(f"t40-private-scm-package-accepted sha256:{args.package_sha}; runtime health unverified")
    else:
        split(args.source, args.images, args.package, args.package_size,
              args.package_sha, args.image_size, args.commit)


if __name__ == "__main__":
    main()
