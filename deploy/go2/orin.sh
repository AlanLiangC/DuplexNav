#!/bin/bash
# All local settings survive package upgrades. No root privileges required.
set -eo pipefail
umask 077
conf="$HOME/.config/duplexnav-go2"
base="$HOME/.local/share/duplexnav-go2"
revision_file="$base/REVISION"
runtime="$base/sdk2"
action=${1:-help}
if [[ $action == install || $action == sdk ]]; then
  printf '%s\n' unknown > "$revision_file"
  mkdir -p "$conf"
  [[ -f "$conf/orin.env" ]] || cp orin.example "$conf/orin.env"
  echo "设置目录 $conf"
fi
SDK_PYTHON=/usr/bin/python3
ROS_PYTHON=/usr/bin/python3
if [[ -r /opt/ros/foxy/setup.bash ]]; then source /opt/ros/foxy/setup.bash || echo 'Foxy 初始化失败，雷达显示可能不可用' >&2; fi
if [[ -r "$conf/orin.env" ]]; then source "$conf/orin.env"; fi
if [[ -n $UNITREE_SETUP ]]; then source "$UNITREE_SETUP" || echo 'ROS 工作区初始化失败，请检查 UNITREE_SETUP' >&2; fi
if [[ $action == doctor ]]; then
  echo "Orin · DuplexNav $(cat "$revision_file" 2>/dev/null || echo '未安装')"
  uname -sm
  grep '^PRETTY_NAME=' /etc/os-release || true
  ip -br -4 addr
  ip route get 192.168.123.161 || true
  echo "ROS ${ROS_DISTRO:-未加载} · Domain ${ROS_DOMAIN_ID:-0} · DDS NIC ${DDS_NIC:-auto}"
  if command -v ros2 >/dev/null; then
    timeout 10 ros2 topic list -t | grep -Ei 'cloud|lidar|sportmode|wireless' || echo '请核对 ROS 2 工作区、DDS 网卡与话题'
  fi
fi
if [[ $action == probe ]]; then
  exec /usr/bin/python3 - <<'PY'
import http.client, json, time
conn = http.client.HTTPConnection("127.0.0.1", 17861, timeout=5)
times = []
for _ in range(8):
    start = time.monotonic()
    conn.request("GET", "/v1/go2")
    res = conn.getresponse()
    if res.status != 401 or json.loads(res.read()).get("detail") != "请登录后访问":
        raise SystemExit("Unexpected gateway response")
    times.append(round(1000 * (time.monotonic() - start), 1))
print("Orin -> Mac -> GPU -> Mac -> Orin OK · HTTP RTT ms", times)
PY
fi
# Check the exact imports used by the collector without creating a DDS participant.
sdk_probe() {
  "$1" - <<'PY'
import sys
try:
    import cv2, numpy
    from unitree_sdk2py.core.channel import ChannelFactoryInitialize, ChannelSubscriber
    from unitree_sdk2py.go2.video.video_client import VideoClient
    from unitree_sdk2py.idl.unitree_go.msg.dds_ import SportModeState_
except Exception as exc:
    raise SystemExit("%s · %s: %s" % (sys.executable, type(exc).__name__, exc))
if sys.version_info < (3, 8):
    raise SystemExit("SDK_PYTHON requires Python >= 3.8")
print("SDK2 + OpenCV OK ·", sys.executable, sys.version.split()[0])
PY
}

sdk_environment() {
  # Restore these two variables in the separate Foxy reader.
  export DUPLEX_ROS_PYTHONPATH="${PYTHONPATH:-}"
  export DUPLEX_ROS_CYCLONEDDS_HOME="${CYCLONEDDS_HOME:-}"
  export PYTHONPATH="$runtime/site${PYTHONPATH:+:$PYTHONPATH}"
  if [[ -d "$runtime/dds" ]]; then export CYCLONEDDS_HOME="$runtime/dds"; fi
}

