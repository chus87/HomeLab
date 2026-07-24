#!/usr/bin/env bash

hook_file(){
  local app=$1 hook=$2 relative
  relative=$(app_value "$app" ".hooks.$hook")
  [[ -n "$relative" ]] && printf '%s/%s' "$(module_dir "$app")" "$relative"
}

export_hook_context(){
  local app=$1 app_dir version domain access
  app_dir="$(config_get '.local_root')/$app"; version=$(selected_version "$app")
  domain=$(config_get ".apps[\"$app\"].domain"); access=$(config_get ".apps[\"$app\"].access")
  export APP_ID="$app" APP_DIR="$app_dir" APP_VERSION="$version" APP_DOMAIN="$domain" APP_ACCESS="$access"
  export HOMELAB_APP_ID="$app" HOMELAB_APP_DIR="$app_dir" HOMELAB_APP_VERSION="$version"
  export HOMELAB_APP_DOMAIN="$domain" HOMELAB_APP_ACCESS="$access"
  export HOMELAB_CONFIG_FILE="$CONFIG_FILE" HOMELAB_STATE_FILE="$STATE_FILE" HOMELAB_LOCK_FILE="$LOCK_FILE"
  export HOMELAB_SECRETS_DIR="$SECRETS_DIR" HOMELAB_ADMIN_USER="$(config_get '.admin.user')"
  export HOMELAB_ADMIN_EMAIL="$(config_get '.admin.email')" HOMELAB_TIMEZONE="$(config_get '.timezone')"
  export HOMELAB_SERVER_IP="$(config_get '.network.server_ip')" HOMELAB_PROXY_NETWORK="$(config_get '.network.proxy_name')"
  export HOMELAB_BACKUP_ROOT="$(config_get '.storage.backup_root')" HOMELAB_STORAGE_MODE="$(config_get '.storage.mode')"
  export HOMELAB_STORAGE_BACKEND="$(config_get '.storage.active_backend')" HOMELAB_DRY_RUN
}

run_app_hook(){
  local app=$1 hook=$2 file attempt=1 rc=0
  file=$(hook_file "$app" "$hook")
  [[ -n "$file" && -x "$file" ]] || return 0
  export_hook_context "$app"

  while (( attempt <= 3 )); do
    set +e
    "$file"
    rc=$?
    set -e
    case "$rc" in
      0) return 0 ;;
      10)
        info "$app/$hook: hook omitido por el módulo."
        return 0
        ;;
      20)
        if (( attempt < 3 )); then
          warn "$app/$hook: fallo temporal; reintento $attempt de 2."
          sleep $((attempt * 5))
          attempt=$((attempt + 1))
          continue
        fi
        error "$app/$hook: agotados los reintentos."
        return 20
        ;;
      *)
        error "$app/$hook terminó con código $rc."
        return "$rc"
        ;;
    esac
  done
}

app_action(){
  local app=$1 installed desired old_checksum current_checksum
  installed=$(state_get ".installed[\"$app\"].version"); desired=$(selected_version "$app")
  old_checksum=$(state_get ".installed[\"$app\"].module_checksum"); current_checksum=$(module_checksum "$app")
  if [[ -z "$installed" ]]; then echo instalar
  elif [[ "$installed" != "$desired" ]]; then echo actualizar
  elif [[ -z "$old_checksum" || "$old_checksum" != "$current_checksum" ]]; then echo reconfigurar
  else echo mantener; fi
}

configure_app(){
  local app=$1 app_dir version domain access
  app_dir="$(config_get '.local_root')/$app"; version=$(selected_version "$app")
  domain=$(config_get ".apps[\"$app\"].domain"); access=$(config_get ".apps[\"$app\"].access")
  mkdir -p "$app_dir"
  install -m 0644 "$(module_dir "$app")/compose.yaml" "$app_dir/compose.yaml"
  [[ -f "$(module_dir "$app")/nginx-advanced.conf" ]] && install -m 0644 "$(module_dir "$app")/nginx-advanced.conf" "$app_dir/nginx-advanced.conf"
  install -m 0644 "$(manifest "$app")" "$app_dir/module.json"
  install -m 0644 "$(versions_manifest "$app")" "$app_dir/versions.json"
  prepare_app_storage "$app"
  export_hook_context "$app"
  run_app_hook "$app" configure
  chmod 600 "$app_dir/.env" 2>/dev/null || true
  compose "$app" config >/dev/null
}

