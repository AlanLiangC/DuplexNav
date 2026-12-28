#!/usr/bin/env bash
# The production gateway must be up for the online suites. All writes stay local.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
suite="${1:-console}"
export DUPLEX_BASE_URL="http://127.0.0.1:${DUPLEX_PORT:-7861}"
export SCREENSHOTS="${SCREENSHOTS:-$DUPLEX_ROOT/artifacts/verification/web}"
export SPEECH_DIR="${SPEECH_DIR:-$DUPLEX_ROOT/artifacts/verification/speech}"
mkdir -p "$SCREENSHOTS"
suite_file="$suite"
case "$suite" in
  console|go2|device-check|abotn) ;;
  abotn-live) export DUPLEX_ABOTN_LIVE=1; suite_file=abotn;;
  archives) export DUPLEX_ARCHIVES=1; suite_file=console;;
  isolated)
    export DUPLEX_RUNS="$DUPLEX_ROOT/artifacts/verification/isolated"
    export DUPLEX_PORT="${ISOLATED_PORT:-7862}" LIGHTNAV_URL="ws://127.0.0.1:17999"
    export DUPLEX_BASE_URL="http://127.0.0.1:$DUPLEX_PORT" DUPLEX_ISOLATED=1
    bash scripts/console.sh > "$DUPLEX_LOCAL/logs/isolated.log" 2>&1 &
    server=$!
    trap 'kill "$server" 2>/dev/null || true; wait "$server" || true' EXIT
    for ((i=0;i<100;i++)); do
      kill -0 "$server"
      if [[ $(curl --noproxy '*' -s -o /dev/null -w "%{http_code}" "$DUPLEX_BASE_URL/v1/health") = 401 ]]; then break; fi
      sleep 0.25
    done
    ;;
  live) export DUPLEX_LIVE=1;;
  spatial) export DUPLEX_SPATIAL=1;;
  focus) export DUPLEX_FOCUS=1;;
  opening) export DUPLEX_OPENING=1;;
  typing) export DUPLEX_TYPING=1;;
  visit) export DUPLEX_VISIT=1;;
  evidence) : "${DUPLEX_EVIDENCE_RUN:?Specify the ID of a completed visit with paired evidence}";;
  preview) suite_file=opening;;
  paired) export DUPLEX_PAIRED=1;;
  mandarin) export DUPLEX_MANDARIN=1;;
  speech) export DUPLEX_SPEECH=1;;
  disconnect) export DUPLEX_DISCONNECT=1;;
  rejoin) : "${DUPLEX_REJOIN:?Specify the ID of the interrupted 288 trial}";;
  capture) cd web; exec node tests/capture.mjs --more;;
  *) echo "usage: bash scripts/webcheck.sh console|go2|abotn|abotn-live|device-check|archives|isolated|live|spatial|preview|opening|typing|visit|evidence|focus|disconnect|speech|paired|mandarin|rejoin|capture" >&2; exit 2;;
esac
shift || true
cd web
npx --no-install playwright test "tests/$suite_file.spec.ts" \
    --output "$DUPLEX_LOCAL/tmp/browser-$suite" "$@"