resolve_sdk() {
  local candidate info
  if info=$(sdk_probe "$SDK_PYTHON" 2>&1); then echo "$info"; return 0; fi
  # Recognise the user venv from earlier editions of the deployment guide.
  if [[ $SDK_PYTHON == /usr/bin/python3 ]]; then
    for candidate in "$HOME/.venvs/go2/bin/python" "$(command -v python3 || true)"; do
      if [[ -x $candidate && $candidate != "$SDK_PYTHON" ]] && sdk_probe "$candidate" 2>/dev/null; then
        SDK_PYTHON=$candidate
        return 0
      fi
    done
  fi
  if [[ -d $runtime/site ]] && (sdk_environment; sdk_probe "$SDK_PYTHON"); then
    sdk_environment
    return 0
  fi
  echo "$info" >&2
  [[ $action == sdk ]] || return 1
  bash sdk.sh "$SDK_PYTHON" "$runtime" || return 1
  sdk_environment
  sdk_probe "$SDK_PYTHON"
}

failure=0
if [[ -n $CLOUD_TOPIC ]]; then
  if ! "$ROS_PYTHON" -c 'import rclpy,numpy; from sensor_msgs.msg import PointCloud2' 2>/dev/null; then
    echo '跳过可选雷达显示。如需点云，请检查 Foxy 环境和 orin.env 的 ROS_PYTHON' >&2
    CLOUD_TOPIC=''
  elif [[ $action == doctor || $action == install || $action == sdk ]]; then
    echo 'ROS PointCloud2 OK'
  fi
fi
if ! resolve_sdk; then
  echo "SDK2 不可用。请检查 $conf/orin.env 中的 SDK_PYTHON，或在 Mac 上执行 bash deploy/go2/mac.sh sdk" >&2
  failure=1
fi
if [[ $action == doctor || $failure != 0 ]]; then exit "$failure"; fi
wheel=websockets-13.1-py3-none-any.whl
echo "a9a396a6ad26130cdae92ae10c36af09d9bfe6cafe69670fd3b6da9b07b4044f  $wheel" | sha256sum -c -
export PYTHONPATH="$PWD/$wheel${PYTHONPATH:+:$PYTHONPATH}"
if [[ $action == install || $action == sdk ]]; then
  "$SDK_PYTHON" - "$conf/safety.json" <<'PY'
import json
import sys
from pathlib import Path
from websockets.sync.client import connect
from adapters.go2 import agent
from adapters.go2.control import Safety

path = Path(sys.argv[1])
try:
    settings = Safety.from_config(json.loads(path.read_text()) if path.is_file() else None)
except (AttributeError, OSError, TypeError, ValueError):
    print(f"无法读取运动限速，请检查 {path}", file=sys.stderr)
else:
    if path.is_file():
        print(f"已保留 {path}，其中的限速优先于默认值")
    print(f"Go2 限速 · 前进 {settings.speed_m_s:.2f} m/s · 慢行 {settings.slow_speed_m_s:.2f} m/s"
          f" · 行进转向 {settings.moving_yaw_rad_s:.2f} rad/s · 原地转向 {settings.yaw_rad_s:.2f} rad/s")
PY
  printf '%s\n' "${2:-unknown}" > "$revision_file"
  echo "Orin · DuplexNav ${2:-unknown} · Go2 collector ready"
  exit
fi
export DUPLEX_GO2_REVISION="$(cat "$revision_file" 2>/dev/null || echo unknown)"
echo "Orin · DuplexNav $DUPLEX_GO2_REVISION"
args=(--cloud "$CLOUD_TOPIC" --camera "$CAMERA" --ros-python "$ROS_PYTHON")
if [[ -n $DDS_NIC ]]; then args+=(--interface "$DDS_NIC"); fi
if [[ -r "$conf/safety.json" ]]; then args+=(--config "$conf/safety.json"); fi
case "$action" in
  check) args+=(--check) ;;
  shadow) ;;
  drive) args+=(--drive) ;;
  portal) args+=(--portal) ;;
  *) exit 2 ;;
esac
exec flock -n -F "$conf/session.lock" "$SDK_PYTHON" -u -m adapters.go2.agent "${args[@]}"
