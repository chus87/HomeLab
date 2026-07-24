#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/hook-api.sh"
hook_http_container lubelogger 8080 / '^(200|301|302|401|403)$'
