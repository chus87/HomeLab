#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/hook-api.sh"
hook_http_host 8123 / '^(200|401|403)$'
