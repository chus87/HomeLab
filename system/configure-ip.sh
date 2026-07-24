#!/usr/bin/env bash
#
# configurar_ip_fija.sh
#
# Muestra la configuración IPv4 actual obtenida por DHCP y permite convertirla
# en una configuración estática mediante Netplan.
#
# Pensado para Ubuntu Server 26.04 y versiones recientes de Ubuntu Server.
#

set -Eeuo pipefail
IFS=$'\n\t'

SCRIPT_NAME="${0##*/}"
VERSION="1.0.0"
STARTED_VIA_SSH="${SCRIPT_STARTED_VIA_SSH:-0}"

if [[ -n "${SSH_CONNECTION:-}" || -n "${SSH_TTY:-}" ]]; then
    STARTED_VIA_SSH=1
fi

# ---------- Colores ----------
if [[ -t 1 ]]; then
    C_RESET='\033[0m'
    C_BOLD='\033[1m'
    C_GREEN='\033[32m'
    C_YELLOW='\033[33m'
    C_RED='\033[31m'
    C_BLUE='\033[34m'
else
    C_RESET=''
    C_BOLD=''
    C_GREEN=''
    C_YELLOW=''
    C_RED=''
    C_BLUE=''
fi

info()  { printf '%b[INFO]%b %s\n'  "$C_BLUE"   "$C_RESET" "$*"; }
ok()    { printf '%b[ OK ]%b %s\n'  "$C_GREEN"  "$C_RESET" "$*"; }
warn()  { printf '%b[AVISO]%b %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
error() { printf '%b[ERROR]%b %s\n' "$C_RED"    "$C_RESET" "$*" >&2; }
die()   { error "$*"; exit 1; }

# ---------- Elevación ----------
if (( EUID != 0 )); then
    command -v sudo >/dev/null 2>&1 || {
        error "Se necesita sudo para modificar Netplan."
        exit 1
    }

    ssh_flag=0
    if [[ -n "${SSH_CONNECTION:-}" || -n "${SSH_TTY:-}" ]]; then
        ssh_flag=1
    fi

    exec sudo env SCRIPT_STARTED_VIA_SSH="$ssh_flag" bash "$0" "$@"
fi

# ---------- Requisitos ----------
for command_name in ip netplan python3 flock timeout install cp rm awk sed grep sort; do
    command -v "$command_name" >/dev/null 2>&1 || \
        die "No se ha encontrado el comando requerido: $command_name"
done

[[ -t 0 ]] || die "Este script necesita una terminal interactiva."

# Evita dos cambios simultáneos de red.
exec 9>/run/lock/configurar-ip-fija.lock
flock -n 9 || die "Ya hay otra ejecución de este script activa."

WORK_DIR="$(mktemp -d -t configurar-ip-fija.XXXXXXXX)"
CONFIG_INSTALLED=0
CONFIG_CONFIRMED=0
HAD_TARGET_FILE=0
TARGET_FILE=""
TARGET_BACKUP=""

restore_previous_configuration() {
    [[ "$CONFIG_INSTALLED" -eq 1 ]] || return 0

    warn "Restaurando la configuración de red anterior..."

    if (( HAD_TARGET_FILE == 1 )); then
        install -m 0600 -o root -g root -- "$TARGET_BACKUP" "$TARGET_FILE"
    else
        rm -f -- "$TARGET_FILE"
    fi

    if ! netplan generate; then
        error "No se pudo regenerar Netplan durante la restauración."
        return 1
    fi

    if ! timeout --signal=TERM --kill-after=10s 60s netplan apply; then
        error "No se pudo aplicar automáticamente la configuración anterior."
        error "Revisa /etc/netplan y ejecuta: sudo netplan apply"
        return 1
    fi

    CONFIG_INSTALLED=0
    ok "Configuración anterior restaurada."
}

cleanup() {
    local exit_code=$?
    trap - EXIT HUP INT TERM

    if (( CONFIG_INSTALLED == 1 && CONFIG_CONFIRMED == 0 )); then
        restore_previous_configuration || true
    fi

    rm -rf -- "$WORK_DIR"
    exit "$exit_code"
}
trap cleanup EXIT HUP INT TERM

# ---------- Funciones auxiliares ----------
yaml_quote() {
    local value=$1
    value=${value//\'/\'\'}
    printf "'%s'" "$value"
}

is_ignored_interface() {
    case "$1" in
        lo|docker*|br-*|veth*|virbr*|tailscale*|zt*|wg*)
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

validate_interface_cidr() {
    python3 - "$1" <<'PY'
import ipaddress
import sys

try:
    iface = ipaddress.IPv4Interface(sys.argv[1])
except ValueError:
    raise SystemExit(1)

network = iface.network
if iface.ip.is_unspecified or iface.ip.is_multicast or iface.ip.is_loopback:
    raise SystemExit(1)

if network.prefixlen <= 30 and iface.ip in (network.network_address, network.broadcast_address):
    raise SystemExit(1)
PY
}

validate_gateway_for_cidr() {
    python3 - "$1" "$2" <<'PY'
import ipaddress
import sys

try:
    iface = ipaddress.IPv4Interface(sys.argv[1])
    gateway = ipaddress.IPv4Address(sys.argv[2])
except ValueError:
    raise SystemExit(1)

if gateway not in iface.network:
    raise SystemExit(2)
if gateway == iface.ip:
    raise SystemExit(3)
if gateway.is_unspecified or gateway.is_multicast or gateway.is_loopback:
    raise SystemExit(4)
PY
}

validate_ipv4() {
    python3 - "$1" <<'PY'
import ipaddress
import sys

try:
    value = ipaddress.IPv4Address(sys.argv[1])
except ValueError:
    raise SystemExit(1)

if value.is_unspecified or value.is_multicast:
    raise SystemExit(1)
PY
}

cidr_netmask() {
    python3 - "$1" <<'PY'
import ipaddress
import sys
print(ipaddress.IPv4Interface(sys.argv[1]).network.netmask)
PY
}

cidr_bare_ip() {
    printf '%s\n' "${1%%/*}"
}

get_current_dns() {
    local iface=$1
    local raw=""

    if command -v resolvectl >/dev/null 2>&1; then
        raw="$(resolvectl dns "$iface" 2>/dev/null | sed 's/^[^:]*:[[:space:]]*//' || true)"
    fi

    if [[ -z "$raw" && -r /run/systemd/resolve/resolv.conf ]]; then
        raw="$(awk '$1 == "nameserver" {print $2}' /run/systemd/resolve/resolv.conf | tr '\n' ' ')"
    fi

    printf '%s\n' "$raw" |
        tr ', ' '\n' |
        awk '
            /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/ &&
            $0 != "127.0.0.53" &&
            !seen[$0]++ {print}
        '
}

detect_netplan_definition() {
    local iface=$1
    local mac=$2
    local merged_file="$WORK_DIR/netplan-merged.yaml"

    netplan get > "$merged_file" 2>/dev/null || true

    if python3 -c 'import yaml' >/dev/null 2>&1 && [[ -s "$merged_file" ]]; then
        python3 - "$merged_file" "$iface" "$mac" <<'PY'
import fnmatch
import sys
import yaml

path, iface, mac = sys.argv[1:4]

try:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
except Exception:
    data = {}

network = data.get("network", data)
sections = ("ethernets", "wifis", "bridges", "bonds", "vlans")
matches = []

for section in sections:
    definitions = network.get(section, {}) or {}
    for netdef_id, cfg in definitions.items():
        cfg = cfg or {}
        score = 0

        if str(netdef_id) == iface:
            score = max(score, 100)

        if str(cfg.get("set-name", "")) == iface:
            score = max(score, 90)

        match = cfg.get("match", {}) or {}

        match_mac = str(match.get("macaddress", "")).lower()
        if mac and match_mac == mac.lower():
            score = max(score, 80)

        match_name = str(match.get("name", ""))
        if match_name and fnmatch.fnmatch(iface, match_name):
            score = max(score, 70)

        if score:
            matches.append((score, section, str(netdef_id), cfg.get("dhcp4")))

if matches:
    matches.sort(reverse=True)
    _, section, netdef_id, dhcp4 = matches[0]
    print(section)
    print(netdef_id)
    print("true" if dhcp4 is True else "false" if dhcp4 is False else "unknown")
else:
    print("")
    print("")
    print("unknown")
PY
        return
    fi

    printf '\n\nunknown\n'
}

join_by_space() {
    local IFS=' '
    printf '%s' "$*"
}

normalise_dns_list() {
    local input=$1
    local item
    local -A seen=()
    local -a result=()

    while IFS= read -r item; do
        [[ -n "$item" ]] || continue
        validate_ipv4 "$item" || return 1

        if [[ -z "${seen[$item]+x}" ]]; then
            seen["$item"]=1
            result+=("$item")
        fi
    done < <(printf '%s\n' "$input" | tr ',;' '  ' | tr ' ' '\n')

    (( ${#result[@]} > 0 )) || return 1
    printf '%s\n' "${result[@]}"
}

# ---------- Inicio ----------
printf '%b%s %s%b\n' "$C_BOLD" "$SCRIPT_NAME" "$VERSION" "$C_RESET"
printf 'Detecta la configuración DHCP actual y permite convertirla en fija.\n\n'

DEFAULT_ROUTE_LINE="$(ip -4 route show default | head -n 1 || true)"
DEFAULT_IFACE="$(awk '
    {
        for (i = 1; i <= NF; i++) {
            if ($i == "dev" && (i + 1) <= NF) {
                print $(i + 1)
                exit
            }
        }
    }
' <<< "$DEFAULT_ROUTE_LINE")"
DEFAULT_IFACE="${DEFAULT_IFACE%%@*}"

declare -a INTERFACES=()
while IFS= read -r iface; do
    iface="${iface%%@*}"
    [[ -n "$iface" ]] || continue

    if is_ignored_interface "$iface" && [[ "$iface" != "$DEFAULT_IFACE" ]]; then
        continue
    fi

    already=0
    for existing in "${INTERFACES[@]}"; do
        if [[ "$existing" == "$iface" ]]; then
            already=1
            break
        fi
    done
    (( already == 0 )) && INTERFACES+=("$iface")
done < <(ip -o -4 address show scope global | awk '{print $2}')

(( ${#INTERFACES[@]} > 0 )) || die "No se encontró ninguna interfaz con una dirección IPv4 global."

printf '%bInterfaces IPv4 detectadas:%b\n' "$C_BOLD" "$C_RESET"
default_selection=1

for i in "${!INTERFACES[@]}"; do
    iface="${INTERFACES[$i]}"
    address="$(ip -o -4 address show dev "$iface" scope global | awk 'NR == 1 {print $4}')"
    marker=""

    if [[ "$iface" == "$DEFAULT_IFACE" ]]; then
        marker=" [ruta predeterminada]"
        default_selection=$((i + 1))
    fi

    printf '  %d) %-15s %-18s%s\n' "$((i + 1))" "$iface" "$address" "$marker"
done

while true; do
    read -r -p "Interfaz que quieres configurar [$default_selection]: " selection
    selection="${selection:-$default_selection}"

    if [[ "$selection" =~ ^[0-9]+$ ]] &&
       (( selection >= 1 && selection <= ${#INTERFACES[@]} )); then
        break
    fi

    warn "Elige un número entre 1 y ${#INTERFACES[@]}."
done

IFACE="${INTERFACES[$((selection - 1))]}"
MAC_ADDRESS="$(cat "/sys/class/net/$IFACE/address" 2>/dev/null || true)"

ROUTE_LINE="$(ip -4 route show default dev "$IFACE" | head -n 1 || true)"
CURRENT_GATEWAY="$(awk '
    {
        for (i = 1; i <= NF; i++) {
            if ($i == "via" && (i + 1) <= NF) {
                print $(i + 1)
                exit
            }
        }
    }
' <<< "$ROUTE_LINE")"

ROUTE_SOURCE="$(awk '
    {
        for (i = 1; i <= NF; i++) {
            if ($i == "src" && (i + 1) <= NF) {
                print $(i + 1)
                exit
            }
        }
    }
' <<< "$ROUTE_LINE")"

CURRENT_CIDR=""
if [[ -n "$ROUTE_SOURCE" ]]; then
    CURRENT_CIDR="$(ip -o -4 address show dev "$IFACE" scope global |
        awk -v source="$ROUTE_SOURCE" '$4 ~ ("^" source "/") {print $4; exit}')"
fi
if [[ -z "$CURRENT_CIDR" ]]; then
    CURRENT_CIDR="$(ip -o -4 address show dev "$IFACE" scope global | awk 'NR == 1 {print $4}')"
fi

[[ -n "$CURRENT_CIDR" ]] || die "No se pudo determinar la dirección IPv4 actual de $IFACE."
[[ -n "$CURRENT_GATEWAY" ]] || die "No se pudo determinar la puerta de enlace de $IFACE."

CURRENT_IP="$(cidr_bare_ip "$CURRENT_CIDR")"
CURRENT_PREFIX="${CURRENT_CIDR#*/}"
CURRENT_NETMASK="$(cidr_netmask "$CURRENT_CIDR")"

ROUTE_METRIC="$(awk '
    {
        for (i = 1; i <= NF; i++) {
            if ($i == "metric" && (i + 1) <= NF) {
                print $(i + 1)
                exit
            }
        }
    }
' <<< "$ROUTE_LINE")"

mapfile -t CURRENT_DNS < <(get_current_dns "$IFACE")
if (( ${#CURRENT_DNS[@]} == 0 )); then
    CURRENT_DNS=("$CURRENT_GATEWAY" "1.1.1.1")
fi
CURRENT_DNS_TEXT="$(join_by_space "${CURRENT_DNS[@]}")"

mapfile -t NETDEF_INFO < <(detect_netplan_definition "$IFACE" "$MAC_ADDRESS")
NETDEF_SECTION="${NETDEF_INFO[0]:-}"
NETDEF_ID="${NETDEF_INFO[1]:-}"
NETPLAN_DHCP4="${NETDEF_INFO[2]:-unknown}"

DYNAMIC_ADDRESS=0
if ip -o -4 address show dev "$IFACE" scope global | grep -qw dynamic; then
    DYNAMIC_ADDRESS=1
fi

DHCP_TEXT="No confirmado"
if (( DYNAMIC_ADDRESS == 1 )) || [[ "$NETPLAN_DHCP4" == "true" ]]; then
    DHCP_TEXT="Sí"
elif [[ "$NETPLAN_DHCP4" == "false" ]]; then
    DHCP_TEXT="No"
fi

printf '\n%bConfiguración actual:%b\n' "$C_BOLD" "$C_RESET"
printf '  Interfaz:           %s\n' "$IFACE"
printf '  MAC:                %s\n' "${MAC_ADDRESS:-No disponible}"
printf '  IPv4:               %s\n' "$CURRENT_IP"
printf '  Prefijo:            /%s\n' "$CURRENT_PREFIX"
printf '  Máscara:            %s\n' "$CURRENT_NETMASK"
printf '  Puerta de enlace:   %s\n' "$CURRENT_GATEWAY"
printf '  DNS:                %s\n' "$CURRENT_DNS_TEXT"
printf '  Obtenida por DHCP:  %s\n' "$DHCP_TEXT"
[[ -n "$ROUTE_METRIC" ]] && printf '  Métrica de ruta:    %s\n' "$ROUTE_METRIC"

if [[ "$DHCP_TEXT" == "No" ]]; then
    warn "La interfaz ya parece tener una configuración IPv4 estática."
    read -r -p "¿Quieres reemplazarla de todos modos? [s/N]: " replace_static
    [[ "${replace_static,,}" == "s" || "${replace_static,,}" == "si" ]] || exit 0
elif [[ "$DHCP_TEXT" == "No confirmado" ]]; then
    warn "No se ha podido confirmar con seguridad que la dirección proceda de DHCP."
fi

printf '\n'
read -r -p "¿Quieres convertir esta configuración en fija? [S/n]: " make_static
make_static="${make_static:-s}"
[[ "${make_static,,}" == "s" || "${make_static,,}" == "si" ]] || {
    info "No se ha realizado ningún cambio."
    exit 0
}

printf '\n'
warn "La IP fija debe estar reservada en el router o fuera de su rango DHCP."
warn "Si no lo haces, el router podría entregar la misma IP a otro dispositivo."

while true; do
    read -r -p "Dirección fija en formato IP/prefijo [$CURRENT_CIDR]: " STATIC_CIDR
    STATIC_CIDR="${STATIC_CIDR:-$CURRENT_CIDR}"

    if [[ "$STATIC_CIDR" != */* ]]; then
        STATIC_CIDR="$STATIC_CIDR/$CURRENT_PREFIX"
    fi

    if validate_interface_cidr "$STATIC_CIDR"; then
        break
    fi

    warn "Dirección o prefijo no válidos. Ejemplo: 192.168.1.50/24"
done

while true; do
    read -r -p "Puerta de enlace [$CURRENT_GATEWAY]: " STATIC_GATEWAY
    STATIC_GATEWAY="${STATIC_GATEWAY:-$CURRENT_GATEWAY}"

    set +e
    validate_gateway_for_cidr "$STATIC_CIDR" "$STATIC_GATEWAY"
    gateway_status=$?
    set -e

    case "$gateway_status" in
        0) break ;;
        2) warn "La puerta de enlace no pertenece a la misma subred que la IP." ;;
        3) warn "La puerta de enlace no puede ser la propia IP del servidor." ;;
        *) warn "Puerta de enlace IPv4 no válida." ;;
    esac
done

while true; do
    read -r -p "Servidores DNS separados por espacios o comas [$CURRENT_DNS_TEXT]: " DNS_INPUT
    DNS_INPUT="${DNS_INPUT:-$CURRENT_DNS_TEXT}"

    if mapfile -t STATIC_DNS < <(normalise_dns_list "$DNS_INPUT"); then
        (( ${#STATIC_DNS[@]} > 0 )) && break
    fi

    warn "Introduce al menos una dirección DNS IPv4 válida."
done

STATIC_IP="$(cidr_bare_ip "$STATIC_CIDR")"

if (( STARTED_VIA_SSH == 1 )) && [[ "$STATIC_IP" != "$CURRENT_IP" ]]; then
    printf '\n'
    warn "Estás conectado mediante SSH y has elegido una IP diferente."
    warn "La sesión probablemente se cortará al aplicar el cambio."
    warn "Es más seguro ejecutar el script desde la consola local o conservar la IP actual."
    read -r -p "Escribe CAMBIAR para continuar: " remote_confirmation
    [[ "$remote_confirmation" == "CAMBIAR" ]] || die "Operación cancelada."
fi

printf '\n%bConfiguración propuesta:%b\n' "$C_BOLD" "$C_RESET"
printf '  Interfaz:           %s\n' "$IFACE"
printf '  Dirección fija:     %s\n' "$STATIC_CIDR"
printf '  Puerta de enlace:   %s\n' "$STATIC_GATEWAY"
STATIC_DNS_TEXT="$(join_by_space "${STATIC_DNS[@]}")"
printf '  DNS:                %s\n' "$STATIC_DNS_TEXT"
printf '  Archivo Netplan:    /etc/netplan/99-ip-fija-%s.yaml\n' "$IFACE"

printf '\n'
read -r -p "Escribe SI para aplicar esta configuración: " final_confirmation
[[ "$final_confirmation" == "SI" ]] || die "Operación cancelada."

# ---------- Determinar la definición Netplan ----------
if [[ -z "$NETDEF_SECTION" || -z "$NETDEF_ID" ]]; then
    if [[ -d "/sys/class/net/$IFACE/wireless" ]]; then
        die "No se localizó la definición Netplan de la interfaz Wi-Fi $IFACE."
    fi
    NETDEF_SECTION="ethernets"
    NETDEF_ID="$IFACE"
fi

SAFE_IFACE="$(printf '%s' "$IFACE" | sed 's/[^A-Za-z0-9_.-]/_/g')"
TARGET_FILE="/etc/netplan/99-ip-fija-${SAFE_IFACE}.yaml"
TARGET_BACKUP="$WORK_DIR/original-target.yaml"
CANDIDATE="$WORK_DIR/candidate.yaml"

BACKUP_TIMESTAMP="$(date '+%Y%m%d-%H%M%S')"
BACKUP_DIR="/var/backups/netplan-ip-fija-$BACKUP_TIMESTAMP"
install -d -m 0700 -o root -g root -- "$BACKUP_DIR"

# Conserva una copia completa para consulta.
shopt -s nullglob
NETPLAN_FILES=(/etc/netplan/*.yaml /etc/netplan/*.yml)
if (( ${#NETPLAN_FILES[@]} > 0 )); then
    cp -a -- "${NETPLAN_FILES[@]}" "$BACKUP_DIR/"
fi
shopt -u nullglob

if [[ -e "$TARGET_FILE" ]]; then
    cp -a -- "$TARGET_FILE" "$TARGET_BACKUP"
    HAD_TARGET_FILE=1
fi

NETDEF_ID_YAML="$(yaml_quote "$NETDEF_ID")"

{
    printf '# Generado por %s %s el %s\n' "$SCRIPT_NAME" "$VERSION" "$(date '+%Y-%m-%d %H:%M:%S')"
    printf '# Configuración IPv4 estática para %s.\n' "$IFACE"
    printf 'network:\n'
    printf '  version: 2\n'
    printf '  %s:\n' "$NETDEF_SECTION"
    printf '    %s:\n' "$NETDEF_ID_YAML"
    printf '      dhcp4: false\n'
    printf '      addresses:\n'
    printf '        - %s\n' "$STATIC_CIDR"
    printf '      routes:\n'
    printf '        - to: default\n'
    printf '          via: %s\n' "$STATIC_GATEWAY"

    if [[ -n "$ROUTE_METRIC" && "$ROUTE_METRIC" =~ ^[0-9]+$ ]]; then
        printf '          metric: %s\n' "$ROUTE_METRIC"
    fi

    printf '      nameservers:\n'
    printf '        addresses:\n'
    for dns in "${STATIC_DNS[@]}"; do
        printf '          - %s\n' "$dns"
    done
} > "$CANDIDATE"

install -m 0600 -o root -g root -- "$CANDIDATE" "$TARGET_FILE"
CONFIG_INSTALLED=1

info "Validando la configuración de Netplan..."
if ! netplan generate; then
    die "La configuración no es válida. Se restaurará la anterior."
fi
ok "Sintaxis de Netplan válida."

printf '\n'
warn "Netplan aplicará la configuración durante 120 segundos."
warn "Debes confirmar en pantalla que la conexión funciona."
warn "Si no confirmas, se restaurará automáticamente la configuración anterior."
printf '\n'

set +e
netplan try --timeout 120
TRY_STATUS=$?
set -e

if (( TRY_STATUS != 0 )); then
    die "La configuración no fue confirmada. Se restaurará la anterior."
fi

# ---------- Verificación ----------
sleep 2

if ! ip -o -4 address show dev "$IFACE" scope global |
     awk '{print $4}' |
     grep -Fxq "$STATIC_CIDR"; then
    die "La dirección $STATIC_CIDR no aparece activa en $IFACE."
fi

if ! ip -4 route show default dev "$IFACE" |
     grep -Eq "(^|[[:space:]])via[[:space:]]+$STATIC_GATEWAY([[:space:]]|$)"; then
    die "No aparece una ruta predeterminada mediante $STATIC_GATEWAY."
fi

CONFIG_CONFIRMED=1
CONFIG_INSTALLED=0

# ---------- Script de restauración ----------
RESTORE_SCRIPT="$BACKUP_DIR/restaurar-configuracion-anterior.sh"
{
    printf '#!/usr/bin/env bash\n'
    printf 'set -Eeuo pipefail\n\n'
    printf 'if (( EUID != 0 )); then\n'
    printf '    exec sudo bash "$0" "$@"\n'
    printf 'fi\n\n'
    printf 'TARGET_FILE=%q\n' "$TARGET_FILE"

    if (( HAD_TARGET_FILE == 1 )); then
        ORIGINAL_COPY="$BACKUP_DIR/$(basename "$TARGET_FILE")"
        printf 'install -m 0600 -o root -g root -- %q "$TARGET_FILE"\n' "$ORIGINAL_COPY"
    else
        printf 'rm -f -- "$TARGET_FILE"\n'
    fi

    printf 'netplan generate\n'
    printf 'netplan try --timeout 120\n'
} > "$RESTORE_SCRIPT"
chmod 0700 "$RESTORE_SCRIPT"

printf '\n'
ok "La dirección IPv4 fija se ha configurado correctamente."
printf '  Interfaz:             %s\n' "$IFACE"
printf '  Dirección:            %s\n' "$STATIC_CIDR"
printf '  Puerta de enlace:     %s\n' "$STATIC_GATEWAY"
printf '  DNS:                  %s\n' "$STATIC_DNS_TEXT"
printf '  Archivo Netplan:      %s\n' "$TARGET_FILE"
printf '  Copia de seguridad:   %s\n' "$BACKUP_DIR"
printf '  Restauración:         %s\n' "$RESTORE_SCRIPT"

printf '\n'
warn "Recuerda reservar $STATIC_IP en el router o excluirla del rango DHCP."
printf 'Puedes comprobar la configuración con:\n'
printf '  ip -4 address show dev %s\n' "$IFACE"
printf '  ip -4 route show dev %s\n' "$IFACE"
printf '  netplan status %s\n' "$IFACE"
