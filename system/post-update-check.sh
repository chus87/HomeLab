#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

HOMELAB_COMMAND=${HOMELAB_COMMAND:-/usr/local/bin/homelab}
HOMELAB_CONFIG=${HOMELAB_CONFIG:-}
HOMELAB_USER=${HOMELAB_USER:-}
HOMELAB_HOME=${HOMELAB_HOME:-}
PENDING_MARKER=${HOMELAB_UPDATE_PENDING_MARKER:-/var/lib/homelab/system-update-pending}

log(){ logger -t homelab-post-update -- "$*"; printf '%s\n' "$*"; }
fail(){ log "ERROR: $*"; exit 1; }
valid_absolute(){ [[ $1 == /* && $1 != *$'\n'* && $1 != *$'\r'* ]]; }

[[ $EUID -eq 0 ]] || fail 'La comprobación posterior debe ejecutarse como root mediante systemd.'
[[ $HOMELAB_USER =~ ^[a-z_][a-z0-9_-]*[$]?$ ]] || fail 'HOMELAB_USER no es válido.'
for value in "$HOMELAB_HOME" "$HOMELAB_CONFIG" "$HOMELAB_COMMAND" "$PENDING_MARKER"; do
  valid_absolute "$value" || fail 'Se recibió una ruta no válida.'
done
[[ -e $PENDING_MARKER ]] || exit 0
[[ -x $HOMELAB_COMMAND ]] || fail "No se puede ejecutar $HOMELAB_COMMAND."
[[ -f $HOMELAB_CONFIG ]] || fail "No existe la configuración $HOMELAB_CONFIG."

set +e
runuser -u "$HOMELAB_USER" -- env -i \
  HOME="$HOMELAB_HOME" USER="$HOMELAB_USER" LOGNAME="$HOMELAB_USER" \
  PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  "$HOMELAB_COMMAND" --config "$HOMELAB_CONFIG" --non-interactive doctor full
doctor_rc=$?
set -e
if (( doctor_rc != 0 && doctor_rc != 2 )); then
  fail "El diagnóstico posterior al reinicio falló con código $doctor_rc; se conserva el marcador."
fi

rm -f -- "$PENDING_MARKER"
log 'Diagnóstico posterior al reinicio completado correctamente.'
