#!/bin/bash
# All local settings survive package upgrades. No root privileges required.
set -eo pipefail
umask 077
conf="$HOME/.config/duplexnav-go2"
revision_file="$HOME/.local/share/duplexnav-go2/REVISION"
action=${1:-help}
if [[ $action == install ]]; then
  printf '%s\n' unknown > "$revision_file"
  mkdir -p "$conf"
  [[ -f "$conf/orin.env" ]] || cp orin.example "$conf/orin.env"
  [[ -f "$conf/safety.example.json" ]] || cp safety.example.json "$conf/"
  echo "设置目录 $conf"
fi
SDK_PYTHON=/usr/bin/python3
ROS_PYTHON=/usr/bin/python3
if [[ -f /opt/ros/foxy/setup.bash ]]; then source /opt/ros/foxy/setup.bash; fi
if [[ -r "$conf/orin.env" ]]; then source "$conf/orin.env"; fi
if [[ -n $UNITREE_SETUP ]]; then source "$UNITREE_SETUP"; fi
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
if [[ $action == doctor || $action == install ]]; then
  failure=0
  "$SDK_PYTHON" -c 'import sys,cv2,numpy; from unitree_sdk2py.go2.video.video_client import VideoClient; from unitree_sdk2py.idl.unitree_go.msg.dds_ import SportModeState_, WirelessController_; print(sys.version.split()[0], "SDK2 + OpenCV OK"); sys.exit(sys.version_info < (3,8))' || failure=1
  "$ROS_PYTHON" -c 'import rclpy,numpy; from sensor_msgs.msg import PointCloud2; print("ROS PointCloud2 OK")' || failure=1
  if [[ $action == doctor || $failure != 0 ]]; then exit "$failure"; fi
fi
if [[ $action == probe ]]; then
  exec "$SDK_PYTHON" - <<'PY'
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
wheel=websockets-13.1-py3-none-any.whl
echo "a9a396a6ad26130cdae92ae10c36af09d9bfe6cafe69670fd3b6da9b07b4044f  $wheel" | sha256sum -c -
export PYTHONPATH="$PWD/$wheel${PYTHONPATH:+:$PYTHONPATH}"
if [[ $action == install ]]; then
  "$SDK_PYTHON" -c 'from websockets.sync.client import connect; import adapters.go2.agent'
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
  *) exit 2 ;;
esac
exec flock -n -F "$conf/session.lock" "$SDK_PYTHON" -u -m adapters.go2.agent "${args[@]}"
