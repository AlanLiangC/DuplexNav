#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export PATH="$DUPLEX_LOCAL/envs/core/bin:$PATH"
export XVI_MODEL_PYTHON="$DUPLEX_LOCAL/envs/core/bin/python"
export PORT="${DUPLEX_PORT:-7861}"
export DUPLEX_SIM_GPUS="${DUPLEX_SIM_GPUS:-0}"
if [[ "${1:-}" == "url" ]]; then
    exec python -m gateway.local_client url
fi
if [ ! -f web/dist/index.html ]; then
    (cd web && npm run build)
fi
exec python -m uvicorn gateway.app:create_app --factory --host 127.0.0.1 --port "$PORT" \
     --ws-max-size 262144 --ws-max-queue 24 --no-access-log --no-server-header --workers 1

