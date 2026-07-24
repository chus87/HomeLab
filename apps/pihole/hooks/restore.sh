#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/backup-api.sh"
BACKUP_RESTART_REQUIRED=0
trap 'rc=$?; brestart || true; exit $rc' EXIT INT TERM
bstop
buntar_restore "$RESTORE_SOURCE/etc-pihole.tar.gz" "$(benv PIHOLE_CONFIG_PATH)"
buntar_restore "$RESTORE_SOURCE/etc-dnsmasq.d.tar.gz" "$(benv PIHOLE_DNSMASQ_PATH)"
brestart
trap - EXIT INT TERM
