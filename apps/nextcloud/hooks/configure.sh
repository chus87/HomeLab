#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"

admin_user=$(hook_secret_get NEXTCLOUD_ADMIN_USER 1)
if [[ ${#admin_user} -le 1 ]]; then admin_user="${HOMELAB_ADMIN_USER:-admin}"; hook_secret_set NEXTCLOUD_ADMIN_USER "$admin_user"; fi
admin_pass=$(hook_secret_get NEXTCLOUD_ADMIN_PASSWORD 36)
db_pass=$(hook_secret_get NEXTCLOUD_DB_PASSWORD 48)
root_pass=$(hook_secret_get NEXTCLOUD_DB_ROOT_PASSWORD 48)

cat > "$APP_DIR/.env" <<EOF
NEXTCLOUD_VERSION=$(env_quote "$APP_VERSION")
MARIADB_VERSION=11.8.8
REDIS_VERSION=8.2.7-alpine
TZ=$(env_quote "$HOMELAB_TIMEZONE")
PROXY_NETWORK_NAME=$(env_quote "$HOMELAB_PROXY_NETWORK")
TRUSTED_PROXIES=$(env_quote '172.30.0.10')
NEXTCLOUD_DOMAIN=$(env_quote "${APP_DOMAIN:-localhost}")
NEXTCLOUD_ADMIN_USER=$(env_quote "$admin_user")
NEXTCLOUD_ADMIN_PASSWORD=$(env_quote "$admin_pass")
MYSQL_DATABASE=nextcloud
MYSQL_USER=nextcloud
MYSQL_PASSWORD=$(env_quote "$db_pass")
MARIADB_ROOT_PASSWORD=$(env_quote "$root_pass")
NEXTCLOUD_HTML_LOCATION=$(env_quote "$STORAGE_NEXTCLOUD_HTML_LOCATION")
NEXTCLOUD_DATA_LOCATION=$(env_quote "$STORAGE_NEXTCLOUD_DATA_LOCATION")
DATABASE_LOCATION=$(env_quote "$STORAGE_DATABASE_LOCATION")
PHP_MEMORY_LIMIT=1024M
PHP_UPLOAD_LIMIT=10G
APACHE_BODY_LIMIT=0
EOF
