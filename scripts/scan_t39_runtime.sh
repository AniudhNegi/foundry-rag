#!/usr/bin/env bash
# Check every locally built image with one updated database; fail closed on scan or policy failure.
set -eu
scanner=$1
export GRYPE_CHECK_FOR_APP_UPDATE=false
export GRYPE_DB_AUTO_UPDATE=false
"$scanner" db update
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
failed=0
for role in api worker reranker; do
  name="foundry-t39:$role"
  id=$(docker image inspect "$name" --format '{{.Id}}')
  "$scanner" "docker:$name" -o json > "$out/$role.json"
  test "$(docker image inspect "$name" --format '{{.Id}}')" = "$id"
  if ! python3 - "$out/$role.json" "$role" "$id" <<'PY'
from collections import Counter
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    report = json.load(stream)
matches = report["matches"]
if report.get("source") is None or not isinstance(matches, list):
    raise ValueError("scanner did not return image evidence")
counts = Counter(row["vulnerability"]["severity"].lower() for row in matches)
print(sys.argv[2], sys.argv[3], dict(sorted(counts.items())))
for row in matches:
    vuln = row["vulnerability"]
    if vuln["severity"].lower() in ("critical", "high"):
        artifact = row["artifact"]
        print("blocking advisory:", vuln["id"], artifact["name"], artifact["version"],
              "fix:", vuln.get("fix", {}).get("versions", []))
sys.exit(1 if counts["critical"] or counts["high"] else 0)
PY
  then
    failed=1
  fi
done
exit "$failed"
