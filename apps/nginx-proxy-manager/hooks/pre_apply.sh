#!/usr/bin/env bash
set -Eeuo pipefail
for port in 80 81 443; do
  if sudo ss -H -ltnp "sport = :$port" 2>/dev/null | grep -q .; then
    if ! sudo docker ps --format '{{.Names}} {{.Ports}}' | grep -q nginx-proxy-manager; then
      echo "El puerto TCP $port está ocupado por otro proceso." >&2
      sudo ss -ltnp "sport = :$port" >&2 || true
      exit 1
    fi
  fi
done
