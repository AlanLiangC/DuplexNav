#!/usr/bin/env bash
# Keep shutdown usable even when the model environments or the API are down.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
for python in /usr/bin/python3 .local/envs/core/bin/python python3; do
    if command -v "$python" >/dev/null 2>&1; then
        exec "$python" -I -B scripts/kill.py "$@"
    fi
done
echo '需要 Linux 和 Python 3。' >&2
exit 1
