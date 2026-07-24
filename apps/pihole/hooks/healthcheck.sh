#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/hook-api.sh"
hook_http_host 8081 /admin/ '^(200|301|302|401|403)$'
