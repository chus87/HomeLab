#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"

[[ -n "${HOMELAB_ADMIN_EMAIL:-}" ]] || { echo 'Falta el correo administrativo.' >&2; exit 1; }
admin_pass=$(hook_secret_get NPM_ADMIN_PASSWORD 36)
db_pass=$(hook_secret_get NPM_DB_PASSWORD 48)
mkdir -p "$APP_DIR/.secrets"
printf '%s\n' "$admin_pass" > "$APP_DIR/.secrets/admin_password.txt"
printf '%s\n' "$db_pass" > "$APP_DIR/.secrets/db_password.txt"
chmod 700 "$APP_DIR/.secrets"; chmod 600 "$APP_DIR/.secrets/"*

cat > "$APP_DIR/.env" <<EOF
NPM_VERSION=$(env_quote "$APP_VERSION")
POSTGRES_VERSION=17.10-alpine
TZ=$(env_quote "$HOMELAB_TIMEZONE")
NPM_ADMIN_BIND_IP=$(env_quote "${HOMELAB_SERVER_IP:-127.0.0.1}")
NPM_ADMIN_PORT=81
INITIAL_ADMIN_EMAIL=$(env_quote "$HOMELAB_ADMIN_EMAIL")
DB_USERNAME=npm
DB_DATABASE_NAME=npm
NPM_DATA_LOCATION=$(env_quote "$STORAGE_NPM_DATA_LOCATION")
LETSENCRYPT_LOCATION=$(env_quote "$STORAGE_LETSENCRYPT_LOCATION")
DB_DATA_LOCATION=$(env_quote "$STORAGE_DB_DATA_LOCATION")
PROXY_NETWORK_NAME=$(env_quote "$HOMELAB_PROXY_NETWORK")
NPM_PROXY_IPV4=172.30.0.10
NPM_INTERNAL_SUBNET=172.31.0.0/24
NPM_INTERNAL_IPV4=172.31.0.10
DB_INTERNAL_IPV4=172.31.0.20
DISABLE_IPV6=true
IP_RANGES_FETCH_ENABLED=true
EOF
