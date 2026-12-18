#!/usr/bin/env bash
# Build only from a checked-out, reviewed source revision and public pinned weights.
set -eu
rev=${1:-HEAD}
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
base=https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/eeed17e3bfc6fa06a790f2d12a9501fec587fccf
python3 scripts/package_t22.py "$out/foundry-t22.pyz" --revision "$rev"
git show "${rev}:infra/release/Dockerfile" > "$out/Dockerfile"
# The optional cache is local and untrusted. Verify every byte before it enters Docker.
if [ -n "${T39_MODEL_CACHE:-}" ]; then
  cp "$T39_MODEL_CACHE/model.onnx" "$T39_MODEL_CACHE/tokenizer.json" "$out/"
else
  curl -fsSL --retry 2 --max-time 180 "$base/onnx/model.onnx" -o "$out/model.onnx"
  curl -fsSL --retry 2 --max-time 90 "$base/tokenizer.json" -o "$out/tokenizer.json"
fi
(cd "$out" && shasum -a 256 -c <<'HASHES'
5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a  model.onnx
d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66  tokenizer.json
HASHES
)
# Keep model bytes out of API/worker build contexts and image layers.
mkdir "$out/service"
cp "$out/Dockerfile" "$out/foundry-t22.pyz" "$out/service/"
for role in api worker reranker; do
  context=$out/service
  if [ "$role" = reranker ]; then context=$out; fi
  docker build --platform linux/amd64 --target "$role" --tag "foundry-t39:$role" "$context"
done
opts=(--rm -i --platform linux/amd64 --network none --read-only)
docker run "${opts[@]}" --entrypoint python3 foundry-t39:api - /app/foundry-t22.pyz < scripts/check_t22_image.py
docker run "${opts[@]}" foundry-t39:worker --help
docker run "${opts[@]}" --entrypoint python3 foundry-t39:reranker - < scripts/check_t39_reranker_image.py
for role in api worker reranker; do
  docker image inspect "foundry-t39:$role" --format '{{.RepoTags}} {{.Os}}/{{.Architecture}} {{.Id}}'
done
