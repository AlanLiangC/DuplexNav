#!/usr/bin/env bash
# Capture package versions inside each designated environment. Local SDK wheels,
# source installs and shared CUDA/tensor libraries are recorded separately.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
folder="${1:-configs/locks}"
mkdir -p "$folder"
for name in core infer voice recognizer stimuli geometry sim; do
  env="$DUPLEX_LOCAL/envs/$name"
  if [[ $name = sim ]]; then
    env="$DUPLEX_LOCAL/envs/core"
    paths=("$XVI_SIM_DEPS_DIR")
  else
    paths=("$env"/lib/python*/site-packages)
  fi
  [[ ${#paths[@]} = 1 && -d ${paths[0]} ]]
  temp=$(mktemp "$TMPDIR/freeze-XXXXXXXX")
  uv pip freeze --python "$env/bin/python" --path "${paths[0]}" > "$temp"
  # Keep this file portable. Only expected editable/path packages are removed.
  grep -Ev '^(xvinavbench-(server|client)|nemo-toolkit) @ file:|^-e file:.*/LightNav-0.5$' "$temp" > "$folder/$name.txt"
  if grep -vE '^[a-zA-Z0-9._-]+==[a-zA-Z0-9._+-]+$' "$folder/$name.txt"; then
    echo "Unexpected dependency in $name. Register the exact source revision first." >&2
    exit 1
  fi
  rm "$temp"
done
"$DUPLEX_LOCAL/envs/core/bin/python" scripts/versions.py >/dev/null
cp "$DUPLEX_LOCAL/services.json" "$folder/upstream.json"
