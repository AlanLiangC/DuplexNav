#!/usr/bin/env bash
# GPU-side operations. Never send an access key to an unverified port.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ${1:-} == clone ]]; then
    host=${2:-gpu-nav}
    if [[ ! $host =~ ^[a-zA-Z0-9_][a-zA-Z0-9@._-]*$ ]]; then
        echo '请提供 Mac 上的 SSH 别名或 用户名@镜像主机' >&2
        exit 2
    fi
    printf 'git clone -- %q DuplexNav\n' "$host:$(git rev-parse --show-toplevel)"
    exit
fi
source scripts/env.sh
py="$DUPLEX_LOCAL/envs/core/bin/python"
case ${1:-status} in
  up)
    (cd web && npm run build)
    NAV_MEMORY="${NAV_MEMORY:-0.40}" bash scripts/stack.sh up nav vision console
    "$py" scripts/go2_smoke.py status ;;
  status)
    bash scripts/stack.sh status nav vision console
    "$py" scripts/go2_smoke.py status ;;
  url)
    login=$(bash scripts/console.sh url)
    printf '%s&page=go2\n' "$login" ;;
  smoke)
    # Never pair with the operator's console. Separate all run state, reuse model ports.
    temp=$(mktemp -d "$DUPLEX_LOCAL/tmp/go2-XXXXXXXX")
    port=${GO2_TEST_PORT:-17863}
    export PYTHONPATH="$DUPLEX_ROOT/deploy/go2/websockets-13.1-py3-none-any.whl:$PYTHONPATH"
    export DUPLEX_LOCAL="$temp" DUPLEX_PORT="$port"
    DUPLEX_RUNS="$temp/runs" PYTHONPATH="$DUPLEX_ROOT:$XVI_REPO" "$py" -m uvicorn gateway.app:create_app \
      --factory --host 127.0.0.1 --port "$port" --ws-max-size 262144 --no-access-log > "$temp/server.log" 2>&1 &
    server=$!
    cleanup() {
      kill "$server" 2>/dev/null || true
      wait "$server" || true
      rm -f "$temp/console.key"
    }
    trap cleanup EXIT
    for ((i=0;i<100;i++)); do
      if ! kill -0 "$server" 2>/dev/null; then tail -10 "$temp/server.log"; exit 1; fi
      if curl --noproxy '*' -s --max-time 1 -o /dev/null "http://127.0.0.1:$port/v1/health"; then break; fi
      sleep 0.2
    done
    kill -0 "$server"
    "$py" scripts/go2_smoke.py smoke ;;
  *) echo 'bash scripts/go2.sh up | status | url | clone [ssh-host] | smoke'; exit 2 ;;
esac
