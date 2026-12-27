#!/usr/bin/env bash
# Prepare only the requested components. Storage is scoped by DUPLEX_LOCAL.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
mkdir -p "$DUPLEX_LOCAL/bin" "$DUPLEX_LOCAL/envs"
mainpy="$DUPLEX_LOCAL/envs/core/bin/python"
locks="$DUPLEX_ROOT/configs/locks"
: "${DUPLEX_TORCH_MODE:=portable}"

create_python() {
    local name=$1 version=$2
    target="$DUPLEX_LOCAL/envs/$name"
    py="$target/bin/python"
    if [[ ! -x "$py" ]]; then
        uv venv --python "$version" "$target"
    fi
    "$py" -c "import platform;assert platform.python_version()=='$version',platform.python_version()"
}
install_locked() {
    uv pip install --python "$py" --no-deps --build-constraint configs/build-constraints.txt "$@"
}
setup_core() {
    create_python core 3.11.17
    "$py" scripts/sources.py xvinavbench
    install_locked -r "$locks/core.txt" "$XVI_REPO"/dist/xvinavbench_{client,server}-0.1.1-py3-none-any.whl
    uv pip check --python "$py"
}
setup_data() {
    "$mainpy" scripts/fetch.py data
    cd "$XVI_HOME"
    if [[ ! -f .duplex-extracted ]] || ! cmp -s SHA256SUMS .duplex-extracted; then
        unzip -oq home10_annotations_data.zip
        unzip -oq home10_development_assets.zip
        tar -xzf home10_runtime_assets.tar.gz
        cp SHA256SUMS .duplex-extracted
    fi
    cd "$DUPLEX_ROOT"
}
setup_media() {
    if command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null; then return; fi
    "$mainpy" scripts/fetch_media.py
    command -v ffmpeg
    command -v ffprobe
}
setup_sim() {
    [[ "${ACCEPT_EULA:-}" == Y && "${OMNI_KIT_ACCEPT_EULA:-}" == YES ]] || {
        echo "Read and accept the NVIDIA license first. See README." >&2
        return 1
    }
    "$mainpy" scripts/sources.py IsaacLab
    if [[ ! -x "$ISAAC_SIM_PATH/python.sh" ]]; then
        "$mainpy" scripts/fetch_sim.py
    fi
    grep -q '^5.1.0' "$ISAAC_SIM_PATH/VERSION"
    py="$mainpy"
    install_locked --target "$XVI_SIM_DEPS_DIR" -r "$locks/sim.txt"
    setup_media
}
setup_infer() {
    "$mainpy" scripts/sources.py LightNav-0.5
    create_python infer 3.11.17
    install_locked -r "$locks/infer.txt" -e "$LIGHTNAV_ROOT"
    if [[ "${DUPLEX_SYSTEM_CUDA:-0}" != 1 ]]; then install_locked -r "$locks/cu128.txt"; fi
    "$py" -c "import torch,torchvision,transformers,vllm;print('inference',torch.__version__,vllm.__version__)"
    test -x "$target/bin/lightnav-serve"
}
setup_tensor() {
    local name=$1
    create_python "$name" 3.12.12
    local site="$target/lib/python3.12/site-packages"
    if [[ "$DUPLEX_TORCH_MODE" == host ]]; then
        local host="${DUPLEX_TORCH_SITE:-/root/miniconda3/envs/py312torch210cu126/lib/python3.12/site-packages}"
        test -d "$host/torch" || { echo "Missing host torch at $host" >&2; return 1; }
        if [[ ! -e "$site/host.pth" ]]; then printf '%s\n' "$host" >"$site/zz-host.pth"; fi
    elif [[ "$DUPLEX_TORCH_MODE" == portable ]]; then
        if [[ -e "$site/zz-host.pth" || -e "$site/host.pth" ]]; then
            echo "This venv uses host torch. Use DUPLEX_TORCH_MODE=host or choose a new DUPLEX_LOCAL." >&2
            return 1
        fi
        install_locked --index-url https://download.pytorch.org/whl/cu126 \
            torch==2.10.0+cu126 torchvision==0.25.0+cu126 torchaudio==2.10.0+cu126
        # Keep distinct package pins in each model environment.
        local add
        add=$(mktemp)
        awk -F'==' 'NR==FNR {a[$1]=1; next} !a[$1]' "$locks/$name.txt" "$locks/tensor.txt" > "$add"
        install_locked -r "$locks/cu126.txt" -r "$add"
        rm "$add"
    else
        echo 'DUPLEX_TORCH_MODE must be portable or host.' >&2
        return 1
    fi
    install_locked -r "$locks/$name.txt"
    "$py" -c "import torch,torchaudio,torchvision; assert torch.__version__=='2.10.0+cu126',torch.__version__"
}
setup_voice() {
    "$mainpy" scripts/sources.py AmphionLive AmphionLive/model_serving/third_party/dots.tts Speech-097dfe9e2f
    setup_tensor voice
    install_locked "$DUPLEX_LOCAL/src/Speech-097dfe9e2f"
    local weights="$AMPHION_ROOT/model_serving/weights"
    if [[ ! -e "$weights" && ! -L "$weights" ]]; then ln -s "$DUPLEX_LOCAL/models" "$weights"; fi
    [[ "$weights" -ef "$DUPLEX_LOCAL/models" ]] || { echo "Check $weights" >&2; return 1; }
}
setup_models() {
    "$mainpy" scripts/fetch.py nav brain talker asr asr_zh moge
    if [[ ! -s "$VISION_WEIGHTS/model.safetensors.index.json" ]]; then "$mainpy" scripts/fetch.py vision; fi
    if [[ ! -s "$TTS_WEIGHTS/model.safetensors" ]]; then "$mainpy" scripts/fetch.py stimuli; fi
    "$mainpy" scripts/verify_models.py
}
setup_component() {
    case "$1" in
      core) setup_core ;;
      sim) setup_sim ;;
      media) setup_media ;;
      data) setup_data ;;
      infer) setup_infer ;;
      voice) setup_voice ;;
      geometry) "$mainpy" scripts/sources.py MoGe utils3d-moge; setup_tensor geometry ;;
      recognizer|stimuli) setup_tensor "$1" ;;
      web) (cd web; npm ci --no-audit --no-fund; npm run build) ;;
      chromium) (cd web; npx --no-install playwright install chromium --only-shell) ;;
      models) setup_models ;;
      doctor) bash scripts/doctor.sh ;;
      all) for item in core data sim infer geometry voice recognizer stimuli models web doctor; do setup_component "$item"; done ;;
      *) echo "usage: $0 core|data|sim|media|infer|geometry|voice|recognizer|stimuli|models|web|chromium|doctor|all [...]" >&2; return 2 ;;
    esac
}
if [[ $# -eq 0 ]]; then setup_component help; fi
for item in "$@"; do setup_component "$item"; done
