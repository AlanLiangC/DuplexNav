#!/usr/bin/env bash
# Three independent G1+ batches with an identical policy snapshot.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export PATH="$DUPLEX_LOCAL/envs/core/bin:$PATH"
tag="${1:-s42}"
gpus=("${2:-0}" "${3:-1}" "${4:-2}")
arms=(direct staged verified)
for group in "${gpus[@]}"; do
  [[ "$group" =~ ^[0-9]+(,[0-9]+)*$ ]] || { echo "Expected three groups of GPU indices" >&2; exit 2; }
done
python -m evaluation.stopping prepare --tag "$tag"
out="artifacts/verification/stopping-$tag"
roots="${DUPLEX_RUNS:-$PWD/artifacts/runs}/home10_eval"
pids=()
stop_groups() {
  for pid in "${pids[@]}"; do
    kill -TERM "$pid" 2>/dev/null || true
  done
  wait || true
  exit 130
}
trap stop_groups INT TERM
for i in 0 1 2; do
  arm="${arms[$i]}"
  echo "$arm GPUs ${gpus[$i]}"
  bash scripts/bench.sh resume "$roots/stop-$arm-$tag" --gpus "${gpus[$i]}" >"$out/$arm.log" 2>&1 &
  pids+=("$!")
done
failed=0
for pid in "${pids[@]}"; do
  wait "$pid" || failed=1
done
if [[ "$failed" -ne 0 ]]; then
  echo "Inspect $out/*.log and the workers before resuming any interrupted arm." >&2
  exit 1
fi
python -m evaluation.stopping report --tag "$tag"

