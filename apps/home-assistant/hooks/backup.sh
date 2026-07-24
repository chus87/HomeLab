#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/backup-api.sh"
BACKUP_RESTART_REQUIRED=0
trap 'rc=$?; brestart || true; exit $rc' EXIT INT TERM
bstop
btar "$(benv CONFIG_LOCATION)" "$BACKUP_TMP/config.tar.gz"
brestart
trap - EXIT INT TERM
