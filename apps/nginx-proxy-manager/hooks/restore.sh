#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/backup-api.sh"
bassert_file "$RESTORE_SOURCE/postgres.dump"
bcompose stop nginx-proxy-manager >/dev/null 2>&1 || true
buntar_restore "$RESTORE_SOURCE/data.tar.gz" "$(benv NPM_DATA_LOCATION)"
buntar_restore "$RESTORE_SOURCE/letsencrypt.tar.gz" "$(benv LETSENCRYPT_LOCATION)"
bcompose up -d database >/dev/null
ready=0
for _ in $(seq 1 60); do
  bcompose exec -T database pg_isready -U npm -d npm >/dev/null 2>&1 && { ready=1; break; }
  sleep 2
done
(( ready == 1 )) || bfatal 'PostgreSQL de NPM no quedó preparado.'
bcompose exec -T database pg_restore -U npm -d npm --clean --if-exists --no-owner < "$RESTORE_SOURCE/postgres.dump"
bcompose up -d nginx-proxy-manager >/dev/null
