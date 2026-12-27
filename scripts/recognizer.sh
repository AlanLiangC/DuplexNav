#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export CUDA_VISIBLE_DEVICES="${RECOGNIZER_GPU:-7}"
export HOME="$DUPLEX_LOCAL/model-home"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export TRANSFORMERS_VERBOSITY=error
export PYTHONPATH="$DUPLEX_ROOT"
exec "$DUPLEX_LOCAL/envs/recognizer/bin/python" -u scripts/recognizer.py --port "${RECOGNIZER_PORT:-8766}" "$@"

