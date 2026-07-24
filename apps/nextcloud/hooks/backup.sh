#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/backup-api.sh"

maintenance=0
cleanup(){
  local rc=$?
  if [[ "$maintenance" == 1 ]]; then
    bcompose exec -T -u www-data nextcloud php occ maintenance:mode --off >/dev/null 2>&1 || true
  fi
  bcompose up -d cron >/dev/null 2>&1 || true
  exit "$rc"
}
trap cleanup EXIT INT TERM

bcompose exec -T -u www-data nextcloud php occ maintenance:mode --on >/dev/null
maintenance=1
bcompose stop cron >/dev/null 2>&1 || true
bcompose exec -T database sh -c \
  'MYSQL_PWD="$MARIADB_PASSWORD" exec mariadb-dump --single-transaction --default-character-set=utf8mb4 -u"$MARIADB_USER" "$MARIADB_DATABASE"' \
  > "$BACKUP_TMP/database.sql"
brsync "$(benv NEXTCLOUD_HTML_LOCATION)" "$BACKUP_TMP/html"
rm -rf "$BACKUP_TMP/html/data" 2>/dev/null || true
bdata data "$(benv NEXTCLOUD_DATA_LOCATION)" "$BACKUP_TMP/data"
bcompose exec -T -u www-data nextcloud php occ maintenance:mode --off >/dev/null
maintenance=0
bcompose up -d cron >/dev/null
trap - EXIT INT TERM
