#!/usr/bin/env bash
set -eu
if [[ "${1:-}" == "-m" && "${2:-}" == "local400.owner" ]]; then
    shift 2
    exec "$DUPLEX_SIM_WRAPPER" "$DUPLEX_ROOT/adapters/xvi/owner_stream.py" "$@"
fi
exec "$DUPLEX_SIM_WRAPPER" "$@"

