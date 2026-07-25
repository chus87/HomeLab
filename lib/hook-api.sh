#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
readonly HOMELAB_HOOK_API_VERSION=3

hook_secret_file(){ printf '%s/%s.env' "$HOMELAB_SECRETS_DIR" "$APP_ID"; }
hook_random(){ local n=${1:-36} raw; raw=$(openssl rand -hex "$n"); printf '%s' "${raw:0:n}"; }
hook_secret_get(){
  local key=$1 length=${2:-36} file value lock_fd
  file=$(hook_secret_file); mkdir -p "$HOMELAB_SECRETS_DIR"; [[ ! -L "$file" ]] || { hook_log 'Secreto enlazado simbólicamente'; exit 1; }
  touch "$file"; chmod 600 "$file"
  exec {lock_fd}>"$file.lock"; flock -w 30 "$lock_fd" || { exec {lock_fd}>&-; exit 1; }
  value=$(awk -F= -v k="$key" '$1==k{sub(/^[^=]*=/,"");print;exit}' "$file")
  if [[ -z "$value" ]]; then value=$(hook_random "$length"); printf '%s=%s\n' "$key" "$value" >> "$file"; fi
  flock -u "$lock_fd" || true; exec {lock_fd}>&-
  printf '%s' "$value"
}
hook_secret_set(){
  local key=$1 value=$2 file tmp lock_fd
  file=$(hook_secret_file); [[ ! -L "$file" ]] || { hook_log 'Secreto enlazado simbólicamente'; exit 1; }
  touch "$file"; chmod 600 "$file"; exec {lock_fd}>"$file.lock"; flock -w 30 "$lock_fd" || { exec {lock_fd}>&-; exit 1; }
  tmp=$(mktemp --tmpdir="$HOMELAB_SECRETS_DIR" '.hook-secret.XXXXXX')
  awk -F= -v k="$key" '$1!=k' "$file" > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"; chmod 600 "$tmp"; mv "$tmp" "$file"
  flock -u "$lock_fd" || true; exec {lock_fd}>&-
}
env_quote(){ local v=$1; v=${v//\\/\\\\}; v=${v//\"/\\\"}; printf '"%s"' "$v"; }
hook_docker(){ if docker info >/dev/null 2>&1; then docker "$@"; else sudo docker "$@"; fi; }
hook_compose(){
  local -a files=(-f compose.yaml)
  [[ -f "$APP_DIR/compose.features.yaml" ]] && files+=(-f compose.features.yaml)
  [[ -f "$APP_DIR/compose.lock.yaml" ]] && files+=(-f compose.lock.yaml)
  (cd "$APP_DIR" && hook_docker compose "${files[@]}" "$@")
}
hook_log(){ printf '[%s] %s\n' "$APP_ID" "$*" >&2; }
hook_require(){ command -v "$1" >/dev/null 2>&1 || { hook_log "Falta el comando $1"; exit 1; }; }
hook_feature_enabled(){
  local feature=$1
  python3 - "$feature" "${HOMELAB_APP_FEATURES_JSON:-[]}" <<'PY_FEATURE'
import json
import sys
feature, raw = sys.argv[1], sys.argv[2]
try:
    values = json.loads(raw)
except json.JSONDecodeError:
    raise SystemExit(2)
raise SystemExit(0 if isinstance(values, list) and feature in values else 1)
PY_FEATURE
}

hook_container_ip(){
  local service=$1 id
  id=$(hook_compose ps -q "$service" 2>/dev/null | head -n1)
  [[ -n "$id" ]] || return 1
  hook_docker inspect -f '{{range .NetworkSettings.Networks}}{{if .IPAddress}}{{.IPAddress}}{{end}}{{end}}' "$id"
}

hook_http_container(){
  local service=$1 port=$2 path=${3:-/} expected=${4:-'^[1234][0-9][0-9]$'} ip code
  ip=$(hook_container_ip "$service")
  [[ -n "$ip" ]] || return 1
  code=$(curl -ksS -o /dev/null -w '%{http_code}' --connect-timeout 3 --max-time 10 "http://$ip:$port$path" || true)
  [[ "$code" =~ $expected ]]
}

hook_http_host(){
  local port=$1 path=${2:-/} expected=${3:-'^[1234][0-9][0-9]$'} code
  code=$(curl -ksS -o /dev/null -w '%{http_code}' --connect-timeout 3 --max-time 10 "http://${HOMELAB_SERVER_IP:-127.0.0.1}:$port$path" || true)
  [[ "$code" =~ $expected ]]
}
