#!/usr/bin/env bash

RESTIC_PASSWORD_FILE_DEFAULT="$SECRETS_DIR/restic-password"
LAST_BACKUP_PATH=''

verify_backup_checksums(){
  local dir=$1
  [[ -d "$dir" && -f "$dir/manifest.json" && -f "$dir/SHA256SUMS" ]] || return 1
  (cd "$dir" && sha256sum -c SHA256SUMS >/dev/null)
  jq -e '.application and .created_at and .schema_version' "$dir/manifest.json" >/dev/null
}

verify_backup_directory(){
  local dir=$1
  verify_backup_checksums "$dir" || return 1
  jq -e '.verified==true' "$dir/manifest.json" >/dev/null
}

backup_backend(){ config_get '.backup.backend'; }

restic_password_file(){
  local configured
  configured=$(config_get '.backup.restic_password_file')
  printf '%s' "${configured:-$RESTIC_PASSWORD_FILE_DEFAULT}"
}

restic_repository(){
  local configured root
  configured=$(config_get '.backup.restic_repository')
  if [[ -n "$configured" ]]; then printf '%s' "$configured"; return; fi
  root=$(config_get '.storage.backup_root')
  printf '%s/restic-repository' "$root"
}

restic_cmd(){
  local repo password
  repo=$(restic_repository); password=$(restic_password_file)
  RESTIC_REPOSITORY="$repo" RESTIC_PASSWORD_FILE="$password" restic "$@"
}

