#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export HOME="$DUPLEX_LOCAL/sim_home/probe"
mkdir -p "$HOME" artifacts/verification
export PATH="$DUPLEX_LOCAL/envs/core/bin:$PATH"
export XVI_MODEL_PYTHON="$DUPLEX_LOCAL/envs/core/bin/python"
export XVI_RANDOM_SEED="${XVI_RANDOM_SEED:-42}"
: "${ACCEPT_EULA:?Review NVIDIA terms first. See README.}"
: "${OMNI_KIT_ACCEPT_EULA:?Review NVIDIA terms first. See README.}"
cd "$XVI_REPO"
exec xvinavbench-server --home "$XVI_HOME" run "$@"
