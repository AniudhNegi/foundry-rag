"""Build an allowlisted Functions source package; dependency wheels are supplied separately."""

import argparse
import hashlib
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]


def package(output, dependencies=None):
    files = [(ROOT / 'infra/t26-github/function_app.py', 'function_app.py'),
             (ROOT / 'infra/t26-github/host.json', 'host.json')]
    files.extend((p, str(p.relative_to(ROOT / 'src'))) for p in sorted((ROOT / 'src/foundry_rag').glob('*'))
                 if p.is_file() and p.suffix in {'.py', '.js'})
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