wait_app_health(){
  local app=$1 timeout=${2:-600} start now ids status pending
  start=$(date +%s)
  if [[ "$(app_value "$app" '.health.strategy')" == hook ]]; then
    while true; do
      if run_app_hook "$app" healthcheck; then return 0; fi
      now=$(date +%s); (( now-start > timeout )) && return 1
      sleep 5
    done
  fi
  while true; do
    ids=$(compose "$app" ps -q 2>/dev/null || true)
    if [[ -z "$ids" ]]; then
      (( $(date +%s)-start > timeout )) && return 1
      sleep 3; continue
    fi
    pending=0
    while read -r id; do
      [[ -n "$id" ]] || continue
      status=$(docker_root inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || echo unknown)
      case "$status" in
        healthy|running) : ;;
        unhealthy|exited|dead|removing) return 1 ;;
        *) pending=1 ;;
      esac
    done <<< "$ids"
    (( pending == 0 )) && return 0
    now=$(date +%s); (( now-start > timeout )) && return 1
    sleep 5
  done
}

check_declared_ports(){
  local app=$1 protocol port output
  project_running "$app" && return 0
  while IFS=$'\t' read -r protocol port; do
    [[ -n "$protocol" && -n "$port" ]] || continue
    case "$protocol" in
      tcp) output=$(ss -H -ltn "sport = :$port" 2>/dev/null || true) ;;
      udp) output=$(ss -H -lun "sport = :$port" 2>/dev/null || true) ;;
      *) die "$app declara un protocolo no válido: $protocol" ;;
    esac
    [[ -z "$output" ]] || die "$app necesita $protocol/$port, pero el puerto está ocupado."
  done < <(jq -r '.host_ports[]?|[.protocol,(.port|tostring)]|@tsv' "$(manifest "$app")")
}

rollback_app(){
  local app=$1 rollback_dir=$2 app_dir file
  app_dir="$(config_get '.local_root')/$app"
  for file in .env compose.yaml module.json versions.json nginx-advanced.conf; do
    if [[ -f "$rollback_dir/$file" ]]; then cp -a "$rollback_dir/$file" "$app_dir/$file"
    else rm -f "$app_dir/$file"; fi
  done
  if [[ -f "$rollback_dir/compose.lock.yaml" ]]; then cp -a "$rollback_dir/compose.lock.yaml" "$app_dir/compose.lock.yaml"
  else rm -f "$app_dir/compose.lock.yaml"; fi
  compose "$app" up -d --remove-orphans || true
  wait_app_health "$app" 300 || warn "$app: rollback no recuperó el servicio; usa el backup pre-update."
}

cleanup_failed_install(){
  local app=$1
  compose "$app" down --remove-orphans >/dev/null 2>&1 || true
  warn "$app: se han retirado los contenedores fallidos; los datos y secretos se conservan para reanudar."
}

