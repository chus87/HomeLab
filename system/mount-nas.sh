#!/usr/bin/env bash
#
# montar_nas.sh
# Detecta recursos SMB/CIFS y NFS de un NAS, comprueba sus permisos,
# monta el recurso elegido y añade una entrada segura a /etc/fstab.
#
# Diseñado para Ubuntu y derivados basados en APT.

set -Eeuo pipefail
IFS=$'\n\t'

SCRIPT_NAME="${0##*/}"
VERSION="1.1.0"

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

# ---------- Usuario que lanzó el script ----------
CALLING_USER="${SUDO_USER:-${USER:-}}"
if [[ -z "$CALLING_USER" ]] || ! id "$CALLING_USER" >/dev/null 2>&1; then
    CALLING_USER="$(id -un)"
fi
CALLING_UID="$(id -u "$CALLING_USER")"
CALLING_GID="$(id -g "$CALLING_USER")"

as_root() {
    if (( EUID == 0 )); then
        "$@"
    else
        sudo -- "$@"
    fi
}

as_caller() {
    if (( EUID == CALLING_UID )); then
        "$@"
    else
        sudo -u "$CALLING_USER" -- "$@"
    fi
}

# ---------- Temporales, estado y limpieza ----------
WORK_DIR=""
TEST_MOUNT=""
SMB_AUTH_FILE=""
SMB_MOUNT_CRED_TMP=""
MOUNT_POINT=""
MOUNT_POINT_CREATED=0
FINAL_CREDENTIALS=""
FINAL_CREDENTIALS_BACKUP=""
FINAL_CREDENTIALS_EXISTED=0
FINAL_CREDENTIALS_CHANGED=0
CREDENTIALS_STAGE=""
FSTAB_STAGE=""
FSTAB_BACKUP=""
FSTAB_MODIFIED=0
SUCCESS=0
LOCK_FILE="/run/lock/montar_nas.lock"

safe_unmount() {
    local target=${1:-}
    [[ -n "$target" ]] || return 0

    if mountpoint -q -- "$target" 2>/dev/null; then
        if ! as_root timeout --signal=TERM --kill-after=3s 10s \
            umount -- "$target" >/dev/null 2>&1; then
            as_root timeout --signal=TERM --kill-after=3s 10s \
                umount -l -- "$target" >/dev/null 2>&1 || true
        fi
    fi
}

cleanup_test_mount() {
    safe_unmount "$TEST_MOUNT"
}

cleanup() {
    local exit_code=$?
    local failed=0
    local rollback_stage=""
    trap - EXIT INT TERM

    (( exit_code != 0 || SUCCESS == 0 )) && failed=1
    if (( failed && exit_code == 0 )); then
        exit_code=1
    fi

    cleanup_test_mount

    [[ -n "$CREDENTIALS_STAGE" ]] && \
        as_root rm -f -- "$CREDENTIALS_STAGE" >/dev/null 2>&1 || true
    [[ -n "$FSTAB_STAGE" ]] && \
        as_root rm -f -- "$FSTAB_STAGE" >/dev/null 2>&1 || true

    if (( failed )); then
        if [[ -n "$MOUNT_POINT" ]] && mountpoint -q -- "$MOUNT_POINT" 2>/dev/null; then
            safe_unmount "$MOUNT_POINT"
        fi

        if (( FSTAB_MODIFIED )) && [[ -n "$FSTAB_BACKUP" && -f "$FSTAB_BACKUP" ]]; then
            rollback_stage="/etc/.fstab.rollback.$$"
            if as_root cp -a -- "$FSTAB_BACKUP" "$rollback_stage" >/dev/null 2>&1 && \
               as_root mv -f -- "$rollback_stage" /etc/fstab >/dev/null 2>&1; then
                as_root systemctl daemon-reload >/dev/null 2>&1 || true
            else
                as_root rm -f -- "$rollback_stage" >/dev/null 2>&1 || true
                warn "No se pudo restaurar /etc/fstab desde $FSTAB_BACKUP."
            fi
        fi

        if (( FINAL_CREDENTIALS_CHANGED )) && [[ -n "$FINAL_CREDENTIALS" ]]; then
            if (( FINAL_CREDENTIALS_EXISTED )) && [[ -n "$FINAL_CREDENTIALS_BACKUP" ]]; then
                as_root cp -a -- \
                    "$FINAL_CREDENTIALS_BACKUP" "$FINAL_CREDENTIALS" >/dev/null 2>&1 || \
                    warn "No se pudo restaurar el archivo de credenciales anterior."
            else
                as_root rm -f -- "$FINAL_CREDENTIALS" >/dev/null 2>&1 || true
            fi
        fi

        if (( MOUNT_POINT_CREATED )) && [[ -n "$MOUNT_POINT" ]]; then
            as_root rmdir -- "$MOUNT_POINT" >/dev/null 2>&1 || true
        fi
    fi

    if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
        rm -rf -- "$WORK_DIR" >/dev/null 2>&1 || true
    fi
    exit "$exit_code"
}
trap cleanup EXIT INT TERM

