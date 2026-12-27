#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-1}"
export HOME="$DUPLEX_LOCAL/model-home"
export PYTHONPATH="$DUPLEX_ROOT:$DUPLEX_LOCAL/src/MoGe:$DUPLEX_LOCAL/src/utils3d-moge"
export HF_HUB_OFFLINE=1
exec "$DUPLEX_LOCAL/envs/geometry/bin/python" -u scripts/geometry.py "$@"
