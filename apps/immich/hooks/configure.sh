#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"

db_pass=$(hook_secret_get IMMICH_DB_PASSWORD 48)
hook_secret_set IMMICH_ADMIN_EMAIL "${HOMELAB_ADMIN_EMAIL:-}"
hook_secret_get IMMICH_ADMIN_PASSWORD 36 >/dev/null
cat > "$APP_DIR/.env" <<EOF
UPLOAD_LOCATION=$(env_quote "$STORAGE_UPLOAD_LOCATION")
DB_DATA_LOCATION=$(env_quote "$STORAGE_DB_DATA_LOCATION")
MODEL_CACHE_LOCATION=$(env_quote "$STORAGE_MODEL_CACHE_LOCATION")
TZ=$(env_quote "$HOMELAB_TIMEZONE")
IMMICH_VERSION=$(env_quote "$APP_VERSION")
DB_PASSWORD=$(env_quote "$db_pass")
DB_USERNAME=postgres
DB_DATABASE_NAME=immich
PROXY_NETWORK=$(env_quote "$HOMELAB_PROXY_NETWORK")
IMMICH_DOMAIN=$(env_quote "$APP_DOMAIN")
EOF
