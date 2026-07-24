#!/usr/bin/env bash
set -Eeuo pipefail
if sudo ss -H -lunp 'sport = :53' 2>/dev/null | grep -q systemd-resolve; then
  sudo mkdir -p /etc/systemd/resolved.conf.d
  cat <<'EOF' | sudo tee /etc/systemd/resolved.conf.d/99-pihole.conf >/dev/null
[Resolve]
DNSStubListener=no
EOF
  sudo cp -a /etc/resolv.conf "/etc/resolv.conf.backup-homelab-$(date +%Y%m%d-%H%M%S)" || true
  sudo ln -sf /run/systemd/resolve/resolv.conf /etc/resolv.conf
  sudo systemctl restart systemd-resolved
fi
if sudo ss -H -lunp 'sport = :53' 2>/dev/null | grep -q . &&
   ! sudo docker ps --format '{{.Names}}' | grep -qx pihole; then
  echo 'El puerto DNS 53 sigue ocupado.' >&2
  sudo ss -lunp 'sport = :53' >&2 || true
  exit 1
fi