apply_one_app(){
  local app=$1 action version app_dir rollback_dir timeout module_hash images_json paths_json uses_nas
  action=$(app_action "$app"); version=$(selected_version "$app")
  app_dir="$(config_get '.local_root')/$app"; rollback_dir="$STATE_DIR/rollback/$app"
  timeout=$(app_value "$app" '.health.timeout')
  state_record_step "$app" begin running "$action $version"

  if [[ "$action" == mantener ]]; then
    state_record_step "$app" finish ok 'sin cambios'
    ok "$app: sin cambios."
    return 0
  fi

  rm -rf "$rollback_dir"; mkdir -p "$rollback_dir"
  for file in .env compose.yaml compose.lock.yaml module.json versions.json; do [[ -f "$app_dir/$file" ]] && cp -a "$app_dir/$file" "$rollback_dir/$file"; done

  if [[ "$action" == actualizar || "$action" == reconfigurar ]]; then
    phase "Backup previo a $action de $(app_value "$app" '.name')"
    project_running "$app" && wait_app_health "$app" "$timeout" || die "$app no está saludable antes de $action."
    backup_single_app "$app" "$(date '+%Y-%m-%d_%H-%M-%S')" "pre-$action"
    [[ "$action" == actualizar ]] && run_app_hook "$app" pre_upgrade
  elif [[ "$action" == instalar ]]; then run_app_hook "$app" pre_install
  fi

  phase "$action: $(app_value "$app" '.name') $version"
  if ! (
    trap - ERR
    configure_app "$app" || exit $?
    run_app_hook "$app" pre_apply || exit $?
    check_declared_ports "$app" || exit $?
  ); then
    if [[ "$action" == instalar ]]; then cleanup_failed_install "$app"; else rollback_app "$app" "$rollback_dir"; fi
    die "$app: falló la preparación del despliegue."
  fi
  state_record_step "$app" pull running
  rm -f "$app_dir/compose.lock.yaml"
  verify_images_available "$app" "$version" || warn "$app: la disponibilidad previa no pudo confirmarse; Docker hará la comprobación definitiva."
  if ! compose_unlocked "$app" pull; then
    if [[ "$action" == instalar ]]; then cleanup_failed_install "$app"; else rollback_app "$app" "$rollback_dir"; fi
    die "No se descargaron las imágenes de $app."
  fi
  if ! images_json=$(write_compose_image_lock "$app"); then
    if [[ "$action" == instalar ]]; then cleanup_failed_install "$app"; else rollback_app "$app" "$rollback_dir"; fi
    die "No se pudo fijar por digest las imágenes de $app."
  fi
  state_record_step "$app" pull ok

  state_record_step "$app" deploy running
  if ! compose "$app" up -d --remove-orphans; then
    if [[ "$action" == instalar ]]; then cleanup_failed_install "$app"; else rollback_app "$app" "$rollback_dir"; fi
    die "No se pudo desplegar $app."
  fi
  if ! wait_app_health "$app" "$timeout"; then
    compose "$app" ps || true; compose "$app" logs --tail 150 || true
    if [[ "$action" == instalar ]]; then cleanup_failed_install "$app"; else rollback_app "$app" "$rollback_dir"; fi
    die "$app no superó el healthcheck."
  fi
  state_record_step "$app" deploy ok

  if ! run_app_hook "$app" post_apply; then
    if [[ "$action" == instalar ]]; then cleanup_failed_install "$app"; else rollback_app "$app" "$rollback_dir"; fi
    die "$app: falló el hook post_apply."
  fi
  case "$action" in
    instalar)
      if ! run_app_hook "$app" post_install; then cleanup_failed_install "$app"; die "$app: falló post_install."; fi
      ;;
    actualizar)
      if ! run_app_hook "$app" post_upgrade; then rollback_app "$app" "$rollback_dir"; die "$app: falló post_upgrade."; fi
      ;;
  esac

  module_hash=$(module_checksum "$app")
  paths_json=$(storage_paths_json "$app")
  uses_nas=$(config_get ".apps[\"$app\"].uses_nas"); [[ "$uses_nas" == true ]] || uses_nas=false
  state_set '.installed[$app]=((.installed[$app] // {}) + {version:$version,installed_at:(.installed[$app].installed_at // $time),updated_at:$time,enabled:true,uses_nas:$uses,module_schema:2,module_checksum:$checksum,storage_paths:$paths,image_lock:{images:$images}})' \
    --arg app "$app" --arg version "$version" --arg time "$(date --iso-8601=seconds)" --arg checksum "$module_hash" \
    --argjson uses "$uses_nas" --argjson paths "$paths_json" --argjson images "$images_json"
  lock_set '.schema_version=3 | .installer_version=$installer | .generated_at=$time | .apps[$app]={version:$version,module_checksum:$checksum,images:$images}' \
    --arg installer "$HOMELAB_VERSION" --arg time "$(date --iso-8601=seconds)" --arg app "$app" --arg version "$version" \
    --arg checksum "$module_hash" --argjson images "$images_json"
  rm -rf "$rollback_dir"
  state_record_step "$app" finish ok "$version"
  ok "$app está operativo."
}

proxy_required(){ local app; while read -r app; do [[ "$(app_value "$app" '.proxy.enabled')" == true ]] && return 0; done < <(selected_apps); return 1; }

stop_disabled_apps(){
  local app
  while read -r app; do
    if [[ -f "$(config_get '.local_root')/$app/compose.yaml" ]]; then info "Desactivando $app; se conservan sus datos."; compose "$app" stop || true; fi
    state_set ".installed[\"$app\"].enabled=false"
  done < <(disabled_installed_apps)
}

generate_plan_json(){
  resolve_dependencies; resolve_active_storage
  local apps='[]' disabled='[]' app action version recommended paths domain access
  while read -r app; do
    action=$(app_action "$app"); version=$(selected_version "$app"); recommended=$(recommended_version "$app")
    paths=$(storage_paths_json "$app"); domain=$(config_get ".apps[\"$app\"].domain"); access=$(config_get ".apps[\"$app\"].access")
    apps=$(jq -c --arg id "$app" --arg name "$(app_value "$app" '.name')" --arg action "$action" --arg version "$version" \
      --arg recommended "$recommended" --arg domain "$domain" --arg access "$access" --arg checksum "$(module_checksum "$app")" --argjson paths "$paths" \
      '. + [{id:$id,name:$name,action:$action,version:$version,recommended:$recommended,validated:($version==$recommended),domain:($domain|if length>0 then . else null end),access:($access|if length>0 then . else null end),module_checksum:$checksum,storage:$paths}]' <<< "$apps")
  done < <(selected_apps)
  while read -r app; do disabled=$(jq -c --arg app "$app" '.+[$app]' <<< "$disabled"); done < <(disabled_installed_apps)
  jq -n --arg installer "$HOMELAB_VERSION" --arg backend "$(config_get '.storage.active_backend')" \
    --arg backup "$(config_get '.storage.backup_root')" --arg ip "$(config_get '.network.server_ip')" \
    --argjson apps "$apps" --argjson disabled "$disabled" \
    '{schema_version:1,installer_version:$installer,storage_backend:$backend,backup_root:$backup,server_ip:$ip,applications:$apps,disabled_installed:$disabled}'
}

