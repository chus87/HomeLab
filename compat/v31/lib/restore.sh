#!/usr/bin/env bash

declare -a HOMELAB_RESTORE_TEMP_ROOTS=()

materialize_backup_source(){
  local app=$1 reference=$2 output_var=$3 path snapshot tmp found
  if [[ -d "$reference" ]]; then
    unset RESTORE_SNAPSHOT_ROOT || true
    printf -v "$output_var" '%s' "$(realpath "$reference")"
    return 0
  fi
  snapshot=${reference#restic:}
  if [[ "$reference" == restic:* || "$(backup_backend)" == restic ]]; then
    ensure_restic_ready existing
    tmp=$(mktemp -d -p "$STATE_DIR" '.restore-restic.XXXXXX')
    HOMELAB_RESTORE_TEMP_ROOTS+=("$tmp")
    restic_cmd restore "$snapshot" --target "$tmp" >/dev/null
    found=$(find "$tmp" -type f -name manifest.json -print -quit)
    [[ -n "$found" ]] || die 'El snapshot Restic no contiene manifest.json.'
    path=$(dirname "$found")
    printf -v "$output_var" '%s' "$path"
    export RESTORE_SNAPSHOT_ROOT="$tmp"
    return 0
  fi
  die "No existe el backup: $reference"
}

cleanup_restore_temps(){
  local path
  for path in "${HOMELAB_RESTORE_TEMP_ROOTS[@]}"; do
    [[ -n "$path" && "$path" == "$STATE_DIR"/.restore-restic.* ]] && rm -rf "$path"
  done
  HOMELAB_RESTORE_TEMP_ROOTS=()
  unset RESTORE_SNAPSHOT_ROOT || true
}

snapshot_current_project(){
  local app_dir=$1 rollback_dir=$2 file
  mkdir -p "$rollback_dir"
  for file in compose.yaml compose.lock.yaml .env nginx-advanced.conf module.json versions.json; do
    [[ -f "$app_dir/$file" ]] && cp -a "$app_dir/$file" "$rollback_dir/$file"
  done
  return 0
}

restore_project_rollback(){
  local app_dir=$1 rollback_dir=$2 file
  for file in compose.yaml compose.lock.yaml .env nginx-advanced.conf module.json versions.json; do
    if [[ -f "$rollback_dir/$file" ]]; then cp -a "$rollback_dir/$file" "$app_dir/$file"
    else rm -f "$app_dir/$file"; fi
  done
  return 0
}

_run_restore_hook(){
  local app=$1 source=$2 hook
  hook=$(hook_file "$app" restore)
  [[ -x "$hook" ]] || die 'Falta el hook restore declarado.'
  export APP_ID="$app" APP_DIR="$(config_get '.local_root')/$app" RESTORE_SOURCE="$source"
  export HOMELAB_CONFIG_FILE="$CONFIG_FILE" HOMELAB_STATE_FILE="$STATE_FILE" HOMELAB_ROOT HOMELAB_LIB_DIR
  "$hook"
}

recover_safety_backup(){
  local app=$1 safety_backup=$2 safety_source
  [[ -n "$safety_backup" ]] || return 1
  materialize_backup_source "$app" "$safety_backup" safety_source
  _run_restore_hook "$app" "$safety_source"
}

_restore_impl(){
  local app=$1 reference=$2 verify_only=$3 source app_dir rollback_dir safety_backup backup_version current_version timeout
  materialize_backup_source "$app" "$reference" source
  verify_backup_directory "$source" || die 'El backup no supera las sumas SHA-256 o carece de manifest.'
  [[ "$(jq -r '.application' "$source/manifest.json")" == "$app" ]] || die 'El backup pertenece a otra aplicación.'
  ok 'Backup íntegro.'
  [[ "$verify_only" == true ]] && return 0
  [[ "$(app_value "$app" '.restore.supported')" == true ]] || {
    warn "$app no declara restauración automática. Consulta: $(app_value "$app" '.restore.documentation')"
    return 2
  }

  backup_version=$(jq -r '.application_version' "$source/manifest.json")
  current_version=$(state_get ".installed[\"$app\"].version")
  if [[ -n "$current_version" && "$backup_version" != "$current_version" ]]; then
    warn "El backup fue creado con $backup_version y actualmente se ejecuta $current_version."
    warn 'Se restaurarán los datos sobre la versión actual; Compose, imágenes y .env no se sustituirán.'
    confirm '¿Continuar con esta restauración entre versiones?' N || return 0
  fi
  confirm "La restauración detendrá $app y reemplazará sus datos. ¿Continuar?" N || return 0

  # Copia de seguridad consistente antes de cualquier operación destructiva.
  backup_single_app "$app" "$(date '+%Y-%m-%d_%H-%M-%S')" pre-restore
  safety_backup="$LAST_BACKUP_PATH"
  app_dir="$(config_get '.local_root')/$app"
  rollback_dir="$STATE_DIR/rollback-restore/$app"
  rm -rf "$rollback_dir"; mkdir -p "$rollback_dir"
  snapshot_current_project "$app_dir" "$rollback_dir"

  if ! _run_restore_hook "$app" "$source"; then
    error "$app: el hook de restauración ha fallado. Se intenta recuperar el estado anterior."
    restore_project_rollback "$app_dir" "$rollback_dir"
    recover_safety_backup "$app" "$safety_backup" || warn "$app: la recuperación automática también ha fallado."
    return 1
  fi

  timeout=$(app_value "$app" '.health.timeout')
  if ! wait_app_health "$app" "$timeout"; then
    error "$app no está saludable después de restaurar. Se intenta recuperar el estado anterior."
    restore_project_rollback "$app_dir" "$rollback_dir"
    recover_safety_backup "$app" "$safety_backup" || warn "$app: la recuperación automática también ha fallado."
    return 1
  fi

  state_set ".installed[\"$app\"].last_restore=\$time | .installed[\"$app\"].last_restore_source=\$source | .installed[\"$app\"].last_restore_version=\$version | .installed[\"$app\"].updated_at=\$time" \
    --arg time "$(date --iso-8601=seconds)" --arg source "$reference" --arg version "$backup_version"
  validate_runtime_state
  rm -rf "$rollback_dir"
  ok "$app restaurada y saludable. Backup de seguridad previo: $safety_backup"
}

cmd_restore(){
  local app=${1:-} backup=${2:-} option=${3:-} verify_only=false rc=0
  [[ -n "$app" && -n "$backup" ]] || die 'Uso: homelab restore APP RUTA_O_SNAPSHOT [--verify-only]'
  [[ -f "$(manifest "$app")" ]] || die "Módulo desconocido: $app"
  [[ "$option" == --verify-only ]] && verify_only=true
  rm -rf "$STATE_DIR"/.restore-restic.* 2>/dev/null || true
  HOMELAB_RESTORE_TEMP_ROOTS=()
  if with_maintenance_lock 7200 _restore_impl "$app" "$backup" "$verify_only"; then rc=0; else rc=$?; fi
  cleanup_restore_temps
  return "$rc"
}