# ---------- Funciones auxiliares ----------
is_ipv4() {
    local ip=$1 part
    local -a octets
    IFS='.' read -r -a octets <<< "$ip"
    [[ ${#octets[@]} -eq 4 ]] || return 1
    for part in "${octets[@]}"; do
        [[ "$part" =~ ^[0-9]{1,3}$ ]] || return 1
        (( 10#$part >= 0 && 10#$part <= 255 )) || return 1
    done
}

package_installed() {
    dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q '^install ok installed$'
}

install_dependencies() {
    local -a missing_packages=()
    local -a missing_commands=()
    local package command_name
    local apt_status=0

    command -v apt-get >/dev/null 2>&1 || \
        die "No se ha encontrado apt-get. Este script está pensado para Ubuntu o Debian."

    for package in smbclient cifs-utils nfs-common; do
        package_installed "$package" || missing_packages+=("$package")
    done

    if (( ${#missing_packages[@]} == 0 )); then
        ok "Las dependencias necesarias ya están instaladas."
        return 0
    fi

    info "Se instalarán los paquetes necesarios: ${missing_packages[*]}"

    # apt puede devolver error por otro paquete pendiente del sistema (por ejemplo,
    # un módulo DKMS), aunque las herramientas NAS sí se hayan instalado. Por eso
    # no se aborta inmediatamente: primero se comprueban los ejecutables requeridos.
    set +e
    as_root apt-get update
    apt_status=$?
    if (( apt_status == 0 )); then
        as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing_packages[@]}"
        apt_status=$?
    fi
    set -e

    for command_name in smbclient mount.cifs showmount mount.nfs; do
        command -v "$command_name" >/dev/null 2>&1 || missing_commands+=("$command_name")
    done

    if (( ${#missing_commands[@]} > 0 )); then
        die "No se pudieron instalar todas las herramientas necesarias. Faltan: ${missing_commands[*]}. Corrige primero el estado de APT/DPKG y vuelve a ejecutar el script."
    fi

    if (( apt_status != 0 )); then
        warn "APT terminó con errores causados por otros paquetes del sistema, pero las herramientas SMB/NFS necesarias están disponibles. El script continuará."
        warn "Conviene reparar después APT/DPKG; este problema no pertenece al montaje del NAS."
    else
        ok "Dependencias instaladas."
    fi
}

fstab_escape() {
    local value=$1
    value=${value//\\/\\134}
    value=${value// /\\040}
    value=${value//$'\t'/\\011}
    value=${value//#/\\043}
    printf '%s' "$value"
}

fstab_unescape() {
    local value=$1
    value=${value//\\040/ }
    value=${value//\\011/$'\t'}
    value=${value//\\043/#}
    value=${value//\\134/\\}
    printf '%s' "$value"
}

fstab_has_target() {
    local wanted=$1 line source target rest decoded_target

    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[[:space:]]*$ ]] && continue
        [[ "$line" =~ ^[[:space:]]*# ]] && continue

        IFS=$' \t' read -r source target rest <<< "$line"
        [[ -n "${target:-}" ]] || continue

        decoded_target="$(fstab_unescape "$target")"
        if [[ "$(realpath -m -- "$decoded_target")" == "$wanted" ]]; then
            return 0
        fi
    done < /etc/fstab

    return 1
}

access_description() {
    case "$1" in
        RW) printf 'Lectura/escritura' ;;
        RW_UNCONFIRMED) printf 'RW no confirmada en la raíz' ;;
        RO) printf 'Solo lectura' ;;
        *) printf 'Desconocido' ;;
    esac
}

sanitize_filename() {
    printf '%s' "$1" | sed 's/[^A-Za-z0-9._-]/_/g; s/__*/_/g'
}

short_error() {
    # Reduce mensajes muy largos y evita líneas vacías repetidas.
    printf '%s\n' "$1" | sed '/^[[:space:]]*$/d' | tail -n 8
}

# Recursos encontrados.
declare -a RESOURCE_TYPE=()
declare -a RESOURCE_SOURCE=()
declare -a RESOURCE_ACCESS=()
declare -a RESOURCE_LABEL=()

add_resource() {
    local type=$1 source=$2 access=$3 label=$4
    local i
    for i in "${!RESOURCE_TYPE[@]}"; do
        if [[ "${RESOURCE_TYPE[$i]}" == "$type" && "${RESOURCE_SOURCE[$i]}" == "$source" ]]; then
            return 0
        fi
    done
    RESOURCE_TYPE+=("$type")
    RESOURCE_SOURCE+=("$source")
    RESOURCE_ACCESS+=("$access")
    RESOURCE_LABEL+=("$label")
}

TEST_ACCESS=""

check_read_access() {
    as_caller timeout --signal=TERM --kill-after=2s 8s \
        ls -A -- "$TEST_MOUNT" >/dev/null 2>&1
}

check_write_access() {
    local test_file="$TEST_MOUNT/.prueba_escritura_nas_${CALLING_UID}_$$_${RANDOM}"

    if as_caller timeout --signal=TERM --kill-after=2s 8s \
        touch -- "$test_file" >/dev/null 2>&1; then
        as_caller rm -f -- "$test_file" >/dev/null 2>&1 || \
            as_root rm -f -- "$test_file" >/dev/null 2>&1 || true
        return 0
    fi
    return 1
}

test_smb_share() {
    local share=$1
    local source="//$NAS_IP/$share"
    local common_opts="credentials=$SMB_MOUNT_CRED_TMP,uid=$CALLING_UID,gid=$CALLING_GID,iocharset=utf8,noperm,file_mode=0660,dir_mode=0770,nosuid,nodev"
    local mounted_as_ro=0

    TEST_ACCESS=""
    cleanup_test_mount

    if ! as_root timeout --signal=TERM --kill-after=5s 25s \
        mount -t cifs -o "rw,$common_opts" "$source" "$TEST_MOUNT" >/dev/null 2>&1; then
        if ! as_root timeout --signal=TERM --kill-after=5s 25s \
            mount -t cifs -o "ro,$common_opts" "$source" "$TEST_MOUNT" >/dev/null 2>&1; then
            cleanup_test_mount
            return 1
        fi
        mounted_as_ro=1
    fi

    if ! check_read_access; then
        cleanup_test_mount
        return 1
    fi

    if (( mounted_as_ro )); then
        TEST_ACCESS="RO"
    elif check_write_access; then
        TEST_ACCESS="RW"
    else
        # El montaje RW funciona, pero la raíz del recurso no permite crear archivos.
        # Puede haber subdirectorios escribibles, por lo que no se fuerza RO automáticamente.
        TEST_ACCESS="RW_UNCONFIRMED"
    fi

    cleanup_test_mount
    return 0
}

test_nfs_export() {
    local export_path=$1
    local source="$NAS_IP:$export_path"
    local mounted_as_ro=0

    TEST_ACCESS=""
    cleanup_test_mount

    # soft/timeo/retrans se usan solamente en la prueba para evitar bloqueos largos.
    # La entrada definitiva usa el comportamiento NFS normal (hard).
    if ! as_root timeout --signal=TERM --kill-after=5s 25s \
        mount -t nfs -o "rw,soft,timeo=20,retrans=1,nosuid,nodev" \
        "$source" "$TEST_MOUNT" >/dev/null 2>&1; then
        if ! as_root timeout --signal=TERM --kill-after=5s 25s \
            mount -t nfs -o "ro,soft,timeo=20,retrans=1,nosuid,nodev" \
            "$source" "$TEST_MOUNT" >/dev/null 2>&1; then
            cleanup_test_mount
            return 1
        fi
        mounted_as_ro=1
    fi

    if ! check_read_access; then
        cleanup_test_mount
        return 1
    fi

    if (( mounted_as_ro )); then
        TEST_ACCESS="RO"
    elif check_write_access; then
        TEST_ACCESS="RW"
    else
        # El montaje RW funciona, pero la raíz del recurso no permite crear archivos.
        # Puede haber subdirectorios escribibles, por lo que no se fuerza RO automáticamente.
        TEST_ACCESS="RW_UNCONFIRMED"
    fi

    cleanup_test_mount
    return 0
}

# ---------- Inicio ----------
printf '%b%s %s%b\n' "$C_BOLD" "$SCRIPT_NAME" "$VERSION" "$C_RESET"
printf 'Detecta, prueba y configura recursos SMB/CIFS y NFS en Ubuntu.\n\n'

if (( EUID != 0 )); then
    command -v sudo >/dev/null 2>&1 || die "Se necesita sudo para instalar paquetes, montar y modificar /etc/fstab."
    info "Solicitando permisos administrativos..."
    sudo -v
fi

# Evita dos ejecuciones simultáneas modificando credenciales o /etc/fstab.
as_root install -d -m 0755 -o root -g root /run/lock
as_root touch "$LOCK_FILE"
as_root chown root:root "$LOCK_FILE"
as_root chmod 0666 "$LOCK_FILE"
exec 9>"$LOCK_FILE"
flock -n 9 || die "Ya hay otra ejecución de $SCRIPT_NAME en curso."

install_dependencies

for command_name in smbclient mount.cifs showmount mount.nfs findmnt mountpoint timeout realpath flock install; do
    command -v "$command_name" >/dev/null 2>&1 || \
        die "No se ha encontrado el comando requerido: $command_name"
done

WORK_DIR="$(mktemp -d -t montar-nas.XXXXXXXX)"
as_root chown "$CALLING_UID:$CALLING_GID" "$WORK_DIR"
chmod 700 "$WORK_DIR"
TEST_MOUNT="$WORK_DIR/montaje-prueba"
SMB_AUTH_FILE="$WORK_DIR/smbclient-auth"
SMB_MOUNT_CRED_TMP="$WORK_DIR/mount-cifs-credentials"
mkdir -m 700 -- "$TEST_MOUNT"

while true; do
    read -r -p "IP IPv4 del NAS: " NAS_IP
    if is_ipv4 "$NAS_IP"; then
        break
    fi
    warn "La dirección no parece una IPv4 válida. Ejemplo: 192.168.1.50"
done

read -r -p "Usuario del NAS (puede ser DOMINIO\\usuario): " NAS_USERNAME
[[ -n "$NAS_USERNAME" ]] || die "El usuario no puede estar vacío."
read -r -s -p "Contraseña del NAS: " NAS_PASSWORD
printf '\n'

SMB_USERNAME="$NAS_USERNAME"
SMB_DOMAIN=""
if [[ "$NAS_USERNAME" == *\\* ]]; then
    SMB_DOMAIN="${NAS_USERNAME%%\\*}"
    SMB_USERNAME="${NAS_USERNAME#*\\}"
elif [[ "$NAS_USERNAME" == */* ]]; then
    SMB_DOMAIN="${NAS_USERNAME%%/*}"
    SMB_USERNAME="${NAS_USERNAME#*/}"
fi

umask 077
{
    printf 'username = %s\n' "$SMB_USERNAME"
    printf 'password = %s\n' "$NAS_PASSWORD"
    [[ -n "$SMB_DOMAIN" ]] && printf 'domain = %s\n' "$SMB_DOMAIN"
} > "$SMB_AUTH_FILE"

{
    printf 'username=%s\n' "$SMB_USERNAME"
    printf 'password=%s\n' "$NAS_PASSWORD"
    [[ -n "$SMB_DOMAIN" ]] && printf 'domain=%s\n' "$SMB_DOMAIN"
} > "$SMB_MOUNT_CRED_TMP"
chmod 600 "$SMB_AUTH_FILE" "$SMB_MOUNT_CRED_TMP"

printf '\n'
info "Buscando recursos SMB/CIFS y NFS en $NAS_IP..."

# ---------- Detección SMB ----------
SMB_RAW=""
SMB_STATUS=0
set +e
SMB_RAW="$(timeout --signal=TERM --kill-after=3s 20s \
    smbclient -g -L "$NAS_IP" -A "$SMB_AUTH_FILE" -d 0 2>&1)"
SMB_STATUS=$?
set -e

declare -a SMB_SHARES=()
while IFS= read -r share; do
    [[ -n "$share" ]] || continue
    SMB_SHARES+=("$share")
done < <(
    printf '%s\n' "$SMB_RAW" |
        awk -F'|' '$1 == "Disk" && $2 != "" {print $2}' |
        awk '!seen[$0]++'
)

if (( ${#SMB_SHARES[@]} > 0 )); then
    info "SMB/CIFS detectado: probando ${#SMB_SHARES[@]} recurso(s)..."
    for share in "${SMB_SHARES[@]}"; do
        printf '  - SMB %-35s ' "$share"
        if test_smb_share "$share"; then
            case "$TEST_ACCESS" in
                RW)
                    printf '%blectura y escritura%b\n' "$C_GREEN" "$C_RESET"
                    ;;
                RW_UNCONFIRMED)
                    printf '%bmontaje RW; escritura no confirmada en la raíz%b\n' "$C_YELLOW" "$C_RESET"
                    ;;
                RO)
                    printf '%bsolo lectura%b\n' "$C_YELLOW" "$C_RESET"
                    ;;
            esac
            add_resource "SMB" "//$NAS_IP/$share" "$TEST_ACCESS" "$share"
        else
            printf '%bsin acceso%b\n' "$C_RED" "$C_RESET"
        fi
    done
else
    if (( SMB_STATUS == 124 )); then
        warn "La consulta SMB agotó el tiempo de espera."
    elif (( SMB_STATUS != 0 )); then
        warn "No se pudieron enumerar recursos SMB con esas credenciales."
    fi
fi

# ---------- Detección NFS ----------
# NFS normalmente autoriza por IP/red y por UID/GID; no utiliza la contraseña SMB.
NFS_RAW=""
NFS_STATUS=0
set +e
NFS_RAW="$(timeout --signal=TERM --kill-after=3s 20s showmount -e "$NAS_IP" 2>&1)"
NFS_STATUS=$?
set -e

declare -a NFS_EXPORTS=()
while IFS= read -r export_path; do
    [[ -n "$export_path" ]] || continue
    NFS_EXPORTS+=("$export_path")
done < <(
    printf '%s\n' "$NFS_RAW" |
        sed -E \
            -e '/^[[:space:]]*Export list for/d' \
            -e '/^[[:space:]]*$/d' \
            -e 's/^[[:space:]]*//' \
            -e 's/[[:space:]]+(\*|[^[:space:]]+)[[:space:]]*$//' |
        awk '$0 ~ /^\// && !seen[$0]++'
)

# Algunos servidores NFSv4 no responden a showmount. Se intenta su pseudorraíz.
if (( ${#NFS_EXPORTS[@]} == 0 )); then
    cleanup_test_mount
    if as_root timeout --signal=TERM --kill-after=5s 20s \
        mount -t nfs4 -o "ro,soft,timeo=20,retrans=1,nosuid,nodev" \
        "$NAS_IP:/" "$TEST_MOUNT" >/dev/null 2>&1; then

        NFS_EXPORTS+=("/")

        # Añade directorios de primer nivel que puedan representar exportaciones NFSv4.
        while IFS= read -r -d '' directory; do
            relative="${directory#"$TEST_MOUNT"}"
            [[ -n "$relative" && "$relative" == /* ]] || continue
            NFS_EXPORTS+=("$relative")
        done < <(as_caller find "$TEST_MOUNT" -mindepth 1 -maxdepth 1 -type d -print0 2>/dev/null || true)

        cleanup_test_mount

        # Elimina duplicados conservando el orden.
        declare -A nfs_seen=()
        declare -a nfs_unique=()
        for export_path in "${NFS_EXPORTS[@]}"; do
            if [[ -z "${nfs_seen[$export_path]+x}" ]]; then
                nfs_seen["$export_path"]=1
                nfs_unique+=("$export_path")
            fi
        done
        NFS_EXPORTS=("${nfs_unique[@]}")
    fi
fi

if (( ${#NFS_EXPORTS[@]} > 0 )); then
    info "NFS detectado: probando ${#NFS_EXPORTS[@]} exportación(es) con el UID $CALLING_UID..."
    for export_path in "${NFS_EXPORTS[@]}"; do
        printf '  - NFS %-35s ' "$export_path"
        if test_nfs_export "$export_path"; then
            case "$TEST_ACCESS" in
                RW)
                    printf '%blectura y escritura%b\n' "$C_GREEN" "$C_RESET"
                    ;;
                RW_UNCONFIRMED)
                    printf '%bmontaje RW; escritura no confirmada en la raíz%b\n' "$C_YELLOW" "$C_RESET"
                    ;;
                RO)
                    printf '%bsolo lectura%b\n' "$C_YELLOW" "$C_RESET"
                    ;;
            esac
            add_resource "NFS" "$NAS_IP:$export_path" "$TEST_ACCESS" "$export_path"
        else
            printf '%bsin acceso%b\n' "$C_RED" "$C_RESET"
        fi
    done
else
    if (( NFS_STATUS == 124 )); then
        warn "La consulta NFS agotó el tiempo de espera."
    elif (( NFS_STATUS != 0 )); then
        warn "No se encontraron exportaciones NFS accesibles mediante showmount ni NFSv4."
    fi
fi

# Si la enumeración falla, permite probar una ruta conocida manualmente.
if (( ${#RESOURCE_TYPE[@]} == 0 )); then
    printf '\n'
    warn "No se ha encontrado ningún recurso mediante enumeración automática."
    printf 'Puedes probar manualmente un recurso que conozcas.\n'
    printf '  1) SMB/CIFS\n'
    printf '  2) NFS\n'
    printf '  3) Cancelar\n'

    while true; do
        read -r -p "Elige una opción [1-3]: " manual_protocol
        case "$manual_protocol" in
            1)
                read -r -p "Nombre del recurso SMB (ejemplo: fotos): " manual_share
                manual_share="${manual_share#//${NAS_IP}/}"
                manual_share="${manual_share#/}"
                [[ -n "$manual_share" ]] || { warn "El nombre no puede estar vacío."; continue; }
                printf '  - SMB %-35s ' "$manual_share"
                if test_smb_share "$manual_share"; then
                    printf '%b%s%b\n' "$C_GREEN" "$(access_description "$TEST_ACCESS")" "$C_RESET"
                    add_resource "SMB" "//$NAS_IP/$manual_share" "$TEST_ACCESS" "$manual_share"
                else
                    printf '%bsin acceso%b\n' "$C_RED" "$C_RESET"
                fi
                break
                ;;
            2)
                read -r -p "Ruta exportada NFS (ejemplo: /volumen/fotos): " manual_export
                [[ "$manual_export" == /* ]] || manual_export="/$manual_export"
                printf '  - NFS %-35s ' "$manual_export"
                if test_nfs_export "$manual_export"; then
                    printf '%b%s%b\n' "$C_GREEN" "$(access_description "$TEST_ACCESS")" "$C_RESET"
                    add_resource "NFS" "$NAS_IP:$manual_export" "$TEST_ACCESS" "$manual_export"
                else
                    printf '%bsin acceso%b\n' "$C_RED" "$C_RESET"
                fi
                break
                ;;
            3)
                break
                ;;
            *)
                warn "Elige 1, 2 o 3."
                ;;
        esac
    done
fi

# Ya no hace falta conservar la contraseña en una variable más tiempo.
unset NAS_PASSWORD

# ---------- Selección ----------
printf '\n'
if (( ${#RESOURCE_TYPE[@]} == 0 )); then
    error "No se ha encontrado ningún recurso accesible."

    if [[ -n "$SMB_RAW" ]]; then
        printf '\nÚltimo diagnóstico SMB:\n'
        short_error "$SMB_RAW"
    fi
    if [[ -n "$NFS_RAW" ]]; then
        printf '\nÚltimo diagnóstico NFS:\n'
        short_error "$NFS_RAW"
    fi

    cat <<'MSG'

Comprueba en el NAS:
  - Que SMB/Samba o NFS estén habilitados.
  - Que el usuario tenga permiso para enumerar y abrir los recursos SMB.
  - Que la IP de este Ubuntu esté autorizada en las exportaciones NFS.
  - Que el cortafuegos permita SMB (445/TCP) o NFS/RPC.
MSG
    exit 2
fi

printf '%bRecursos accesibles:%b\n' "$C_BOLD" "$C_RESET"
printf '  %-4s %-5s %-28s %s\n' "N.º" "Tipo" "Permisos" "Recurso"
printf '  %-4s %-5s %-28s %s\n' "----" "-----" "----------------------------" "-------"
for i in "${!RESOURCE_TYPE[@]}"; do
    access_text="$(access_description "${RESOURCE_ACCESS[$i]}")"
    printf '  %-4d %-5s %-28s %s\n' \
        "$((i + 1))" "${RESOURCE_TYPE[$i]}" "$access_text" "${RESOURCE_SOURCE[$i]}"
done

while true; do
    read -r -p "Elige el número del recurso: " selection
    if [[ "$selection" =~ ^[0-9]+$ ]] && \
       (( selection >= 1 && selection <= ${#RESOURCE_TYPE[@]} )); then
        break
    fi
    warn "Elige un número entre 1 y ${#RESOURCE_TYPE[@]}."
done

selected_index=$((selection - 1))
SELECTED_TYPE="${RESOURCE_TYPE[$selected_index]}"
SELECTED_SOURCE="${RESOURCE_SOURCE[$selected_index]}"
SELECTED_ACCESS="${RESOURCE_ACCESS[$selected_index]}"
SELECTED_LABEL="${RESOURCE_LABEL[$selected_index]}"
WRITE_CONFIRMED=0

case "$SELECTED_ACCESS" in
    RW)
        WRITE_CONFIRMED=1
        ;;
    RW_UNCONFIRMED)
        warn "El recurso pudo montarse en modo RW, pero no se pudo crear un archivo en su raíz."
        warn "Puede tener subdirectorios escribibles o permisos especiales en el directorio raíz."
        read -r -p "¿Montarlo en lectura/escritura de todos modos? [s/N]: " confirm_rw
        if [[ "$confirm_rw" =~ ^([sS]|[sS][iI])$ ]]; then
            SELECTED_ACCESS="RW"
        else
            SELECTED_ACCESS="RO"
        fi
        ;;
    RO)
        ;;
    *)
        die "Estado de acceso desconocido: $SELECTED_ACCESS"
        ;;
esac

# ---------- Ruta de montaje ----------
while true; do
    read -r -p "Ruta local donde se montará (ejemplo: /mnt/nas): " MOUNT_POINT
    [[ -n "$MOUNT_POINT" ]] || { warn "La ruta no puede estar vacía."; continue; }
    [[ "$MOUNT_POINT" == /* ]] || { warn "Debe ser una ruta absoluta que empiece por /."; continue; }

    MOUNT_POINT="$(realpath -m -- "$MOUNT_POINT")"
    [[ "$MOUNT_POINT" != "/" ]] || { warn "No se permite usar / como punto de montaje."; continue; }
    [[ ! -e "$MOUNT_POINT" || -d "$MOUNT_POINT" ]] || { warn "La ruta existe y no es un directorio."; continue; }
    break
done

if mountpoint -q -- "$MOUNT_POINT" 2>/dev/null; then
    die "$MOUNT_POINT ya es un punto de montaje activo."
fi

if [[ -d "$MOUNT_POINT" ]] && as_root find "$MOUNT_POINT" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null | grep -q .; then
    warn "El directorio no está vacío. Su contenido quedará oculto mientras el NAS esté montado."
    read -r -p "Escribe SI para continuar: " confirm_nonempty
    [[ "$confirm_nonempty" == "SI" ]] || die "Operación cancelada."
fi

if [[ ! -d "$MOUNT_POINT" ]]; then
    MOUNT_POINT_CREATED=1
fi
as_root install -d -m 0755 -o "$CALLING_UID" -g "$CALLING_GID" -- "$MOUNT_POINT"

# ---------- Preparación del montaje definitivo ----------
if [[ "$SELECTED_ACCESS" == "RW" ]]; then
    ACCESS_OPTION="rw"
else
    ACCESS_OPTION="ro"
fi

if [[ "$SELECTED_TYPE" == "SMB" ]]; then
    safe_name="$(sanitize_filename "${NAS_IP}_${SELECTED_LABEL}_${SMB_USERNAME}")"
    FINAL_CREDENTIALS="/etc/samba/credentials/nas_${safe_name}"

    # La prueba usa el archivo temporal. El archivo definitivo solo se instala
    # después de superar todas las pruebas y se restaura si algo falla.
    RUNTIME_OPTIONS="$ACCESS_OPTION,credentials=$SMB_MOUNT_CRED_TMP,uid=$CALLING_UID,gid=$CALLING_GID,iocharset=utf8,noperm,file_mode=0660,dir_mode=0770,nosuid,nodev"
    FSTAB_OPTIONS="$ACCESS_OPTION,credentials=$FINAL_CREDENTIALS,uid=$CALLING_UID,gid=$CALLING_GID,iocharset=utf8,noperm,file_mode=0660,dir_mode=0770,nosuid,nodev,_netdev,nofail,x-systemd.automount,x-systemd.mount-timeout=30s"
    FSTYPE="cifs"
else
    # Sin soft: para uso real se conserva el comportamiento seguro y normal de NFS (hard).
    RUNTIME_OPTIONS="$ACCESS_OPTION,nosuid,nodev"
    FSTAB_OPTIONS="$RUNTIME_OPTIONS,_netdev,nofail,x-systemd.automount,x-systemd.mount-timeout=30s"
    FSTYPE="nfs"
fi

# Comprueba que la ruta no esté ya declarada en fstab.
escaped_source="$(fstab_escape "$SELECTED_SOURCE")"
escaped_target="$(fstab_escape "$MOUNT_POINT")"

if fstab_has_target "$MOUNT_POINT"; then
    die "Ya existe una entrada en /etc/fstab para $MOUNT_POINT. No se ha modificado."
fi

# ---------- Prueba definitiva ----------
info "Realizando el montaje definitivo de prueba..."
if ! as_root timeout --signal=TERM --kill-after=5s 35s \
    mount -t "$FSTYPE" -o "$RUNTIME_OPTIONS" \
    "$SELECTED_SOURCE" "$MOUNT_POINT"; then
    safe_unmount "$MOUNT_POINT"
    die "El montaje definitivo ha fallado. No se modificará /etc/fstab."
fi
if ! mountpoint -q -- "$MOUNT_POINT"; then
    die "El comando mount terminó, pero $MOUNT_POINT no aparece montado."
fi

if ! as_caller timeout --signal=TERM --kill-after=2s 8s \
    ls -A -- "$MOUNT_POINT" >/dev/null 2>&1; then
    die "El recurso se montó, pero el usuario $CALLING_USER no puede leerlo."
fi

if [[ "$SELECTED_ACCESS" == "RW" ]]; then
    final_test_file="$MOUNT_POINT/.prueba_final_nas_${CALLING_UID}_$$_${RANDOM}"
    if as_caller timeout --signal=TERM --kill-after=2s 8s \
        touch -- "$final_test_file" >/dev/null 2>&1; then
        as_caller rm -f -- "$final_test_file" >/dev/null 2>&1 || \
            as_root rm -f -- "$final_test_file" >/dev/null 2>&1 || true
        WRITE_CONFIRMED=1
    elif (( WRITE_CONFIRMED )); then
        die "El recurso debía permitir escritura, pero la prueba definitiva ha fallado."
    else
        warn "El montaje RW funciona, pero sigue sin poder escribirse en la raíz del recurso."
        warn "Se mantendrá RW porque lo has confirmado expresamente."
    fi
fi
ok "Montaje probado correctamente."

# Instala las credenciales SMB de forma recuperable y atómica.
if [[ "$SELECTED_TYPE" == "SMB" ]]; then
    as_root install -d -m 0700 -o root -g root /etc/samba/credentials

    if as_root test -e "$FINAL_CREDENTIALS"; then
        FINAL_CREDENTIALS_EXISTED=1
        FINAL_CREDENTIALS_BACKUP="$WORK_DIR/credentials-backup"
        as_root cp -a -- "$FINAL_CREDENTIALS" "$FINAL_CREDENTIALS_BACKUP"
    fi

    CREDENTIALS_STAGE="/etc/samba/credentials/.${safe_name}.tmp.$$"
    as_root install -m 0600 -o root -g root \
        "$SMB_MOUNT_CRED_TMP" "$CREDENTIALS_STAGE"
    FINAL_CREDENTIALS_CHANGED=1
    as_root mv -f -- "$CREDENTIALS_STAGE" "$FINAL_CREDENTIALS"
    CREDENTIALS_STAGE=""
fi

# ---------- Validación y modificación de /etc/fstab ----------
FSTAB_LINE="$escaped_source $escaped_target $FSTYPE $FSTAB_OPTIONS 0 0"
FSTAB_CANDIDATE="$WORK_DIR/fstab-candidate"
{
    cat /etc/fstab
    printf '\n# NAS añadido por %s el %s para el usuario %s\n' \
        "$SCRIPT_NAME" "$(date '+%Y-%m-%d %H:%M:%S')" "$CALLING_USER"
    printf '%s\n' "$FSTAB_LINE"
} > "$FSTAB_CANDIDATE"

verify_output=""
if ! verify_output="$(findmnt --verify --tab-file "$FSTAB_CANDIDATE" 2>&1)"; then
    [[ -n "$verify_output" ]] && short_error "$verify_output"
    die "La validación de la nueva configuración de fstab ha fallado. No se ha modificado /etc/fstab."
fi

backup_timestamp="$(date '+%Y%m%d-%H%M%S')"
FSTAB_BACKUP="/etc/fstab.backup-nas-$backup_timestamp"
as_root cp -a -- /etc/fstab "$FSTAB_BACKUP"

# Sustitución atómica: nunca se deja /etc/fstab escrito a medias.
FSTAB_STAGE="/etc/.fstab.montar-nas.$$"
as_root install -m 0600 -o root -g root "$FSTAB_CANDIDATE" "$FSTAB_STAGE"
as_root chown --reference=/etc/fstab "$FSTAB_STAGE"
as_root chmod --reference=/etc/fstab "$FSTAB_STAGE"
FSTAB_MODIFIED=1
if ! as_root mv -f -- "$FSTAB_STAGE" /etc/fstab; then
    die "No se pudo sustituir /etc/fstab. Se restaurará la configuración anterior."
fi
FSTAB_STAGE=""

as_root systemctl daemon-reload >/dev/null 2>&1 || \
    warn "No se pudo ejecutar systemctl daemon-reload; la entrada será efectiva tras reiniciar."

SUCCESS=1

printf '\n'
ok "Configuración completada."
printf '  Protocolo:          %s\n' "$SELECTED_TYPE"
printf '  Recurso:            %s\n' "$SELECTED_SOURCE"
if [[ "$SELECTED_ACCESS" == "RW" && "$WRITE_CONFIRMED" -eq 0 ]]; then
    printf '  Permisos:           lectura/escritura (no confirmada en la raíz)\n'
else
    printf '  Permisos:           %s\n' "$([[ "$SELECTED_ACCESS" == "RW" ]] && printf 'lectura y escritura' || printf 'solo lectura')"
fi
printf '  Punto de montaje:   %s\n' "$MOUNT_POINT"
printf '  Copia de fstab:     %s\n' "$FSTAB_BACKUP"
if [[ -n "$FINAL_CREDENTIALS" ]]; then
    printf '  Credenciales:       %s (root:root, permisos 600)\n' "$FINAL_CREDENTIALS"
fi
printf '\nEl recurso queda montado ahora. En próximos arranques se activará bajo demanda\nmediante systemd y no bloqueará el inicio si el NAS está apagado.\n'
