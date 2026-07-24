#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/backup-api.sh"
BACKUP_RESTART_REQUIRED=0
trap 'rc=$?; brestart || true; exit $rc' EXIT INT TERM
bstop
btar "$(benv PIHOLE_CONFIG_PATH)" "$BACKUP_TMP/etc-pihole.tar.gz"
btar "$(benv PIHOLE_DNSMASQ_PATH)" "$BACKUP_TMP/etc-dnsmasq.d.tar.gz"
brestart
trap - EXIT INT TERM
