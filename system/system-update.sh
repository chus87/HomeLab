#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
LOCK_FILE=${HOMELAB_MAINTENANCE_LOCK:-/run/lock/homelab-maintenance.lock}
mkdir -p "${LOCK_FILE%/*}"
exec 9>"$LOCK_FILE"
flock -w 1800 9 || { echo 'Otra tarea de mantenimiento sigue activa.' >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive
logger -t homelab-system-update 'Comienza la actualización semanal.'
apt-get update
apt-get upgrade -y --with-new-pkgs
apt-get autoremove -y --purge
apt-get clean
sync
logger -t homelab-system-update 'Actualización terminada correctamente; se reinicia el servidor.'
systemctl reboot
