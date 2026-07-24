#!/usr/bin/env bash

DOCTOR_ERRORS=0
DOCTOR_WARNINGS=0

doctor_error(){ error "$*"; DOCTOR_ERRORS=$((DOCTOR_ERRORS+1)); }
doctor_warning(){ warn "$*"; DOCTOR_WARNINGS=$((DOCTOR_WARNINGS+1)); }
doctor_check(){ local label=$1; shift; if "$@" >/dev/null 2>&1; then ok "$label"; return 0; else doctor_error "$label"; return 1; fi; }

doctor_app_status(){
  local app=$1 ids id status failed=0 expected actual
  ids=$(compose "$app" ps -q 2>/dev/null || true)
  [[ -n "$ids" ]] || { doctor_error "$app: sin contenedores"; return 1; }
  while read -r id; do
    [[ -n "$id" ]] || continue
    status=$(docker_root inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || echo unknown)
    case "$status" in healthy|running) :;; *) failed=1; doctor_error "$app: ${id:0:12} está $status";; esac
  done <<< "$ids"
  expected=$(state_get ".installed[\"$app\"].module_checksum"); actual=$(module_checksum "$app")
  [[ -z "$expected" || "$expected" == "$actual" ]] || doctor_warning "$app: el módulo del runtime difiere del instalado; ejecuta homelab plan."
  if (( failed == 0 )); then
    if [[ "$(app_value "$app" '.health.strategy')" == hook ]] && ! run_app_hook "$app" healthcheck >/dev/null 2>&1; then
      doctor_error "$app: el servicio no responde a su healthcheck de aplicación"
      return 1
    fi
    ok "$app en ejecución"
    return 0
  fi
  return 1
}

doctor_space(){
  local label=$1 path=$2 available percent value
  [[ -d "$path" ]] || { doctor_warning "$label: no existe ($path)"; return 2; }
  read -r available percent < <(df -Pk "$path" | awk 'NR==2{printf "%.1f %s",$4/1048576,$5}')
  printf '%s: %s GiB disponibles, uso %s (%s)\n' "$label" "$available" "$percent" "$path"
  value=${percent%%%}
  if (( value >= 95 )); then doctor_error "$label supera el 95 % de uso."; return 1
  elif (( value >= 90 )); then doctor_warning "$label supera el 90 % de uso."; return 2; fi
  return 0
}

doctor_backup_freshness(){
  local root app latest now age failures=0 snapshots time epoch backend
  backend=$(backup_backend); now=$(date +%s)
  if [[ "$backend" == restic ]]; then
    if ! restic_repository_accessible; then doctor_error 'No se puede abrir el repositorio Restic existente.'; return 1; fi
    while read -r app; do
      [[ "$(app_value "$app" '.backup.supported')" == true ]] || continue
      snapshots=$(restic_cmd snapshots --json --tag "app:$app" 2>/dev/null || echo '[]')
      time=$(jq -r 'sort_by(.time)|last|.time // empty' <<< "$snapshots")
      if [[ -z "$time" ]]; then doctor_warning "$app: sin snapshots Restic"; failures=$((failures+1)); continue; fi
      epoch=$(date -d "$time" +%s 2>/dev/null || echo 0); age=$(( (now-epoch)/86400 ))
      if (( age <= 5 )); then ok "$app: snapshot Restic de hace $age días"
      else doctor_warning "$app: último snapshot Restic de hace $age días"; failures=$((failures+1)); fi
    done < <(enabled_installed_apps)
    (( failures == 0 ))
    return
  fi

  root=$(config_get '.storage.backup_root'); [[ -d "$root" ]] || { doctor_warning 'Todavía no existe la carpeta de backups.'; return 2; }
  while read -r app; do
    [[ "$(app_value "$app" '.backup.supported')" == true ]] || continue
    latest=$(find "$root/$app" -mindepth 1 -maxdepth 1 -type d -name '20??-??-??_*' -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n1 || true)
    if [[ -z "$latest" ]]; then doctor_warning "$app: sin backups"; failures=$((failures+1)); continue; fi
    age=$(( (now-${latest%%.*}) / 86400 ))
    if (( age <= 5 )) && verify_backup_directory "${latest#* }"; then ok "$app: backup verificado de hace $age días"
    else doctor_warning "$app: backup antiguo o no verificable (${age} días)"; failures=$((failures+1)); fi
  done < <(enabled_installed_apps)
  (( failures == 0 ))
}

