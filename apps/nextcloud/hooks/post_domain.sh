#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"
(cd "$APP_DIR" && hook_docker compose exec -T -u www-data nextcloud php occ config:system:set trusted_domains 1 --value="$APP_DOMAIN" >/dev/null)
(cd "$APP_DIR" && hook_docker compose exec -T -u www-data nextcloud php occ config:system:set overwritehost --value="$APP_DOMAIN" >/dev/null)
(cd "$APP_DIR" && hook_docker compose exec -T -u www-data nextcloud php occ config:system:set overwriteprotocol --value=https >/dev/null)
(cd "$APP_DIR" && hook_docker compose exec -T -u www-data nextcloud php occ config:system:set overwrite.cli.url --value="https://$APP_DOMAIN" >/dev/null)
