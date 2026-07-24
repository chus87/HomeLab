#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/backup-api.sh"
BACKUP_RESTART_REQUIRED=0
trap 'rc=$?; brestart || true; exit $rc' EXIT
bstop
btar "$(benv DATA_LOCATION)" "$BACKUP_TMP/data.tar.gz"
brestart
trap - EXIT
