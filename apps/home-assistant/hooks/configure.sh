#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/hook-api.sh"

cat > "$APP_DIR/.env" <<EOF
HOME_ASSISTANT_VERSION=$(env_quote "$APP_VERSION")
TZ=$(env_quote "$HOMELAB_TIMEZONE")
CONFIG_LOCATION=$(env_quote "$STORAGE_CONFIG_LOCATION")
BACKUP_LOCATION=$(env_quote "$STORAGE_BACKUP_LOCATION")
EOF
if hook_feature_enabled hardware-access; then
  cat > "$APP_DIR/compose.features.yaml" <<'EOF_FEATURES'
services:
  homeassistant:
    privileged: true
    volumes:
      - /run/dbus:/run/dbus:ro
EOF_FEATURES
else
  rm -f "$APP_DIR/compose.features.yaml"
fi
if [[ ! -e "$STORAGE_CONFIG_LOCATION/configuration.yaml" ]]; then
  cat > "$STORAGE_CONFIG_LOCATION/configuration.yaml" <<'EOF'
default_config:

http:
  use_x_forwarded_for: true
  trusted_proxies:
    - 172.30.0.10
    - 172.31.0.10
  ip_ban_enabled: true
  login_attempts_threshold: 5

automation: !include automations.yaml
script: !include scripts.yaml
scene: !include scenes.yaml
EOF
  : > "$STORAGE_CONFIG_LOCATION/automations.yaml"
  : > "$STORAGE_CONFIG_LOCATION/scripts.yaml"
  : > "$STORAGE_CONFIG_LOCATION/scenes.yaml"
fi
hook_secret_get HOME_ASSISTANT_USERNAME 1 >/dev/null
hook_secret_set HOME_ASSISTANT_USERNAME "${HOMELAB_ADMIN_USER:-admin}"
hook_secret_get HOME_ASSISTANT_PASSWORD 36 >/dev/null
