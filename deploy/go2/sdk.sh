#!/bin/bash
# Build only the Go2 collector's Python dependencies. No network, sudo or system pip.
set -euo pipefail
umask 077
python=$1
runtime=$2
cache="$PWD/sdk-cache"
awk '{print $1 "  sdk-cache/" $2}' sdk.lock | sha256sum -c -
"$python" - <<'PY'
import sys
if sys.version_info < (3, 8):
    raise SystemExit("SDK_PYTHON requires Python >= 3.8")
try:
    import numpy, cv2
except ImportError as exc:
    raise SystemExit("SDK_PYTHON 缺少可用的 NumPy 或 OpenCV。请先核对 orin.env 和机载包。%s" % exc)
PY

build=$(mktemp -d "$PWD/sdk-build.XXXXXXXX")
trap '"$python" -c "import shutil,sys; shutil.rmtree(sys.argv[1])" "$build"' EXIT
mkdir -p "$build/unitree" "$build/tools"
tar -xzf "$cache/unitree-sdk2.tar.gz" --strip-components=1 -C "$build/unitree"
# Preserve the SDK's existing Cyclone DDS installation when the Python bindings already work.
if [[ ! -d "$runtime/dds" ]] && "$python" -c 'from importlib.metadata import version; import cyclonedds,sys; sys.exit(version("cyclonedds") != "0.10.2")' 2>/dev/null; then
  echo '使用现有 Cyclone DDS Python 0.10.2'
  bindings=()
else
  for tool in cmake cc make; do
    if ! command -v "$tool" >/dev/null; then
      echo "缺少 $tool。请在 Orin 安装 build-essential cmake python3-dev 后重试。" >&2
      exit 1
    fi
  done
  "$python" - <<'PY'
import sysconfig
from pathlib import Path
header = Path(sysconfig.get_path("include")) / "Python.h"
if not header.is_file():
    raise SystemExit("缺少 %s，请安装与 SDK_PYTHON 相符的 python3-dev。" % header)
PY
  echo '在 Orin 用户目录编译 Cyclone DDS 0.10.5 和 Python 绑定 0.10.2，首次构建需要几分钟。'
  mkdir -p "$build/core"
  tar -xzf "$cache/cyclonedds-c.tar.gz" --strip-components=1 -C "$build/core"
  export CYCLONEDDS_HOME="$runtime/dds"
  cmake -S "$build/core" -B "$build/out" -DCMAKE_INSTALL_PREFIX="$CYCLONEDDS_HOME" \
    -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_BUILD_TYPE=Release -DENABLE_SHM=OFF -DBUILD_DDSPERF=OFF -DBUILD_TESTING=OFF
  cmake --build "$build/out" --parallel 2 --target install |
    awk '/^\[ *[0-9]+%\]/ {n=substr($0,2,3)+0; if (n>=next_pct) {print "Cyclone DDS " n "%"; fflush(); next_pct=n+10}}'
  bindings=("$cache/cyclonedds-0.10.2.tar.gz" "$cache/typing_extensions-4.12.2-py3-none-any.whl")
fi
for whl in setuptools-69.5.1 wheel-0.42.0 pip-24.3.1; do
  "$python" -m zipfile -e "$cache/$whl-py3-none-any.whl" "$build/tools"
done
# No CLI extras or PyPI OpenCV. Use Jetson's existing cv2 and numpy.
PYTHONPATH="$build/tools${PYTHONPATH:+:$PYTHONPATH}" "$python" -m pip --isolated install \
  --disable-pip-version-check --no-cache-dir --no-index --no-deps --no-build-isolation \
  --no-compile --upgrade --target "$runtime/site" "$build/unitree" "${bindings[@]}"
