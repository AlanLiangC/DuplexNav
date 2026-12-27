#!/usr/bin/env bash
# All inference listeners are private to the GPU host.
set -eu
cd "$(dirname "$0")/.."
source scripts/env.sh
export HOME="$DUPLEX_LOCAL/model-home"
mkdir -p "$HOME"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1
export TOKENIZERS_PARALLELISM=false
export VLLM_WORKER_MULTIPROC_METHOD=spawn
export VLLM_LOGGING_LEVEL="${VLLM_LOGGING_LEVEL:-INFO}"
export CUDA_DEVICE_ORDER=PCI_BUS_ID
export RAY_TMPDIR="$DUPLEX_LOCAL/tmp/ray"
export VLLM_RPC_BASE_PATH="/dev/shm/duplex-vllm-${UID}"
mkdir -p -m 700 "$VLLM_RPC_BASE_PATH"
export XDG_CONFIG_HOME="$DUPLEX_LOCAL/config"
export XDG_DATA_HOME="$DUPLEX_LOCAL/share"
export PATH="$DUPLEX_LOCAL/envs/infer/bin:$PATH"
export PYTHONPATH="$DUPLEX_ROOT"
export LD_LIBRARY_PATH="${NVSHMEM_DIR:-/usr/lib/x86_64-linux-gnu/nvshmem/12}:${LD_LIBRARY_PATH:-}"
case "$1" in
nav)
    export CUDA_VISIBLE_DEVICES="${NAV_GPU:-7}"
    exec lightnav-serve --host 127.0.0.1 --port "${NAV_PORT:-8050}" --task vlnce \
      --model_path "$LIGHTNAV_WEIGHTS" --backend "${NAV_BACKEND:-vllm_local}" \
      --gpu_memory_utilization "${NAV_MEMORY:-0.76}" --max_model_len 8192 \
      --max_batch_size "${NAV_BATCH:-12}" --max_wait_ms 5
    ;;
vision)
    export CUDA_VISIBLE_DEVICES="${VISION_GPUS:-4,5}"
    WEIGHTS="${VISION_WEIGHTS:-/inspire/hdd/global_public/public_models/Qwen/Qwen3.8-27B}"
    exec vllm serve "$WEIGHTS" --served-model-name duplex-vision --host 127.0.0.1 \
      --port "${VISION_PORT:-8060}" --tensor-parallel-size "${VISION_TP:-2}" \
      --max-model-len 8192 --max-num-seqs 12 --gpu-memory-utilization "${VISION_MEMORY:-0.82}" \
      --limit-mm-per-prompt '{"image":3,"video":0}'
    ;;
*) echo 'Use nav or vision' >&2; exit 1 ;;
esac

