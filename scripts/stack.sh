#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
exec "$DUPLEX_LOCAL/envs/core/bin/python" scripts/stack.py "$@"
