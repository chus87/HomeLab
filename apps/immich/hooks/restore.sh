#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/backup-api.sh"
bassert_file "$RESTORE_SOURCE/database.sql"
bcompose stop >/dev/null 2>&1 || true
brestore_tree library "$RESTORE_SOURCE/library" "$(benv UPLOAD_LOCATION)"
bcompose up -d database redis >/dev/null
ready=0
for _ in $(seq 1 90); do
  bcompose exec -T database pg_isready -U "$(benv DB_USERNAME)" -d "$(benv DB_DATABASE_NAME)" >/dev/null 2>&1 && { ready=1; break; }
  sleep 2
done
(( ready == 1 )) || bfatal 'PostgreSQL de Immich no quedó preparado.'
bcompose exec -T database psql -v ON_ERROR_STOP=1 -U "$(benv DB_USERNAME)" -d "$(benv DB_DATABASE_NAME)" < "$RESTORE_SOURCE/database.sql"
bcompose up -d immich-server immich-machine-learning >/dev/null
