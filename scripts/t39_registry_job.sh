#!/usr/bin/env bash
# Entrypoint for separate, time-bounded T39 proof jobs. Never provisions Azure.
set +x
set -euo pipefail
umask 077

if [[ $# != 6 || "${T39_PRIVATE_REGISTRY_APPROVED:-}" != yes ]]; then
  echo 'An approved T39 registry proof and exactly six arguments are required' >&2
  exit 2
fi
mode=$1
client_id=$2
registry=$3
expires=$4
receipt=$5
receipt_digest=$6
base=$(cd -- "$(dirname -- "$0")" && pwd)
case "${FOUNDRY_STAGING_PROOF:-t39}" in
  t39) registry_pattern='^fdrt39p[a-z0-9]{8,14}$';;
  t40)
    registry_pattern='^fdrt40[a-z0-9]{8,12}$'
    # D12 cannot inherit the legacy registry spelling. An explicit exact
    # reviewed run is required for the new registry. No registry-name reverse
    # parsing or broad friendly-name regex is permitted.
    if [[ -n "${FOUNDRY_STAGING_RUN:-}" ]]; then
      expected=$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$base:$base/../src" python3 -c '
from sys import argv
try:
    from staging_names import names_for
except ModuleNotFoundError:
    from foundry_rag.staging_names import names_for
print(names_for(argv[1]).registry)
' "$FOUNDRY_STAGING_RUN")
      [[ "$registry" == "$expected" ]] || exit 2
      registry_pattern="^${expected}$"
    elif [[ "$registry" == fdrt40c41f23d12 ]]; then
      exit 2
    fi
    ;;
  *) exit 2;;
esac
if [[ ! "$mode" =~ ^(publish|readback)$ ||
      ! "$client_id" =~ ^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$ ||
      ! "$registry" =~ $registry_pattern ||
      ! "$expires" =~ ^[0-9]{10}$ ||
      ! "$receipt_digest" =~ ^sha256:[a-f0-9]{64}$ ]]; then
  echo 'T39 proof arguments do not match the isolated staging footprint' >&2
  exit 2
fi
require_window() {
  local now
  now=$(date -u +%s)
  if (( now >= expires || expires - now > 7200 )); then
    echo 'T39 proof must finish within the approved two-hour window' >&2
    return 1
  fi
}
require_window
# Verify the independent receipt before requesting a registry credential.
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$base" python3 -c '
from pathlib import Path
from sys import argv
from t39_registry_transfer import release
release(Path(argv[1]), argv[2])' "$receipt" "$receipt_digest"

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
export AZURE_CONFIG_DIR="$scratch/az"
export TMPDIR="$scratch"
config="$scratch/acr-auth.json"
host="$registry.azurecr.io"

# Do not reuse a user session or any credentials from a different Azure job.
az login --identity --client-id "$client_id" --allow-no-subscriptions --only-show-errors >/dev/null
require_window
az acr login --name "$registry" --expose-token --only-show-errors --query accessToken --output tsv |
  oras login "$host" --registry-config "$config" \
    --username 00000000-0000-0000-0000-000000000000 --password-stdin >&2
require_window

# Check the same deadline in Python before every network copy. For publish, the
# transport terminally verifies its pin first and then supplies the file on stdin.
export T39_REGISTRY_DEADLINE="$expires"
python3 "$base/t39_registry_transfer.py" --receipt "$receipt" --receipt-digest "$receipt_digest" \
  "$mode" --registry "$host" --registry-config "$config"