cmd_plan(){
  local plan
  plan=$(generate_plan_json)
  if [[ "$HOMELAB_JSON" == 1 || "${1:-}" == --json ]]; then jq . <<< "$plan"; return; fi
  header 'PLAN DE EJECUCIÓN'
  printf 'Almacenamiento: %s\nBackups: %s\nIP: %s\n\n' "$(jq -r .storage_backend <<< "$plan")" "$(jq -r .backup_root <<< "$plan")" "$(jq -r .server_ip <<< "$plan")"
  jq -r '.applications[] | "\(.name)\n  Acción: \(.action)\n  Versión: \(.version)" + (if .validated then "" else "\n  Aviso: versión no validada" end) + "\n  Datos:" + (.storage|to_entries|map("\n    \(.key): \(.value)")|join("")) + (if .domain then "\n  Dominio: https://\(.domain) (\(.access))" else "" end) + "\n"' <<< "$plan"
  if jq -e '.disabled_installed|length>0' <<< "$plan" >/dev/null; then printf 'Se detendrán conservando datos:\n'; jq -r '.disabled_installed[]|"  - "+.' <<< "$plan"; fi
}

_apply_impl(){
  state_set '.run.in_progress=true | .run.started_at=$time | .run.last_error=null | .run.current_app=null' --arg time "$(date --iso-8601=seconds)"
  resolve_dependencies; [[ -n "$(selected_apps)" ]] || die 'No hay aplicaciones seleccionadas.'
  [[ "$(config_get '.apps["nginx-proxy-manager"].selected')" == true ]] && ensure_admin_identity
  install_docker; resolve_active_storage
  mkdir -p "$(config_get '.local_root')" "$(config_get '.storage.backup_root')"; chmod 750 "$(config_get '.local_root')"
  proxy_required && ensure_proxy_network
  stop_disabled_apps
  local app
  while read -r app; do apply_one_app "$app"; done < <(selected_apps)
  phase 'Dominios, DNS y certificados'; apply_domains || warn 'Dominios incompletos; las aplicaciones permanecen instaladas.'
  phase 'Runtime y tareas programadas'; install_all_timers; credential_write
  state_set '.run.in_progress=false | .run.current_app=null | .run.last_success=$time | .run.last_error=null' --arg time "$(date --iso-8601=seconds)"
  validate_runtime_state
  rm -f "$PHASE_FILE"; ok 'Plan aplicado completamente.'
}

cmd_apply(){
  [[ "$HOMELAB_DRY_RUN" == 1 ]] && { cmd_plan; info 'Modo dry-run: no se realizaron cambios.'; return; }
  with_maintenance_lock 1800 _apply_impl
}

_pull_impl(){ install_docker; resolve_active_storage; local app app_dir images; while read -r app; do configure_app "$app"; app_dir="$(config_get ".local_root")/$app"; rm -f "$app_dir/compose.lock.yaml"; info "Descargando $app"; compose_unlocked "$app" pull; images=$(write_compose_image_lock "$app"); lock_set ".schema_version=3 | .apps[\"$app\"].images=\$images" --argjson images "$images"; done < <(selected_apps); }
pull_selected_apps(){ with_maintenance_lock 1800 _pull_impl; }

_start_impl(){
  install_docker; local app uses_nas
  while read -r app; do
    [[ -f "$(config_get '.local_root')/$app/compose.yaml" ]] || continue
    uses_nas=$(state_get ".installed[\"$app\"].uses_nas")
    if [[ "$uses_nas" == true ]] && ! nas_available_now; then warn "$app no se inicia: NAS no disponible."; continue; fi
    compose "$app" up -d
  done < <(selected_apps)
}
start_selected_apps(){ with_maintenance_lock 300 _start_impl; }

_stop_impl(){ local app; while read -r app; do [[ -f "$(config_get '.local_root')/$app/compose.yaml" ]] && compose "$app" stop || true; done < <(selected_apps | tac); }
stop_selected_apps(){ with_maintenance_lock 300 _stop_impl; }
