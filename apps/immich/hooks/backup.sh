#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/backup-api.sh"

restart=0
cleanup(){
  local rc=$?
  [[ "$restart" == 1 ]] && bcompose up -d immich-server immich-machine-learning >/dev/null 2>&1 || true
  exit "$rc"
}
trap cleanup EXIT INT TERM

if bproject_running; then
  bcompose stop immich-server immich-machine-learning >/dev/null
  restart=1
fi
bcompose exec -T database sh -c \
  'exec pg_dump --clean --if-exists --dbname="$POSTGRES_DB" --username="$POSTGRES_USER"' \
  > "$BACKUP_TMP/database.sql"
bdata library "$(benv UPLOAD_LOCATION)" "$BACKUP_TMP/library"
if [[ "$restart" == 1 ]]; then bcompose up -d immich-server immich-machine-learning >/dev/null; restart=0; fi
trap - EXIT INT TERM
