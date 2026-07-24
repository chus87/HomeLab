#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/hook-api.sh"
password=$(hook_secret_get DB_PASSWORD 48)
cat > "$APP_DIR/.env" <<EOF
__APP_ENV___VERSION=$(env_quote "$APP_VERSION")
DATA_LOCATION=$(env_quote "$STORAGE_DATA_LOCATION")
PROXY_NETWORK=$(env_quote "$HOMELAB_PROXY_NETWORK")
DB_PASSWORD=$(env_quote "$password")
EOF
if [[ -n "${STORAGE_DATABASE_LOCATION:-}" ]]; then printf 'DATABASE_LOCATION=%s\n' "$(env_quote "$STORAGE_DATABASE_LOCATION")" >> "$APP_DIR/.env"; fi
