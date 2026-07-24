#!/usr/bin/env bash

HOMELAB_VERSION="$(tr -d '[:space:]' < "$HOMELAB_ROOT/VERSION")"
CALLING_USER="${SUDO_USER:-${USER:-$(id -un)}}"
CALLING_HOME="$(getent passwd "$CALLING_USER" | cut -d: -f6)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$CALLING_HOME/.config}/homelab"
STATE_DIR="${XDG_STATE_HOME:-$CALLING_HOME/.local/state}/homelab"
CACHE_DIR="${XDG_CACHE_HOME:-$CALLING_HOME/.cache}/homelab"
CONFIG_FILE="${HOMELAB_CONFIG_OVERRIDE:-$CONFIG_DIR/config.json}"
STATE_FILE="$STATE_DIR/state.json"
LOCK_FILE="$CONFIG_DIR/versions.lock.json"
SECRETS_DIR="$CONFIG_DIR/secrets"
LOG_FILE="$STATE_DIR/homelab.log"
PHASE_FILE="$STATE_DIR/phase"
JOURNAL_FILE="$STATE_DIR/journal.jsonl"
MAINTENANCE_LOCK="$STATE_DIR/maintenance.lock"
CREDENTIALS_FILE="${HOMELAB_CREDENTIALS_FILE:-/home/credenciales.txt}"
HOMELAB_NON_INTERACTIVE="${HOMELAB_NON_INTERACTIVE:-0}"
HOMELAB_DRY_RUN="${HOMELAB_DRY_RUN:-0}"
HOMELAB_JSON="${HOMELAB_JSON:-0}"
HOMELAB_ASSUME_YES="${HOMELAB_ASSUME_YES:-0}"
HOMELAB_ALLOW_INSECURE_PERMISSIONS="${HOMELAB_ALLOW_INSECURE_PERMISSIONS:-0}"
HOMELAB_RUNTIME_INITIALIZED="${HOMELAB_RUNTIME_INITIALIZED:-0}"
HOMELAB_EXPECTED_EXIT="${HOMELAB_EXPECTED_EXIT:-0}"

if [[ -t 1 && "$HOMELAB_JSON" != 1 ]]; then
  C_RESET='\033[0m'; C_BOLD='\033[1m'; C_RED='\033[31m'; C_GREEN='\033[32m'; C_YELLOW='\033[33m'; C_BLUE='\033[34m'
else
  C_RESET=''; C_BOLD=''; C_RED=''; C_GREEN=''; C_YELLOW=''; C_BLUE=''
fi

