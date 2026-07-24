#!/usr/bin/env bash

ensure_homelab_packages(){
  local -a packages=()
  command -v rsync >/dev/null 2>&1 || packages+=(rsync)
  command -v setfacl >/dev/null 2>&1 || packages+=(acl)
  command -v dig >/dev/null 2>&1 || packages+=(dnsutils)
  command -v tar >/dev/null 2>&1 || packages+=(tar)
  command -v ss >/dev/null 2>&1 || packages+=(iproute2)
  if [[ "$(config_get '.backup.backend' 2>/dev/null || true)" == restic ]] && ! command -v restic >/dev/null 2>&1; then packages+=(restic); fi
  (( ${#packages[@]} == 0 )) && return 0
  [[ -t 0 || "$HOMELAB_NON_INTERACTIVE" == 1 ]] || die "Faltan paquetes auxiliares: ${packages[*]}."
  sudo -v
  as_root apt-get update
  as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y "${packages[@]}"
}

install_docker(){
  phase 'Docker Engine y Docker Compose'
  ensure_homelab_packages
  if command -v docker >/dev/null 2>&1 && docker_root compose version >/dev/null 2>&1; then
    ok 'Docker ya está instalado.'
    return
  fi

  sudo -v
  as_root apt-get update
  as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y \
    ca-certificates curl gnupg jq rsync acl dnsutils openssl python3

  # shellcheck disable=SC1091
  source /etc/os-release
  [[ "${ID:-}" == ubuntu ]] || warn "Diseñado para Ubuntu; detectado ${PRETTY_NAME:-desconocido}."
  as_root install -m 0755 -d /etc/apt/keyrings
  as_root curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  as_root chmod a+r /etc/apt/keyrings/docker.asc
  local arch codename
  arch=$(dpkg --print-architecture)
  codename=${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}
  [[ -n "$codename" ]] || die 'No se pudo determinar el nombre de la versión de Ubuntu.'
  cat <<EOF | as_root tee /etc/apt/sources.list.d/docker.sources >/dev/null
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $codename
Components: stable
Architectures: $arch
Signed-By: /etc/apt/keyrings/docker.asc
EOF
  as_root apt-get update
  as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y \
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  as_root systemctl enable --now docker.service containerd.service
  as_root usermod -aG docker "$CALLING_USER"
  ok 'Docker instalado.'
}

ensure_proxy_network(){
  local name subnet actual
  name=$(config_get '.network.proxy_name'); subnet=$(config_get '.network.proxy_subnet')
  if docker_root network inspect "$name" >/dev/null 2>&1; then
    actual=$(docker_root network inspect "$name" --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}')
    [[ "$actual" == "$subnet" ]] || die "La red $name usa $actual, se esperaba $subnet"
  else
    docker_root network create --driver bridge --subnet "$subnet" "$name" >/dev/null
  fi
}

compose_unlocked(){
  local app=$1; shift
  (cd "$(config_get '.local_root')/$app" && docker_root compose -f compose.yaml "$@")
}

compose(){
  local app=$1 app_dir; shift
  app_dir="$(config_get '.local_root')/$app"
  if [[ -f "$app_dir/compose.lock.yaml" ]]; then
    (cd "$app_dir" && docker_root compose -f compose.yaml -f compose.lock.yaml "$@")
  else
    (cd "$app_dir" && docker_root compose -f compose.yaml "$@")
  fi
}

project_running(){ compose "$1" ps --status running -q 2>/dev/null | grep -q .; }

verify_images_available(){
  local app=$1 version=$2 reference failures=0
  command -v docker >/dev/null 2>&1 || return 0
  while read -r reference; do
    [[ -n "$reference" ]] || continue
    if ! timeout 45 docker_root manifest inspect "$reference" >/dev/null 2>&1; then
      warn "$app: no se pudo verificar la imagen $reference en el registro."
      failures=$((failures+1))
    fi
  done < <(images_for_version_json "$app" "$version" | jq -r '.[]')
  (( failures == 0 ))
}

write_compose_image_lock(){
  local app=$1 app_dir config_json records='[]' service reference repo_digests image_id resolved
  app_dir="$(config_get '.local_root')/$app"
  config_json=$(compose_unlocked "$app" config --format json)
  while IFS=$'\t' read -r service reference; do
    [[ -n "$service" && -n "$reference" ]] || continue
    repo_digests=$(docker_root image inspect "$reference" --format '{{json .RepoDigests}}' 2>/dev/null || echo '[]')
    image_id=$(docker_root image inspect "$reference" --format '{{.Id}}' 2>/dev/null || true)
    resolved=$(jq -r '.[0] // empty' <<< "$repo_digests")
    [[ -n "$resolved" ]] || resolved="$reference"
    records=$(jq -c --arg service "$service" --arg reference "$reference" --arg resolved "$resolved" --arg image_id "$image_id" \
      '. + [{service:$service,reference:$reference,resolved:$resolved,image_id:$image_id}]' <<< "$records")
  done < <(jq -r '.services|to_entries[]|select(.value.image != null)|[.key,.value.image]|@tsv' <<< "$config_json")

  python3 - "$records" "$app_dir/compose.lock.yaml" <<'PY'
import json
import sys
from pathlib import Path
import yaml

records = json.loads(sys.argv[1])
path = Path(sys.argv[2])
data = {"services": {item["service"]: {"image": item["resolved"]} for item in records}}
path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
PY
  chmod 0644 "$app_dir/compose.lock.yaml"
  printf '%s' "$records"
}
