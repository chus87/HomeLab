#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"

password=$(hook_secret_get PIHOLE_PASSWORD 32)
cat > "$APP_DIR/.env" <<EOF
PIHOLE_VERSION=$(env_quote "$APP_VERSION")
TZ=$(env_quote "$HOMELAB_TIMEZONE")
PIHOLE_HOSTNAME=pihole
PIHOLE_PASSWORD=$(env_quote "$password")
PIHOLE_WEB_PORT=8081
PIHOLE_DNS_UPSTREAMS=$(env_quote '1.1.1.1;1.0.0.1')
PIHOLE_DNS_LISTENING_MODE=LOCAL
PIHOLE_CONFIG_PATH=$(env_quote "$STORAGE_PIHOLE_CONFIG_PATH")
PIHOLE_DNSMASQ_PATH=$(env_quote "$STORAGE_PIHOLE_DNSMASQ_PATH")
PIHOLE_DOMAIN=$(env_quote "$APP_DOMAIN")
EOF

if hook_feature_enabled dhcp; then
  cat > "$APP_DIR/compose.features.yaml" <<'EOF_FEATURES'
services:
  pihole:
    cap_add:
      - NET_ADMIN
EOF_FEATURES
else
  rm -f "$APP_DIR/compose.features.yaml"
fi
