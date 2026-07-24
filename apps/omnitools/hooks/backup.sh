#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
# shellcheck source=/dev/null
source "$HOMELAB_LIB_DIR/backup-api.sh"

# OmniTools no tiene datos persistentes; los metadatos del proyecto ya se copiaron.
:
