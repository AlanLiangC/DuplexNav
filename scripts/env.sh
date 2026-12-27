# Source from the repository root. Keep caches and downloads on project storage.
export DUPLEX_ROOT="${DUPLEX_ROOT:-$PWD}"
# Mark runtime descendants, including detached CUDA workers that rename themselves.
# Never mark an interactive shell or the shared tmux server launched by stack.sh.
case "${0##*/}" in
    model.sh|voice.sh|recognizer.sh|geometry.sh|console.sh|bench.sh|official.sh|webcheck.sh|stopping.sh|challenge.sh)
        export DUPLEX_JOB_ROOT="$(pwd -P)"
        ;;
esac
export DUPLEX_LOCAL="${DUPLEX_LOCAL:-$DUPLEX_ROOT/.local}"
export XVI_REPO="${XVI_REPO:-$DUPLEX_LOCAL/src/xvinavbench}"
export XVI_HOME="${XVI_HOME:-$DUPLEX_LOCAL/data/XVI-Home10}"
export LIGHTNAV_ROOT="${LIGHTNAV_ROOT:-$DUPLEX_LOCAL/src/LightNav-0.5}"
export LIGHTNAV_WEIGHTS="${LIGHTNAV_WEIGHTS:-$DUPLEX_LOCAL/models/LightNav-0.5}"
if [ -z "${VISION_WEIGHTS:-}" ]; then
    export VISION_WEIGHTS=/inspire/hdd/global_public/public_models/Qwen/Qwen3.8-27B
    if [ ! -f "$VISION_WEIGHTS/model.safetensors.index.json" ]; then
        export VISION_WEIGHTS="$DUPLEX_LOCAL/models/Qwen3.8-27B"
    fi
fi
if [ -z "${TTS_WEIGHTS:-}" ]; then
    export TTS_WEIGHTS=/inspire/hdd/global_public/public_models/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice
    if [ ! -f "$TTS_WEIGHTS/model.safetensors" ]; then
        export TTS_WEIGHTS="$DUPLEX_LOCAL/models/Qwen3-TTS-12Hz-1.7B-CustomVoice"
    fi
fi
export AMPHION_ROOT="${AMPHION_ROOT:-$DUPLEX_LOCAL/src/AmphionLive}"
export DUPLEX_RUNS="${DUPLEX_RUNS:-$DUPLEX_ROOT/artifacts/runs}"
export TMPDIR="$DUPLEX_LOCAL/tmp"
export XDG_CACHE_HOME="$DUPLEX_LOCAL/cache"
export UV_CACHE_DIR="$XDG_CACHE_HOME/uv"
export UV_PYTHON_INSTALL_DIR="$DUPLEX_LOCAL/python"
export UV_LINK_MODE=hardlink
export UV_HTTP_TIMEOUT=240
export UV_SYSTEM_CERTS=true
export PIP_CACHE_DIR="$XDG_CACHE_HOME/pip"
export HF_HOME="$XDG_CACHE_HOME/huggingface"
export HF_HUB_DISABLE_TELEMETRY=1
export TORCH_HOME="$XDG_CACHE_HOME/torch"
export TRITON_CACHE_DIR="$XDG_CACHE_HOME/triton"
export TORCHINDUCTOR_CACHE_DIR="$XDG_CACHE_HOME/inductor"
export CUDA_CACHE_PATH="$XDG_CACHE_HOME/cuda"
export NUMBA_CACHE_DIR="$XDG_CACHE_HOME/numba"
export npm_config_cache="$XDG_CACHE_HOME/npm"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$XDG_CACHE_HOME/playwright}"
export PYTHONNOUSERSITE=1
export PYTHONPATH="$DUPLEX_ROOT:$XVI_REPO"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-2}"
export NO_PROXY="${NO_PROXY:-},localhost,127.0.0.1,::1"
export no_proxy="$NO_PROXY"
mkdir -p "$TMPDIR" "$XDG_CACHE_HOME" "$DUPLEX_LOCAL/logs" "$DUPLEX_LOCAL/models" "$DUPLEX_LOCAL/src" "$XVI_HOME"
export ISAAC_SIM_PATH="${ISAAC_SIM_PATH:-$DUPLEX_LOCAL/isaac-sim}"
export ISAACLAB_PATH="${ISAACLAB_PATH:-$DUPLEX_LOCAL/src/IsaacLab}"
export XVI_SIM_DEPS_DIR="${XVI_SIM_DEPS_DIR:-$DUPLEX_LOCAL/sim_deps}"
export OMNI_KIT_ALLOW_ROOT=1
export VLLM_CACHE_ROOT="$XDG_CACHE_HOME/vllm"
export VLLM_CONFIG_ROOT="$DUPLEX_LOCAL/vllm"
export TORCH_EXTENSIONS_DIR="$XDG_CACHE_HOME/torch_extensions"
export PATH="$DUPLEX_LOCAL/bin:$PATH"
if [ -f "$DUPLEX_LOCAL/license.env" ]; then . "$DUPLEX_LOCAL/license.env"; fi
export UV_LOCK_TIMEOUT=5400
export UV_CONCURRENT_DOWNLOADS=6
export UV_HTTP_RETRIES=8
