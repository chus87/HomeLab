#!/usr/bin/env bash
set -Eeuo pipefail

if (( EUID == 0 )); then
  echo 'Ejecuta este script como usuario normal; usará sudo cuando sea necesario.' >&2
  exit 1
fi

packages=(ca-certificates curl gnupg rsync acl dnsutils openssl python3 python3-venv python3-pip jq iproute2 tar)
missing=()
for pkg in "${packages[@]}"; do
  dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed' || missing+=("$pkg")
done
if ((${#missing[@]})); then
  sudo apt-get update
  sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}"
fi

if command -v docker >/dev/null 2>&1 && (docker compose version >/dev/null 2>&1 || sudo docker compose version >/dev/null 2>&1); then
  sudo systemctl enable --now docker.service containerd.service >/dev/null 2>&1 || true
  exit 0
fi

# shellcheck disable=SC1091
source /etc/os-release
[[ "${ID:-}" == ubuntu ]] || echo "AVISO: diseñado para Ubuntu; detectado ${PRETTY_NAME:-desconocido}." >&2
arch=$(dpkg --print-architecture)
codename=${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}
[[ -n "$codename" ]] || { echo 'No se pudo determinar la versión de Ubuntu.' >&2; exit 1; }
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
cat <<EOF | sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $codename
Components: stable
Architectures: $arch
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt-get update
sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker.service containerd.service
sudo usermod -aG docker "${USER}"
echo 'Docker instalado. Es posible que debas cerrar sesión y volver a entrar para usarlo sin sudo.'
