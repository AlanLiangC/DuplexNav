#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export PATH="$DUPLEX_LOCAL/envs/core/bin:$PATH"
export XVI_MODEL_PYTHON="$DUPLEX_LOCAL/envs/core/bin/python"
exec python -u -m evaluation.runner "$@"
