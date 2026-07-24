#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/backup-api.sh"
BACKUP_RESTART_REQUIRED=0
trap 'rc=$?; brestart || true; exit $rc' EXIT INT TERM
bstop
buntar_restore "$RESTORE_SOURCE/configs.tar.gz" "$(benv CONFIG_LOCATION)"
buntar_restore "$RESTORE_SOURCE/pipeline.tar.gz" "$(benv PIPELINE_LOCATION)"
buntar_restore "$RESTORE_SOURCE/customFiles.tar.gz" "$(benv CUSTOM_FILES_LOCATION)"
brestart
trap - EXIT INT TERM