log(){ mkdir -p "$STATE_DIR"; printf '%s %s\n' "$(date --iso-8601=seconds)" "$*" >> "$LOG_FILE"; }
info(){ [[ "$HOMELAB_JSON" == 1 ]] || printf '%b[INFO]%b %s\n' "$C_BLUE" "$C_RESET" "$*"; log "INFO $*"; }
ok(){ [[ "$HOMELAB_JSON" == 1 ]] || printf '%b[ OK ]%b %s\n' "$C_GREEN" "$C_RESET" "$*"; log "OK $*"; }
warn(){ [[ "$HOMELAB_JSON" == 1 ]] || printf '%b[AVISO]%b %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; log "WARN $*"; }
error(){ printf '%b[ERROR]%b %s\n' "$C_RED" "$C_RESET" "$*" >&2; log "ERROR $*"; }
die(){ error "$*"; exit 1; }

as_root(){ sudo -- "$@"; }
docker_root(){ if docker info >/dev/null 2>&1; then docker "$@"; else sudo docker "$@"; fi; }
need(){ command -v "$1" >/dev/null 2>&1 || die "Falta el comando requerido: $1"; }

confirm(){
  local prompt=$1 default=${2:-N} answer
  [[ "$HOMELAB_ASSUME_YES" == 1 ]] && return 0
  if [[ "$HOMELAB_NON_INTERACTIVE" == 1 || ! -t 0 ]]; then
    [[ "$default" == S ]]
    return
  fi
  if [[ "$default" == S ]]; then read -r -p "$prompt [S/n]: " answer; answer=${answer:-s}
  else read -r -p "$prompt [s/N]: " answer; answer=${answer:-n}; fi
  [[ "${answer,,}" == s || "${answer,,}" == si ]]
}

qenv(){ local v=$1; v=${v//\\/\\\\}; v=${v//\"/\\\"}; printf '"%s"' "$v"; }
random_secret(){ local n=${1:-36} raw; raw=$(openssl rand -hex "$n"); printf '%s' "${raw:0:n}"; }
phase(){ mkdir -p "$STATE_DIR"; printf '%s\n' "$1" > "$PHASE_FILE"; journal phase "$1"; info "$1"; }
run_external_script(){ local p=$1; [[ -x "$p" ]] || chmod +x "$p"; "$p"; }

dotenv_get(){
  local file=$1 key=$2
  python3 "$HOMELAB_ROOT/tools/runtime.py" dotenv-get "$file" "$key"
}

journal(){
  local type=$1 message=$2 app=${3:-}
  mkdir -p "$STATE_DIR"
  jq -nc --arg time "$(date --iso-8601=seconds)" --arg type "$type" --arg message "$message" --arg app "$app" \
    '{time:$time,type:$type,message:$message,app:($app|select(length>0))}' >> "$JOURNAL_FILE"
}

with_file_lock(){
  local lock_file=$1 timeout=$2; shift 2
  local lock_fd rc
  mkdir -p "$(dirname "$lock_file")"
  exec {lock_fd}>"$lock_file"
  if [[ "$timeout" == 0 ]]; then
    flock -n "$lock_fd" || { exec {lock_fd}>&-; return 75; }
  else
    flock -w "$timeout" "$lock_fd" || { exec {lock_fd}>&-; return 75; }
  fi
  if "$@"; then rc=0; else rc=$?; fi
  flock -u "$lock_fd" || true
  exec {lock_fd}>&-
  return "$rc"
}

with_maintenance_lock(){
  local timeout=${1:-1800} rc; shift
  if with_file_lock "$MAINTENANCE_LOCK" "$timeout" "$@"; then return 0; else rc=$?; fi
  [[ "$rc" == 75 ]] && die 'Otra tarea de mantenimiento sigue activa.'
  return "$rc"
}

valid_email_address(){
  [[ "$1" =~ ^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$ ]] && \
    [[ "${1,,}" != admin@example.com && "${1,,}" != correo@ejemplo.com ]]
}

ensure_admin_identity(){
  local email user answer
  email=$(config_get '.admin.email'); user=$(config_get '.admin.user')
  while ! valid_email_address "$email"; do
    [[ "$HOMELAB_NON_INTERACTIVE" != 1 && -t 0 ]] || die 'Configura un correo administrativo real en el fichero de configuración.'
    read -r -p 'Correo administrativo: ' answer; email=${answer,,}
    valid_email_address "$email" || warn 'Introduce un correo real; no se admiten direcciones de ejemplo.'
  done
  if [[ "$HOMELAB_NON_INTERACTIVE" != 1 && -t 0 ]]; then
    read -r -p "Usuario administrativo [${user:-admin}]: " answer; user=${answer:-${user:-admin}}
  else user=${user:-admin}; fi
  [[ "$user" =~ ^[A-Za-z0-9_.-]{1,64}$ ]] || die 'Usuario administrativo no válido.'
  config_set '.admin.email=$e | .admin.user=$u' --arg e "$email" --arg u "$user"
}

credential_value(){
  local app=$1 key=$2 file
  file=$(secret_file "$app")
  [[ -r "$file" ]] || return 1
  awk -F= -v wanted="$key" '$1==wanted{sub(/^[^=]*=/,""); print; exit}' "$file"
}

credential_url(){
  local app=$1 domain access ip port
  domain=$(config_get ".apps[\"$app\"].domain")
  access=$(config_get ".apps[\"$app\"].access")
  if [[ -n "$domain" && "$access" != none ]]; then printf 'https://%s' "$domain"; return; fi
  ip=$(config_get '.network.server_ip')
  case "$app" in
    nginx-proxy-manager) port=81 ;;
    pihole) port=8081 ;;
    home-assistant) port=8123 ;;
    *) printf 'Sin dominio configurado'; return ;;
  esac
  printf 'http://%s:%s' "$ip" "$port"
}

