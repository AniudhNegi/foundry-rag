"""Validate a proposed CD action from local, independently supplied receipts."""

import argparse
import json
import os
from pathlib import Path
import stat
import sys

from .cd_promotion import validate_promotion

_INPUTS = ("request", "scan", "package", "rollback_scan", "rollback_package", "authority")
_MAX_RECEIPT = 64 * 1024


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate receipt field")
        result[key] = value
    return result


def _read_receipt(path, seen):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        identity = (info.st_dev, info.st_ino)
        if not stat.S_ISREG(info.st_mode) or identity in seen:
            raise ValueError("expected distinct regular receipt files")
        seen.add(identity)
        data = stream.read(_MAX_RECEIPT + 1)
    if not 1 <= len(data) <= _MAX_RECEIPT:
        raise ValueError("receipt exceeds size bound")
    result = json.loads(data.decode("utf-8"), object_pairs_hook=_object)
    if not isinstance(result, dict):
        raise ValueError("expected a receipt object")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in _INPUTS:
        parser.add_argument("--" + name.replace("_", "-"), required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        seen = set()
        receipts = {name: _read_receipt(getattr(args, name), seen) for name in _INPUTS}
        authority = receipts.pop("authority")
        if set(authority) != {"protected_environment", "approval", "armed_cleanup_digest"}:
            raise ValueError("invalid protected authority receipt")
        selected = validate_promotion(**receipts, **authority)
    except (OSError, ValueError, RecursionError):
        print("CD dry-run rejected the request or its evidence.", file=sys.stderr)
        return 1
    print(json.dumps({"mode": "dry_run", "action": receipts["request"]["action"],
                      "selected_digest": selected, "deployment_authorized": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
