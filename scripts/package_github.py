"""Build an allowlisted Functions source package; dependency wheels are supplied separately."""

import argparse
import hashlib
import re
import subprocess
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]


def package(output, dependencies=None):
    files = [(ROOT / 'infra/t26-github/function_app.py', 'function_app.py'),
             (ROOT / 'infra/t26-github/host.json', 'host.json')]
    # Only tracked source files, with their package-relative paths intact.
    paths = subprocess.check_output(['git', 'ls-files', '-z', 'src/foundry_rag'], cwd=ROOT)
    for name in sorted(filter(None, paths.decode().split('\0'))):
        if not (re.fullmatch(r"src/foundry_rag/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py", name)
                or name in {'src/foundry_rag/foundry_flow.js', 'src/foundry_rag/t22_signin.js'}):
            continue
        path = ROOT / name
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(ROOT / 'src/foundry_rag'):
            raise ValueError('expected a regular tracked source file')
        files.append((path, path.relative_to(ROOT / 'src').as_posix()))
    if dependencies is not None:
        dependencies = Path(dependencies).resolve()
        files.extend((p, '.python_packages/lib/site-packages/' + str(p.relative_to(dependencies)))
                     for p in sorted(dependencies.rglob('*')) if p.is_file() and not p.is_symlink()
                     and '__pycache__' not in p.parts and p.suffix != '.pyc')
    output = Path(output)
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for path, name in files:
            archive.write(path, name)
    return hashlib.sha256(output.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output')
    parser.add_argument('--dependencies')
    args = parser.parse_args()
    print(package(args.output, args.dependencies))


if __name__ == '__main__':
    main()