assert_restic_repository_location(){
  local repo mount nas_root
  repo=$(restic_repository)
  [[ "$repo" == /* ]] || return 0
  mount=$(config_get '.storage.nas_mount')
  nas_root=$(config_get '.storage.nas_root')
  if [[ -n "$mount" && ( "$repo" == "$mount" || "$repo" == "$mount"/* ) ]]; then
    active_network_mount "$mount" || die "El repositorio Restic apunta al NAS, pero el montaje no está activo: $mount"
    [[ -z "$nas_root" ]] || nas_available_now || die 'El NAS está montado, pero su sentinela no está disponible.'
  fi
}

ensure_restic_binary(){
  command -v restic >/dev/null 2>&1 && return 0
  sudo -v
  as_root apt-get update
  as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y restic
}

restic_repository_accessible(){
  local password
  command -v restic >/dev/null 2>&1 || return 1
  password=$(restic_password_file)
  [[ -s "$password" && ! -L "$password" ]] || return 1
  restic_cmd cat config >/dev/null 2>&1
}

ensure_restic_ready(){
  local mode=${1:-init} repo password parent
  ensure_restic_binary
  assert_restic_repository_location
  repo=$(restic_repository); password=$(restic_password_file)
  safe_runtime_file "$password"
  if [[ "$mode" == existing ]]; then
    [[ -s "$password" ]] || die "Falta la clave Restic: $password"
    restic_cmd cat config >/dev/null 2>&1 || die "No se puede abrir el repositorio Restic: $repo"
    return 0
  fi
  if [[ ! -s "$password" ]]; then
    mkdir -p "$(dirname "$password")"
    random_secret 64 > "$password"
    chmod 600 "$password"
  fi
  if [[ "$repo" == /* ]]; then
    parent=$(dirname "$repo"); mkdir -p "$parent"
  fi
  if ! restic_cmd cat config >/dev/null 2>&1; then
    info "Inicializando repositorio Restic: $repo"
    restic_cmd init >/dev/null
  fi
  config_set '.backup.restic_repository=$repo | .backup.restic_password_file=$password' --arg repo "$repo" --arg password "$password"
}

configure_backup_backend(){
  local choice=${1:-} backend repo answer
  if [[ -z "$choice" ]]; then
    printf 'Backends disponibles:\n  1) filesystem: carpetas normales, sin cifrado ni deduplicación\n  2) restic: cifrado, deduplicación y snapshots\n'
    read -r -p "Elección [$(backup_backend)]: " answer
    case "${answer:-$(backup_backend)}" in 1|filesystem) choice=filesystem;; 2|restic) choice=restic;; *) die 'Backend no válido.';; esac
  fi
  case "$choice" in
    filesystem)
      config_set '.backup.backend="filesystem"'
      warn 'Los backups filesystem pueden contener .env con credenciales. Protege el NAS y sus permisos.'
      ;;
    restic)
      repo=$(restic_repository)
      if [[ "$HOMELAB_NON_INTERACTIVE" != 1 && -t 0 ]]; then
        read -r -p "Repositorio Restic [$repo]: " answer; repo=${answer:-$repo}
      fi
      config_set '.backup.backend="restic" | .backup.restic_repository=$repo' --arg repo "$repo"
      ensure_restic_ready
      ok 'Backend Restic preparado.'
      ;;
    *) die 'Usa filesystem o restic.';;
  esac
}

create_backup_payload(){
  local app=$1 tmp=$2 reason=$3 hook module_hash
  mkdir -p "$tmp/project"
  info "Preparando backup de $app"
  for file in compose.yaml compose.lock.yaml .env nginx-advanced.conf module.json versions.json; do
    [[ -e "$(config_get '.local_root')/$app/$file" ]] && cp -a "$(config_get '.local_root')/$app/$file" "$tmp/project/"
  done
  cp "$(manifest "$app")" "$tmp/project/app.json"
  cp "$(versions_manifest "$app")" "$tmp/project/versions.catalog.json"
  chmod -R go-rwx "$tmp/project" 2>/dev/null || true
  export APP_ID="$app" APP_DIR="$(config_get '.local_root')/$app" BACKUP_TMP="$tmp" BACKUP_ROOT="$(config_get '.storage.backup_root')"
  export HOMELAB_BACKUP_BACKEND="$(backup_backend)" BACKUP_EXTERNAL_FILE="$tmp/.external-paths.tsv"
  : > "$BACKUP_EXTERNAL_FILE"
  export HOMELAB_CONFIG_FILE="$CONFIG_FILE" HOMELAB_STATE_FILE="$STATE_FILE" HOMELAB_ROOT HOMELAB_LIB_DIR
  hook=$(hook_file "$app" backup)
  [[ -x "$hook" ]] && "$hook"
  module_hash=$(module_checksum "$app")
  jq -n --arg app "$app" --arg version "$(state_get ".installed[\"$app\"].version")" \
    --arg installer "$HOMELAB_VERSION" --arg module_hash "$module_hash" --arg created "$(date --iso-8601=seconds)" \
    --arg server "$(hostname -s)" --arg reason "$reason" --arg consistency "$(app_value "$app" '.backup.consistency')" \
    '{schema_version:3,application:$app,application_version:$version,installer_version:$installer,module_checksum:$module_hash,created_at:$created,server:$server,reason:$reason,consistency:$consistency,verified:false,external_paths:{}}' > "$tmp/manifest.json"
  if [[ -s "$BACKUP_EXTERNAL_FILE" ]]; then
    local external_json='{}' label source
    while IFS=$'\t' read -r label source; do
      external_json=$(jq -c --arg label "$label" --arg source "$source" '.[$label]=$source' <<< "$external_json")
    done < "$BACKUP_EXTERNAL_FILE"
    jq --argjson external "$external_json" '.external_paths=$external' "$tmp/manifest.json" > "$tmp/manifest.json.new"
    mv "$tmp/manifest.json.new" "$tmp/manifest.json"
  fi
  rm -f "$BACKUP_EXTERNAL_FILE"
  (cd "$tmp" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
  verify_backup_checksums "$tmp" || die "La verificación inicial del backup de $app ha fallado."
  jq '.verified=true' "$tmp/manifest.json" > "$tmp/manifest.json.new" && mv "$tmp/manifest.json.new" "$tmp/manifest.json"
  (cd "$tmp" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
  verify_backup_directory "$tmp" || die "La verificación final del backup de $app ha fallado."
}

store_filesystem_backup(){
  local app=$1 stamp=$2 tmp=$3 retention final entry
  retention=$(config_get '.schedules.retention')
  final="$(config_get '.storage.backup_root')/$app/$stamp"
  [[ ! -e "$final" ]] || final="${final}-$$"
  mkdir -p "$(dirname "$final")"
  mv "$tmp" "$final"
  mapfile -t old < <(find "$(dirname "$final")" -mindepth 1 -maxdepth 1 -type d -name '20??-??-??_*' -printf '%f\n' | sort -r | tail -n +$((retention+1)))
  for entry in "${old[@]}"; do rm -rf "$(dirname "$final")/$entry"; done
  LAST_BACKUP_PATH="$final"
}

store_restic_backup(){
  local app=$1 tmp=$2 reason=$3 retention output snapshot
  ensure_restic_ready
  retention=$(config_get '.schedules.retention')
  local -a sources=("$tmp")
  while read -r source; do [[ -n "$source" ]] && sources+=("$source"); done < <(jq -r '.external_paths[]?' "$tmp/manifest.json")
  output=$(restic_cmd backup "${sources[@]}" --tag homelab --tag "app:$app" --tag "reason:$reason" --host "$(hostname -s)" --json)
  snapshot=$(jq -r 'select(.message_type=="summary")|.snapshot_id // empty' <<< "$output" | tail -n1)
  [[ -n "$snapshot" ]] || die "Restic no devolvió el ID del snapshot de $app."
  restic_cmd forget --tag "app:$app" --keep-last "$retention" --prune >/dev/null
  if [[ "$(config_get '.backup.verify_after_backup')" == true ]]; then restic_cmd check >/dev/null; fi
  rm -rf "$tmp"
  LAST_BACKUP_PATH="restic:$snapshot"
}

backup_single_app(){
  local app=$1 stamp=${2:-$(date '+%Y-%m-%d_%H-%M-%S')} reason=${3:-scheduled}
  local staging backend
  [[ "$(app_value "$app" '.backup.supported')" == true ]] || return 0
  [[ -n "$(state_get ".installed[\"$app\"].version")" ]] || return 0
  staging="$STATE_DIR/backup-staging/$app/.${stamp}.$$"
  rm -rf "$staging"; mkdir -p "$staging"
  if ! create_backup_payload "$app" "$staging" "$reason"; then rm -rf "$staging"; return 1; fi
  backend=$(backup_backend)
  case "$backend" in
    filesystem) store_filesystem_backup "$app" "$stamp" "$staging" ;;
    restic) store_restic_backup "$app" "$staging" "$reason" ;;
    *) rm -rf "$staging"; die "Backend de backup desconocido: $backend" ;;
  esac
  state_set ".installed[\"$app\"].last_backup=\$time | .installed[\"$app\"].last_backup_path=\$path | .installed[\"$app\"].last_backup_id=\$path" \
    --arg time "$(date --iso-8601=seconds)" --arg path "$LAST_BACKUP_PATH"
  ok "Backup terminado: $LAST_BACKUP_PATH"
}

_backup_impl(){
  umask 077; install_docker; resolve_active_storage
  local backup_root app stamp requested=${1:-}
  backup_root=$(config_get '.storage.backup_root'); mkdir -p "$backup_root" "$STATE_DIR/backup-staging"
  [[ "$(backup_backend)" == filesystem && "$(config_get '.storage.active_backend')" == local ]] && warn 'Los backups están en el mismo disco que los datos originales.'
  stamp=$(date '+%Y-%m-%d_%H-%M-%S')
  if [[ -n "$requested" ]]; then
    [[ -n "$(state_get ".installed[\"$requested\"].version")" ]] || die "$requested no está instalada."
    backup_single_app "$requested" "$stamp" manual
  else
    while read -r app; do backup_single_app "$app" "$stamp" scheduled; done < <(enabled_installed_apps)
  fi
  validate_runtime_state
}

run_backup_now(){ with_maintenance_lock 7200 _backup_impl "${1:-}"; }

restic_snapshots(){
  local app=${1:-}
  ensure_restic_ready existing
  if [[ -n "$app" ]]; then restic_cmd snapshots --tag "app:$app"
  else restic_cmd snapshots --tag homelab; fi
}

backup_key(){
  local action=${1:-show} destination password
  [[ "$(backup_backend)" == restic ]] || die 'La clave de recuperación solo existe con el backend Restic.'
  ensure_restic_ready existing
  password=$(restic_password_file)
  case "$action" in
    show)
      confirm 'La clave permite descifrar todos los backups. ¿Mostrarla en pantalla?' N || return 0
      cat "$password"
      ;;
    export)
      destination=${2:-}
      [[ -n "$destination" ]] || die 'Uso: homelab backup key export FICHERO'
      [[ ! -L "$destination" ]] || die 'Se rechaza un destino simbólico.'
      install -m 0600 "$password" "$destination"
      ok "Clave de recuperación exportada en $destination. Guárdala fuera del servidor."
      ;;
    *) die 'Uso: homelab backup key show|export FICHERO' ;;
  esac
}

cmd_backup(){
  local action=${1:-run}; shift || true
  case "$action" in
    run) run_backup_now "${1:-}" ;;
    backend) configure_backup_backend "${1:-}" ;;
    init-restic) configure_backup_backend restic ;;
    snapshots) restic_snapshots "${1:-}" ;;
    check) HOMELAB_EXPECTED_EXIT=1; export HOMELAB_EXPECTED_EXIT; [[ "$(backup_backend)" == restic ]] && { ensure_restic_ready existing; restic_cmd check; } || doctor_backup_freshness ;;
    key) backup_key "${1:-show}" "${2:-}" ;;
    *)
      if [[ -f "$(manifest "$action")" ]]; then run_backup_now "$action"
      else die 'Uso: homelab backup [APP] | backend [filesystem|restic] | snapshots [APP] | check | key show|export'; fi
      ;;
  esac
}
