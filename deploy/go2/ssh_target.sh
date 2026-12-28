# Shared by the GPU clone command and the Mac relay. Never execute pasted input.
go2_ssh_destination() {
  local value=${1#ssh }
  local after='^([^[:space:]]+)[[:space:]]+(-p[[:space:]]+)?([0-9]+)$'
  local before='^-p[[:space:]]+([0-9]+)[[:space:]]+([^[:space:]]+)$'
  local host='^([a-zA-Z0-9_][a-zA-Z0-9._-]*@)?[a-zA-Z0-9_][a-zA-Z0-9._-]*(:[1-9][0-9]{0,4})?$'
  if [[ $value =~ $after ]]; then
    value="${BASH_REMATCH[1]}:${BASH_REMATCH[3]}"
  elif [[ $value =~ $before ]]; then
    value="${BASH_REMATCH[2]}:${BASH_REMATCH[1]}"
  fi
  value=${value#ssh://}
  if [[ ! $value =~ $host ]] || [[ $value == *:* && ${value##*:} -gt 65535 ]]; then
    echo '请填写有效的 SSH 别名或 用户名@主机[:端口]，例如 root@localhost:2223。' >&2
    return 2
  fi
  if [[ $value == *:* ]]; then
    printf 'ssh://%s\n' "$value"
  else
    printf '%s\n' "$value"
  fi
}
