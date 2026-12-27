#!/usr/bin/env bash
# New synthetic inputs, fixed offsets. No execution or microphone connection.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export HOME="$DUPLEX_LOCAL/model-home" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
voice="${1:?Select one of the speakers in configs/voice-challenge.json}"
tag="${2:-s42}"
[[ "$tag" =~ ^[a-zA-Z0-9_-]{1,24}$ ]] || exit 2
export CUDA_VISIBLE_DEVICES="${CHALLENGE_GPU:-0}"
core="$DUPLEX_LOCAL/envs/core/bin/python"
phases=$("$core" - "$voice" <<'PY'
import json,sys
plan=json.load(open("configs/voice-challenge.json"))
if sys.argv[1] not in [*plan["development_voices"],plan["validation_voice"]]:
    raise SystemExit("speaker not in panel")
print(*plan["offset_ms"])
PY
)
read -ra phase <<< "$phases"
v="$PWD/artifacts/verification"
out="$v/mandarin-$tag"
mkdir -p "$out"
if [ ! -f "$v/challenge-$voice/index.json" ]; then
    "$DUPLEX_LOCAL/envs/stimuli/bin/python" -u scripts/stimuli.py --challenge --speaker "$voice"
fi
if [[ -n "${CHALLENGE_FROZEN:-}" ]]; then
    # Only point this to trusted, locally created source snapshots.
    [[ -f "$CHALLENGE_FROZEN/brain/intents.py" ]] || exit 2
    export PYTHONPATH="$CHALLENGE_FROZEN:$PYTHONPATH"
fi
for room in clean noise; do
    dst="$out/$voice-$room.json"
    if [[ -f "$dst" ]]; then
        echo "Results already exist at $dst. Pass a new tag to repeat." >&2
        exit 2
    fi
    opt=()
    [[ "$room" == noise ]] && opt+=(--noise)
    "$DUPLEX_LOCAL/envs/recognizer/bin/python" -u scripts/asr_robustness.py \
        --methods consensus --phase "${phase[@]}" --data "challenge-$voice" "${opt[@]}" --out "$dst"
done
