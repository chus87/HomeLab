#!/usr/bin/env bash

_nas_watch_impl(){
  local mount nas_root available=false previous checked now app timeout
  local -a affected=() running=() stopped=() remaining=()
  mount=$(config_get '.storage.nas_mount')
  nas_root=$(config_get '.storage.nas_root')
  [[ -n "$mount" && -n "$nas_root" ]] || return 0

  if active_network_mount "$mount" && timeout 20 stat "$nas_root/.homelab-nas" >/dev/null 2>&1; then
    available=true
  fi
  previous=$(state_get '.nas.available'); [[ "$previous" == true ]] || previous=false
  checked=$(date --iso-8601=seconds)
  mapfile -t affected < <(
    jq -r '.installed|to_entries[]|select(.value.uses_nas==true and .value.enabled==true)|.key' "$STATE_FILE" |
      sort_apps_topological
  )

  if [[ "$available" == false ]]; then
    for app in "${affected[@]}"; do
      project_running "$app" && running+=("$app")
    done
    if (( ${#running[@]} > 0 )); then
      logger -t homelab-nas-watch 'NAS no disponible; se detienen aplicaciones dependientes.'
      for ((i=${#running[@]}-1; i>=0; i--)); do
        app=${running[$i]}
        if compose "$app" stop >/dev/null 2>&1; then
          stopped+=("$app")
          journal nas-stop 'Aplicación detenida por pérdida del NAS' "$app"
        else
          warn "$app: no se pudo detener después de perder el NAS."
        fi
      done
    fi
    # Preserve applications already stopped by a previous run.
    while read -r app; do
      [[ -n "$app" ]] && stopped+=("$app")
    done < <(jq -r '.nas.stopped_apps[]?' "$STATE_FILE")
    if (( ${#stopped[@]} )); then
      mapfile -t stopped < <(printf '%s\n' "${stopped[@]}" | awk '!seen[$0]++' | sort_apps_topological)
    fi
    state_set '.nas.available=false | .nas.checked_at=$checked | .nas.last_change=(if $changed then $checked else .nas.last_change end) | .nas.stopped_apps=$apps' \
      --arg checked "$checked" --argjson changed "$([[ "$previous" == true ]] && echo true || echo false)" --argjson apps "$(printf '%s\n' "${stopped[@]}" | jq -Rsc 'split("\n")|map(select(length>0))')"
    return 0
  fi

  mapfile -t stopped < <(jq -r '.nas.stopped_apps[]?' "$STATE_FILE" | sort_apps_topological)
  if [[ "$previous" == false || ${#stopped[@]} -gt 0 ]]; then
    logger -t homelab-nas-watch 'NAS disponible; se recuperan aplicaciones dependientes.'
    for app in "${stopped[@]}"; do
      [[ "$(state_get ".installed[\"$app\"].enabled")" == true ]] || continue
      if compose "$app" up -d >/dev/null 2>&1; then
        timeout=$(app_value "$app" '.health.timeout')
        if wait_app_health "$app" "$timeout"; then
          journal nas-start 'Aplicación recuperada después de volver el NAS' "$app"
          continue
        fi
      fi
      warn "$app: no se recuperó correctamente al volver el NAS."
      remaining+=("$app")
    done
  fi
  now=$(date --iso-8601=seconds)
  state_set '.nas.available=true | .nas.checked_at=$checked | .nas.last_change=(if $changed then $now else .nas.last_change end) | .nas.stopped_apps=$apps' \
    --arg checked "$checked" --arg now "$now" --argjson changed "$([[ "$previous" == false ]] && echo true || echo false)" --argjson apps "$(printf '%s\n' "${remaining[@]}" | jq -Rsc 'split("\n")|map(select(length>0))')"
}

nas_watch_internal(){
  local rc
  set +e
  with_file_lock "$MAINTENANCE_LOCK" 0 _nas_watch_impl
  rc=$?
  set -e
  [[ "$rc" == 75 ]] && return 0
  return "$rc"
}

cmd_internal(){
  local action=${1:-}; shift || true
  case "$action" in
    nas-watch) nas_watch_internal ;;
    *) die 'Comando interno desconocido.' ;;
  esac
}
