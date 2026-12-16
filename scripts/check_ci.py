"""Check Python formatting and syntax without dependencies."""

from pathlib import Path
import ast


def main():
    files = sorted(
        path
        for directory in ("src", "tests", "scripts")
        for path in Path(directory).rglob("*.py")
    )
    failures = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        if not text.endswith("\n"):
            failures.append(f"{path}: missing final newline")
        for index, line in enumerate(text.splitlines(), 1):
            if line != line.rstrip() or "\t" in line[: len(line) - len(line.lstrip())]:
                failures.append(f"{path}:{index}: trailing whitespace or tab indent")
        try:
            ast.parse(text, filename=str(path))
        except SyntaxError as error:
            failures.append(f"{path}:{error.lineno}: {error.msg}")
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
