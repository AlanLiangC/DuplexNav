#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
export HOME="$DUPLEX_LOCAL/sim_home/probe"
report="${DUPLEX_VERIFICATION:-$DUPLEX_ROOT/artifacts/verification}"
mkdir -p "$HOME" "$report"
export PATH="$DUPLEX_LOCAL/envs/core/bin:$PATH"
export XVI_MODEL_PYTHON="$DUPLEX_LOCAL/envs/core/bin/python"
rm -f "$DUPLEX_LOCAL/doctor.json"
: "${ACCEPT_EULA:?Review NVIDIA terms first. See README.}"
: "${OMNI_KIT_ACCEPT_EULA:?Review NVIDIA terms first. See README.}"
nvidia-smi --query-gpu=index,name,driver_version,memory.total,memory.used,utilization.gpu --format=csv > "$report/hardware.csv"
xvinavbench-server --home "$XVI_HOME" doctor 2>&1 | tee "$report/doctor.log"
temp=$(mktemp -d)
trap 'rm -f "$temp/tasks.csv"; rmdir "$temp"' EXIT
xvinavbench-server --home "$XVI_HOME" list --csv "$temp/tasks.csv" 2>&1 | tee "$report/list.log"
cp "$temp/tasks.csv" "$report/tasks.csv"
python -m evaluation.catalog --sdk-csv "$report/tasks.csv" | tee "$report/catalog.log"
python scripts/versions.py > "$report/versions.log"
python - "$report" <<'PY'
from evaluation.catalog import catalog
from memory.journal import save
import csv,os,sys,time
from pathlib import Path
target=Path(os.environ['DUPLEX_LOCAL'])
save(target/"doctor.json",dict(verified=True,release=catalog()["release"],time=time.time(),fingerprint=catalog()["fingerprint"]))
with (Path(sys.argv[1])/"hardware.csv").open() as f:
    save(target/"hardware.json",list(csv.DictReader(f)))
PY
