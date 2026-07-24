#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"

username=$(hook_secret_get STIRLING_USERNAME 1)
if [[ ${#username} -le 1 ]]; then username="${HOMELAB_ADMIN_USER:-admin}"; hook_secret_set STIRLING_USERNAME "$username"; fi
password=$(hook_secret_get STIRLING_PASSWORD 36)
cat > "$APP_DIR/.env" <<EOF
STIRLING_PDF_VERSION=$(env_quote "$APP_VERSION")
PROXY_NETWORK=$(env_quote "$HOMELAB_PROXY_NETWORK")
STIRLING_PDF_DOMAIN=$(env_quote "${APP_DOMAIN:-$HOMELAB_SERVER_IP}")
TZ=$(env_quote "$HOMELAB_TIMEZONE")
STIRLING_LOCALE=es-ES
STIRLING_ADMIN_USERNAME=$(env_quote "$username")
STIRLING_ADMIN_PASSWORD=$(env_quote "$password")
STIRLING_MAX_UPLOAD=2000MB
CONFIG_LOCATION=$(env_quote "$STORAGE_CONFIG_LOCATION")
LOGS_LOCATION=$(env_quote "$STORAGE_LOGS_LOCATION")
PIPELINE_LOCATION=$(env_quote "$STORAGE_PIPELINE_LOCATION")
CUSTOM_FILES_LOCATION=$(env_quote "$STORAGE_CUSTOM_FILES_LOCATION")
EOF
