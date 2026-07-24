#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/backup-api.sh"

restart=0
cleanup(){ local rc=$?; [[ "$restart" == 1 ]] && bcompose up -d nginx-proxy-manager >/dev/null 2>&1 || true; exit "$rc"; }
trap cleanup EXIT INT TERM
if bproject_running; then bcompose stop nginx-proxy-manager; restart=1; fi
bcompose exec -T database pg_dump -U npm -d npm -Fc > "$BACKUP_TMP/postgres.dump"
btar "$(benv NPM_DATA_LOCATION)" "$BACKUP_TMP/data.tar.gz"
btar "$(benv LETSENCRYPT_LOCATION)" "$BACKUP_TMP/letsencrypt.tar.gz"
if [[ "$restart" == 1 ]]; then bcompose up -d nginx-proxy-manager >/dev/null; restart=0; fi
trap - EXIT INT TERM
