#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/backup-api.sh"
bcompose up -d --remove-orphans >/dev/null