credential_write(){
  local tmp group app url user password email
  if [[ "${HOMELAB_TEST_MODE:-0}" == 1 ]]; then
    mkdir -p "$(dirname "$CREDENTIALS_FILE")"
    tmp=$(mktemp --tmpdir="$(dirname "$CREDENTIALS_FILE")" '.credenciales.XXXXXX')
  else
    tmp=$(mktemp --tmpdir="$STATE_DIR" '.credenciales.XXXXXX')
  fi
  group=$(id -gn "$CALLING_USER")
  {
    printf 'CREDENCIALES DEL HOMELAB\n'
    printf 'Generado: %s\n' "$(date --iso-8601=seconds)"
    printf 'Servidor: %s\n\n' "$(config_get '.network.server_ip')"
    while read -r app; do
      url=$(credential_url "$app")
      printf '=== %s ===\n' "$(app_value "$app" '.name')"
      printf 'Versión: %s\nURL: %s\n' "$(state_get ".installed[\"$app\"].version")" "$url"
      case "$app" in
        nginx-proxy-manager)
          email=$(config_get '.admin.email'); password=$(credential_value "$app" NPM_ADMIN_PASSWORD || true)
          printf 'Usuario/correo: %s\nContraseña: %s\n' "$email" "${password:-no disponible}"
          ;;
        pihole)
          password=$(credential_value "$app" PIHOLE_PASSWORD || true)
          printf 'Usuario: admin\nContraseña: %s\n' "${password:-no disponible}"
          ;;
        home-assistant)
          user=$(credential_value "$app" HOME_ASSISTANT_USERNAME || true); password=$(credential_value "$app" HOME_ASSISTANT_PASSWORD || true)
          printf 'Credenciales propuestas para el primer acceso:\nUsuario: %s\nContraseña: %s\n' "${user:-admin}" "${password:-no disponible}"
          ;;
        immich)
          email=$(credential_value "$app" IMMICH_ADMIN_EMAIL || true); password=$(credential_value "$app" IMMICH_ADMIN_PASSWORD || true)
          printf 'Credenciales propuestas para el primer usuario administrador:\nCorreo: %s\nContraseña: %s\n' "${email:-no disponible}" "${password:-no disponible}"
          ;;
        lubelogger)
          user=$(credential_value "$app" LUBELOGGER_USERNAME || true); password=$(credential_value "$app" LUBELOGGER_PASSWORD || true)
          printf 'Usuario: %s\nContraseña: %s\n' "${user:-no disponible}" "${password:-no disponible}"
          ;;
        nextcloud)
          user=$(credential_value "$app" NEXTCLOUD_ADMIN_USER || true); password=$(credential_value "$app" NEXTCLOUD_ADMIN_PASSWORD || true)
          printf 'Usuario: %s\nContraseña: %s\n' "${user:-no disponible}" "${password:-no disponible}"
          ;;
        stirling-pdf)
          user=$(credential_value "$app" STIRLING_ADMIN_USERNAME || true); password=$(credential_value "$app" STIRLING_ADMIN_PASSWORD || true)
          printf 'Usuario: %s\nContraseña: %s\n' "${user:-no disponible}" "${password:-no disponible}"
          ;;
        *) printf 'No requiere credenciales iniciales gestionadas por el instalador.\n' ;;
      esac
      printf '\n'
    done < <(enabled_installed_apps)
    printf 'El token de DuckDNS y las contraseñas internas de bases de datos no se incluyen.\n'
  } > "$tmp"
  chmod 600 "$tmp"
  if [[ "${HOMELAB_TEST_MODE:-0}" == 1 ]]; then
    mv -f "$tmp" "$CREDENTIALS_FILE"
  else
    local destination_tmp="${CREDENTIALS_FILE}.new.$$"
    as_root install -o "$CALLING_USER" -g "$group" -m 0600 "$tmp" "$destination_tmp"
    as_root mv -f "$destination_tmp" "$CREDENTIALS_FILE"
    rm -f "$tmp"
  fi
  ok "Credenciales exportadas en $CREDENTIALS_FILE"
}

