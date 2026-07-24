#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"

username=$(hook_secret_get LUBELOGGER_USERNAME 1)
if [[ ${#username} -le 1 ]]; then username="${HOMELAB_ADMIN_USER:-admin}"; hook_secret_set LUBELOGGER_USERNAME "$username"; fi
password=$(hook_secret_get LUBELOGGER_PASSWORD 36)
username_hash=$(printf '%s' "$username" | sha256sum | awk '{print $1}')
password_hash=$(printf '%s' "$password" | sha256sum | awk '{print $1}')
cat > "$APP_DIR/.env" <<EOF
LUBELOGGER_VERSION=$(env_quote "$APP_VERSION")
TZ=$(env_quote "$HOMELAB_TIMEZONE")
PROXY_NETWORK=$(env_quote "$HOMELAB_PROXY_NETWORK")
DATA_LOCATION=$(env_quote "$STORAGE_DATA_LOCATION")
KEYS_LOCATION=$(env_quote "$STORAGE_KEYS_LOCATION")
LUBELOGGER_DOMAIN=$(env_quote "${APP_DOMAIN:-$HOMELAB_SERVER_IP}")
LUBELOGGER_USERNAME_HASH=$(env_quote "$username_hash")
LUBELOGGER_PASSWORD_HASH=$(env_quote "$password_hash")
EOF
