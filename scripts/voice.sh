#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export HOME="$DUPLEX_LOCAL/model-home"
export PATH="$DUPLEX_LOCAL/envs/voice/bin:$PATH"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export CUDA_VISIBLE_DEVICES="${VOICE_GPU:-6}"
export PYTHONPATH="$AMPHION_ROOT/model_serving"
export XDG_CONFIG_HOME="$DUPLEX_LOCAL/config" XDG_DATA_HOME="$DUPLEX_LOCAL/share"
mkdir -p "$HOME"
cd "$AMPHION_ROOT/model_serving"
if [ "${1:-}" = check ]; then
  exec python scripts/check_env.py --checkpoint weights/amphionlive-9b
fi
# Batched native server keeps the optional call recorder disabled by default.
# The scheduler receipt is the answer to this turn. Waiting for a separate
# native reply can defer the verified result past the next user turn.
exec python -u -m amphionlive1.batched_server \
   --checkpoint weights/amphionlive-9b --host 127.0.0.1 --port "${VOICE_PORT:-8765}" \
   --talker-mode thread --talker-procs 1 --max-sessions 1 --max-slots "${VOICE_SLOTS:-12288}" \
   --user-asr --asr-language "${VOICE_LANGUAGE:-zh-CN}" --asr-final-ms "${VOICE_FINAL_MS:-640}" \
   --continuation --force-yield-after 0.55 --no-memory-tool \
   --no-hold-result-until-turn-answered "$@"

