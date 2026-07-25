#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

LOCK_FILE=${HOMELAB_MAINTENANCE_LOCK:-/run/lock/homelab-maintenance.lock}
HOMELAB_COMMAND=${HOMELAB_COMMAND:-/usr/local/bin/homelab}
HOMELAB_CONFIG=${HOMELAB_CONFIG:-}
HOMELAB_USER=${HOMELAB_USER:-}
HOMELAB_HOME=${HOMELAB_HOME:-}
PENDING_MARKER=${HOMELAB_UPDATE_PENDING_MARKER:-/var/lib/homelab/system-update-pending}
REBOOT_REQUIRED_FILE=${HOMELAB_REBOOT_REQUIRED_FILE:-/var/run/reboot-required}
AUTO_REMOVE=${HOMELAB_SYSTEM_AUTOREMOVE:-0}

log(){ logger -t homelab-system-update -- "$*"; printf '%s\n' "$*"; }
fail(){ log "ERROR: $*"; exit 1; }
valid_absolute(){ [[ $1 == /* && $1 != *$'\n'* && $1 != *$'\r'* ]]; }

[[ $EUID -eq 0 ]] || fail 'La actualización del sistema debe ejecutarse como root mediante systemd.'
[[ $HOMELAB_USER =~ ^[a-z_][a-z0-9_-]*[$]?$ ]] || fail 'HOMELAB_USER no es válido.'
valid_absolute "$HOMELAB_HOME" || fail 'HOMELAB_HOME debe ser una ruta absoluta.'
valid_absolute "$HOMELAB_CONFIG" || fail 'HOMELAB_CONFIG debe ser una ruta absoluta.'
valid_absolute "$HOMELAB_COMMAND" || fail 'HOMELAB_COMMAND debe ser una ruta absoluta.'
valid_absolute "$LOCK_FILE" || fail 'HOMELAB_MAINTENANCE_LOCK debe ser una ruta absoluta.'
valid_absolute "$PENDING_MARKER" || fail 'HOMELAB_UPDATE_PENDING_MARKER debe ser una ruta absoluta.'
[[ -x $HOMELAB_COMMAND ]] || fail "No se puede ejecutar $HOMELAB_COMMAND."
[[ -f $HOMELAB_CONFIG ]] || fail "No existe la configuración $HOMELAB_CONFIG."
id "$HOMELAB_USER" >/dev/null 2>&1 || fail "No existe el usuario $HOMELAB_USER."

mkdir -p "${LOCK_FILE%/*}" "${PENDING_MARKER%/*}"
exec 9>"$LOCK_FILE"
flock -w 1800 9 || fail 'Otra tarea de mantenimiento sigue activa.'

run_homelab(){
  runuser -u "$HOMELAB_USER" -- env -i \
    HOME="$HOMELAB_HOME" USER="$HOMELAB_USER" LOGNAME="$HOMELAB_USER" \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    "$HOMELAB_COMMAND" --config "$HOMELAB_CONFIG" --non-interactive "$@"
}

on_error(){
  local rc=$?
  log "La actualización semanal falló con código $rc; no se reiniciará el servidor."
  exit "$rc"
}
trap on_error ERR

export DEBIAN_FRONTEND=noninteractive
log 'Comienza el mantenimiento semanal.'

if ! systemctl is-system-running --wait >/dev/null 2>&1; then
  log 'AVISO: systemd no informa de un estado completamente operativo antes de actualizar.'
fi

log 'Creando backup de seguridad previo a la actualización del sistema.'
run_homelab backup

log 'Actualizando el índice de paquetes.'
apt-get update
log 'Instalando actualizaciones disponibles.'
apt-get upgrade -y --with-new-pkgs

if [[ $AUTO_REMOVE == 1 ]]; then
  log 'Ejecutando autoremove porque HOMELAB_SYSTEM_AUTOREMOVE=1.'
  apt-get autoremove -y --purge
else
  log 'No se ejecuta autoremove automático; debe revisarse manualmente.'
fi
apt-get clean
sync

if [[ ! -e $REBOOT_REQUIRED_FILE ]]; then
  log 'No es necesario reiniciar. Ejecutando diagnóstico posterior.'
  set +e
  run_homelab doctor full
  doctor_rc=$?
  set -e
  if (( doctor_rc != 0 && doctor_rc != 2 )); then
    fail "El diagnóstico posterior falló con código $doctor_rc."
  fi
  log 'Mantenimiento terminado correctamente sin reinicio.'
  exit 0
fi

printf 'updated_at=%(%Y-%m-%dT%H:%M:%SZ)T\n' -1 > "$PENDING_MARKER"
chmod 0600 "$PENDING_MARKER"
sync
log 'El sistema requiere reinicio; queda programada una comprobación posterior al arranque.'
systemctl reboot