doctor_dns(){
  local server_ip app domain answer failures=0
  command -v dig >/dev/null 2>&1 || { doctor_warning 'dig no está instalado; no se comprueba DNS.'; return 2; }
  [[ -n "$(state_get '.installed["pihole"].version')" ]] || return 0
  server_ip=$(config_get '.network.server_ip'); [[ -n "$server_ip" ]] || return 0
  while read -r app; do
    domain=$(config_get ".apps[\"$app\"].domain")
    [[ -n "$domain" && "$(config_get ".apps[\"$app\"].access")" != none ]] || continue
    answer=$(dig +short +time=2 +tries=1 @"$server_ip" "$domain" A | tail -n1 || true)
    [[ "$answer" == "$server_ip" ]] && ok "DNS local: $domain" || { doctor_warning "DNS local: $domain devolvió ${answer:-sin respuesta}"; failures=$((failures+1)); }
  done < <(selected_apps)
  (( failures == 0 ))
}

doctor(){
  local mode=${1:-full} server_ip mount backup_root iface current_cidr runtime
  DOCTOR_ERRORS=0; DOCTOR_WARNINGS=0
  header 'DIAGNÓSTICO DEL HOMELAB'
  [[ -r /etc/os-release ]] && . /etc/os-release
  printf 'Sistema: %s\nInstalador: %s\n' "${PRETTY_NAME:-desconocido}" "$HOMELAB_VERSION"
  doctor_check 'Configuración JSON válida' validate_runtime_json "$CONFIG_FILE" "$HOMELAB_ROOT/schemas/config.schema.json" || true
  doctor_check 'Estado JSON válido' validate_runtime_json "$STATE_FILE" "$HOMELAB_ROOT/schemas/state.schema.json" || true
  doctor_check 'Lock de versiones válido' validate_runtime_json "$LOCK_FILE" "$HOMELAB_ROOT/schemas/lock.schema.json" || true
  doctor_check 'Catálogo modular válido' python3 "$HOMELAB_ROOT/tools/validate.py" || true
  doctor_check 'Conectividad IPv4 y ruta predeterminada' ip -4 route get 1.1.1.1 || true
  server_ip=$(detect_server_ip || true); printf 'IP principal: %s\n' "${server_ip:-no detectada}"
  iface=$(ip -4 route show default | awk 'NR==1{for(i=1;i<=NF;i++)if($i=="dev"){print $(i+1);exit}}')
  current_cidr=$(ip -o -4 addr show dev "$iface" scope global 2>/dev/null | awk 'NR==1{print $4}')
  if ip -o -4 addr show dev "$iface" scope global 2>/dev/null | grep -qw dynamic; then doctor_warning "La interfaz $iface parece usar DHCP ($current_cidr)."; else ok "IP no marcada como dinámica ($current_cidr)."; fi
  mount=$(config_get '.storage.nas_mount')
  if [[ -n "$mount" ]]; then
    doctor_check "NAS montado en $mount" active_network_mount "$mount" || true
    active_network_mount "$mount" && { nas_available_now && ok 'Sentinela NAS accesible' || doctor_error 'Sentinela NAS no accesible'; }
  else info 'Sin NAS configurado: almacenamiento local.'; fi
  backup_root=$(config_get '.storage.backup_root'); doctor_space 'Espacio local' "$(config_get '.local_root')" || true; [[ -n "$backup_root" ]] && doctor_space 'Espacio para backups' "$backup_root" || true
  if command -v docker >/dev/null 2>&1; then
    doctor_check 'Docker Engine disponible' docker_root info || true
    if docker_root info >/dev/null 2>&1; then while read -r app; do doctor_app_status "$app" || true; done < <(enabled_installed_apps); fi
  else doctor_warning 'Docker aún no está instalado.'; fi
  if [[ "$mode" != preflight ]]; then
    doctor_dns || true; doctor_backup_freshness || true
    systemctl is-enabled homelab-backup.timer >/dev/null 2>&1 && ok 'Backups automáticos habilitados' || doctor_warning 'Temporizador de backups no instalado'
    systemctl is-enabled homelab-system-update.timer >/dev/null 2>&1 && ok 'Actualización semanal habilitada' || doctor_warning 'Actualización semanal no instalada'
    runtime=$(readlink -f "$(runtime_current)" 2>/dev/null || true)
    [[ -x "$runtime/homelab.sh" ]] && ok "Runtime instalado en $runtime" || doctor_warning 'Runtime permanente no instalado todavía'
    [[ -L "$(runtime_bin)" ]] && ok 'Comando global homelab disponible' || doctor_warning "No existe $(runtime_bin)"
    [[ -f "$CREDENTIALS_FILE" ]] && ok "Credenciales en $CREDENTIALS_FILE" || doctor_warning 'Todavía no existe el fichero de credenciales'
    [[ "$(backup_backend)" == restic ]] || doctor_warning 'El backend filesystem no cifra ni deduplica los backups; Restic es más seguro.'
  fi
  printf '\nResumen: %d errores, %d avisos.\n' "$DOCTOR_ERRORS" "$DOCTOR_WARNINGS"
  (( DOCTOR_ERRORS > 0 )) && return 1
  (( DOCTOR_WARNINGS > 0 )) && return 2
  return 0
}
