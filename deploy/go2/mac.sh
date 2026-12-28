#!/bin/bash
# macOS /bin/bash 3.2. Keep robot and cloud SSH credentials on this Mac.
set -euo pipefail
cd "$(dirname "$0")"
source ./ssh_target.sh
repo=$(cd ../.. && pwd -P)
cmd=${1:-help}
target='$HOME/.local/share/duplexnav-go2'
wheel=websockets-13.1-py3-none-any.whl
digest=a9a396a6ad26130cdae92ae10c36af09d9bfe6cafe69670fd3b6da9b07b4044f
ssh_options=(-o ConnectTimeout=10 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o ControlMaster=no -o ControlPath=none -o ForwardAgent=no)
fetch_verified() {
  local checksum=$1 file=$2 url=$3
  if ! printf '%s  %s\n' "$checksum" "$file" | shasum -a 256 -c - >/dev/null 2>&1; then
    echo "下载 ${file##*/}"
    curl --fail --location --silent --show-error --retry 2 --max-time 150 -o "$file.part" "$url"
    printf '%s  %s\n' "$checksum" "$file.part" | shasum -a 256 -c -
    mv "$file.part" "$file"
  fi
}
case "$cmd" in
  setup)
    read -rp 'GPU 的 SSH 别名或地址（例如 root@localhost:2223）> ' gpu
    gpu=$(go2_ssh_destination "$gpu")
    read -rp 'Orin 的 SSH 别名或 用户名@主机[:端口] > ' orin
    orin=$(go2_ssh_destination "$orin")
    umask 077
    printf '%s\n%s\n' "$gpu" "$orin" > hosts.local
    echo '已保存到 deploy/go2/hosts.local。开启 VPN 后运行 bash deploy/go2/mac.sh doctor'
    exit ;;
  doctor|install|sdk|check|tunnel|probe|shadow|drive) ;;
  *) echo 'bash deploy/go2/mac.sh setup | doctor | install | sdk | check | tunnel | probe | shadow | drive'
     exit 2 ;;
esac
if [[ -r hosts.local ]]; then
  { read -r gpu; read -r orin; } < hosts.local
fi
gpu=${GPU_SSH:-${gpu:-}}
orin=${ORIN_SSH:-${orin:-}}
if [[ -z $gpu || -z $orin ]]; then echo '先运行 bash deploy/go2/mac.sh setup'; exit 2; fi
gpu=$(go2_ssh_destination "$gpu")
orin=$(go2_ssh_destination "$orin")
revision=$(git -C "$repo" describe --always --abbrev=12 --match '' --dirty 2>/dev/null || echo unknown)
if [[ ! $revision =~ ^[0-9a-f]{12,64}(-dirty)?$ ]]; then revision=unknown; fi
echo "Mac · DuplexNav $revision"
relay=(-R 127.0.0.1:17861:127.0.0.1:7861)
case "$cmd" in
  doctor)
    failure=0
    echo '1/2 · GPU 与本地网关'
    ssh "${ssh_options[@]}" "$gpu" 'hostname; python3 -c "import http.client as h; c=h.HTTPConnection(\"127.0.0.1\",7861,timeout=3); c.request(\"GET\",\"/v1/health\"); s=c.getresponse().status; print(\"gateway\",s,\"(expected 401)\"); exit(s!=401)"' || failure=1
    echo '2/2 · Orin、内部路由、SDK2 与 ROS 2'
    ssh "${ssh_options[@]}" "$orin" 'bash -s -- doctor' < orin.sh || failure=1
    exit "$failure" ;;
  tunnel)
    echo '保持此窗口开启。另开终端运行 bash deploy/go2/mac.sh probe'
    exec ssh "${ssh_options[@]}" -NT -L 127.0.0.1:7861:127.0.0.1:7861 "$gpu" ;;
  install|sdk)
    fetch_verified "$digest" "$wheel" "https://files.pythonhosted.org/packages/56/27/96a5cd2626d11c8280656c6c71d8ab50fe006490ef9971ccd154e0c42cd2/$wheel"
    payload=(orin.sh orin.example safety.example.json "$wheel")
    if [[ $cmd == sdk ]]; then
      mkdir -p sdk-cache
      payload+=(sdk.sh sdk.lock)
      while read -r checksum file url; do
        fetch_verified "$checksum" "sdk-cache/$file" "$url"
        payload+=("sdk-cache/$file")
      done < sdk.lock
    fi
    COPYFILE_DISABLE=1 tar -czf - "${payload[@]}" \
      -C "$repo" adapters/__init__.py adapters/go2/{__init__,agent,control,lidar,sensors,velocity}.py |
      ssh "${ssh_options[@]}" "$orin" "umask 077 && mkdir -p \"$target\" && cd \"$target\" && tar -xzf - && bash orin.sh $cmd $revision"
    ;;
  check)
    exec ssh "${ssh_options[@]}" -t "$orin" "cd \"$target\" && bash orin.sh check" ;;
  probe|shadow|drive)
    exec ssh "${ssh_options[@]}" "${relay[@]}" -tt "$orin" "cd \"$target\" && bash orin.sh $cmd" ;;
esac
