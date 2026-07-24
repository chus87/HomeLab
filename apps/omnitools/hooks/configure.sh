#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"

cat > "$APP_DIR/.env" <<EOF
OMNITOOLS_VERSION=$(env_quote "$APP_VERSION")
PROXY_NETWORK=$(env_quote "$HOMELAB_PROXY_NETWORK")
OMNITOOLS_DOMAIN=$(env_quote "$APP_DOMAIN")
EOF