on_error(){
  local rc=$? line=${BASH_LINENO[0]:-?} phase_name='desconocida' in_progress=false
  if [[ "$HOMELAB_EXPECTED_EXIT" == 1 ]]; then
    exit "$rc"
  fi
  if [[ "$HOMELAB_RUNTIME_INITIALIZED" == 1 && -s "$STATE_FILE" ]]; then
    in_progress=$(state_get '.run.in_progress' 2>/dev/null || echo false)
  fi
  if [[ "$in_progress" == true ]]; then
    [[ -r "$PHASE_FILE" ]] && phase_name=$(<"$PHASE_FILE")
    error "Fallo en la fase '$phase_name', línea $line. La ejecución puede reanudarse con: homelab apply"
    journal error "$phase_name (línea $line, código $rc)" "$(state_get '.run.current_app' 2>/dev/null || true)" || true
    state_set '.run.in_progress=false | .run.last_error=$e | .run.failed_at=$t' --arg e "$phase_name" --arg t "$(date --iso-8601=seconds)" || true
  else
    error "El comando terminó con código $rc (línea $line)."
  fi
  exit "$rc"
}
trap on_error ERR

init_runtime(){
  if (( EUID == 0 )) && [[ "${HOMELAB_TEST_MODE:-0}" != 1 ]]; then die 'Ejecuta homelab como usuario normal, sin anteponer sudo.'; fi
  umask 077
  mkdir -p "$CONFIG_DIR" "$STATE_DIR" "$CACHE_DIR" "$SECRETS_DIR"
  chmod 700 "$CONFIG_DIR" "$STATE_DIR" "$SECRETS_DIR"
  touch "$LOG_FILE" "$JOURNAL_FILE" "$MAINTENANCE_LOCK"
  chmod 600 "$LOG_FILE" "$JOURNAL_FILE" "$MAINTENANCE_LOCK"
  ensure_basic_dependencies
  init_config
  init_state
  HOMELAB_RUNTIME_INITIALIZED=1
  export HOMELAB_RUNTIME_INITIALIZED
}

ensure_basic_dependencies(){
  local missing=() cmd
  for cmd in jq curl python3 findmnt ip openssl flock tar rsync realpath; do command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd"); done
  if (( ${#missing[@]} )); then
    warn "Faltan utilidades básicas: ${missing[*]}"
    sudo -v
    as_root apt-get update
    as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y jq curl python3 python3-yaml python3-jsonschema util-linux coreutils iproute2 openssl rsync acl dnsutils
  fi
}

show_help(){ cat <<EOF
Homelab Installer $HOMELAB_VERSION

Uso global:
  homelab [--config FICHERO] [--non-interactive] [--yes] [--json] [--dry-run]
           [--allow-insecure-permissions] COMANDO

Instalación:
  menu | guided                 Menú o instalación guiada
  plan [--json]                 Mostrar cambios previstos
  apply                         Aplicar o reanudar el plan
  apps [list|enable|disable]    Gestionar selección
  versions [list|check|set]     Gestionar versiones
  storage                       Elegir almacenamiento local/NAS
  domains                       Configurar DNS, DuckDNS, certificados y Proxy Hosts
  pull | start | stop           Operar sobre aplicaciones seleccionadas

Mantenimiento y desarrollo:
  backup [APP]                  Ejecutar copias
  backup backend [TIPO]         Configurar filesystem o restic
  backup snapshots [APP]        Mostrar snapshots de Restic
  backup key show|export        Recuperar/guardar la clave Restic
  restore APP BACKUP [--verify-only]
  doctor [preflight]            Diagnóstico (0=OK, 1=errores, 2=avisos)
  timers                        Instalar o reparar tareas programadas
  config show|export|import     Configuración reproducible
  catalog                       Mostrar módulos disponibles
  validate                      Validar todo el repositorio
  validate-app APP              Validar un módulo
  test-app APP [local|hybrid]   Simular un módulo sin instalarlo
  scaffold APP [PLANTILLA]      Crear un módulo borrador
  docs                          Regenerar documentación del catálogo
  self install|status|verify|rollback  Gestionar el runtime de /opt
  install-self                  Alias de self install
  ip | nas                      Asistentes de red

Plantillas: web-simple, web-postgres, web-postgres-redis, host-network
EOF
}
