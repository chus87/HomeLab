#!/usr/bin/env bash

module_dir(){ printf '%s/apps/%s' "$HOMELAB_ROOT" "$1"; }
manifest(){ printf '%s/app.json' "$(module_dir "$1")"; }
versions_manifest(){ printf '%s/versions.json' "$(module_dir "$1")"; }

all_app_ids(){
  python3 - "$HOMELAB_ROOT/apps" <<'PY'
from pathlib import Path
import json,sys
rows=[]
for p in Path(sys.argv[1]).glob('*/app.json'):
    try: d=json.loads(p.read_text(encoding='utf-8'))
    except Exception: continue
    rows.append((d.get('order',9999),d.get('name',''),d.get('id',p.parent.name)))
for _,_,app_id in sorted(rows): print(app_id)
PY
}

app_ids(){
  while read -r app; do
    [[ "$(app_value "$app" '.status')" == active ]] && printf '%s\n' "$app"
  done < <(all_app_ids)
}

app_value(){ jq -r "$2 // empty" "$(manifest "$1")"; }
version_value(){ jq -r "$2 // empty" "$(versions_manifest "$1")"; }

module_checksum(){
  python3 "$HOMELAB_ROOT/tools/runtime.py" module-checksum "$(module_dir "$1")"
}

images_for_version_json(){
  local app=$1 version=$2
  jq -c --arg version "$version" '[.images[].reference | gsub("\\{version\\}";$version)]' "$(versions_manifest "$app")"
}

sort_apps_topological(){
  python3 "$HOMELAB_ROOT/tools/runtime.py" toposort "$HOMELAB_ROOT/apps"
}

sort_by_order(){
  # Compatibilidad interna: el nuevo orden siempre respeta dependencias.
  sort_apps_topological
}

selected_apps(){
  jq -r '.apps|to_entries[]?|select(.value.selected==true)|.key' "$CONFIG_FILE" |
    while read -r app; do
      [[ -f "$(manifest "$app")" && "$(app_value "$app" '.status')" == active ]] && echo "$app"
    done | sort_by_order
}

installed_apps(){ jq -r '.installed|keys[]?' "$STATE_FILE" 2>/dev/null | sort_by_order; }

enabled_installed_apps(){
  while read -r app; do
    [[ -n "$(state_get ".installed[\"$app\"].version")" && "$(state_get ".installed[\"$app\"].enabled")" == true ]] && echo "$app"
  done < <(installed_apps)
}

disabled_installed_apps(){
  while read -r app; do
    [[ "$(config_get ".apps[\"$app\"].selected")" == true ]] || echo "$app"
  done < <(installed_apps)
}

resolve_dependencies(){
  local changed=1 app dep
  while (( changed )); do
    changed=0
    while read -r app; do
      while read -r dep; do
        [[ -n "$dep" ]] || continue
        [[ "$(app_value "$dep" '.status')" == active ]] || die "$app depende de un módulo no activo: $dep"
        if [[ "$(config_get ".apps[\"$dep\"].selected")" != true ]]; then
          config_set ".apps[\"$dep\"].selected=true"
          info "Dependencia añadida: $dep (requerida por $app)"
          changed=1
        fi
      done < <(jq -r '.dependencies.required[]?' "$(manifest "$app")")
    done < <(selected_apps)
  done
}

parse_selection(){
  local input=$1 max=$2 token start end i
  declare -gA CHOSEN=()
  declare -g KEEP_CURRENT_SELECTION=0
  input=${input// /}
  [[ -z "$input" ]] && { KEEP_CURRENT_SELECTION=1; return; }
  [[ "${input^^}" == A ]] && { for ((i=1;i<=max;i++)); do CHOSEN[$i]=1; done; return; }
  [[ "${input^^}" == N ]] && return
  IFS=',' read -ra parts <<< "$input"
  for token in "${parts[@]}"; do
    if [[ "$token" =~ ^([0-9]+)-([0-9]+)$ ]]; then
      start=$((10#${BASH_REMATCH[1]})); end=$((10#${BASH_REMATCH[2]}))
      (( start <= end )) || { warn "Rango ignorado: $token"; continue; }
      for ((i=start;i<=end;i++)); do ((i>=1 && i<=max)) && CHOSEN[$i]=1; done
    elif [[ "$token" =~ ^[0-9]+$ ]] && ((10#$token>=1 && 10#$token<=max)); then
      CHOSEN[$((10#$token))]=1
    else
      warn "Selección ignorada: $token"
    fi
  done
}

select_apps_interactive(){
  header 'SELECCIÓN DE APLICACIONES'
  mapfile -t ids < <(app_ids)
  local i app mark name desc installed
  for i in "${!ids[@]}"; do
    app=${ids[$i]}; name=$(app_value "$app" '.name'); desc=$(app_value "$app" '.description')
    [[ "$(config_get ".apps[\"$app\"].selected")" == true ]] && mark='X' || mark=' '
    installed=$(state_get ".installed[\"$app\"].version")
    printf '%2d) [%s] %-24s %-12s %s\n' "$((i+1))" "$mark" "$name" "${installed:+instalada}" "$desc"
  done
  printf '\nNúmeros/rangos (1,3-5), A=todas, N=ninguna, Enter=mantener.\n'
  read -r -p 'Selección: ' choice
  parse_selection "$choice" "${#ids[@]}"
  if (( KEEP_CURRENT_SELECTION == 1 )); then info 'Se conserva la selección actual.'; return 0; fi
  for i in "${!ids[@]}"; do
    app=${ids[$i]}
    if [[ -n "${CHOSEN[$((i+1))]:-}" ]]; then
      config_set ".apps[\"$app\"].selected=true"
      [[ -n "$(state_get ".installed[\"$app\"].version")" ]] && state_set ".installed[\"$app\"].enabled=true"
    else
      config_set ".apps[\"$app\"].selected=false"
      [[ -n "$(state_get ".installed[\"$app\"].version")" ]] && state_set ".installed[\"$app\"].enabled=false"
    fi
  done
  resolve_dependencies
  ok 'Selección guardada.'
}

catalog_list(){
  printf '%-24s %-16s %-12s %-14s %s\n' APLICACIÓN CATEGORÍA ESTADO RECOMENDADA DESCRIPCIÓN
  while read -r app; do
    printf '%-24s %-16s %-12s %-14s %s\n' \
      "$app" "$(app_value "$app" '.category')" "$(app_value "$app" '.status')" \
      "$(version_value "$app" '.recommended')" "$(app_value "$app" '.description')"
  done < <(all_app_ids)
}

set_app_selected(){
  local selected=$1; shift
  local app
  for app in "$@"; do
    [[ -f "$(manifest "$app")" ]] || die "No existe el módulo: $app"
    [[ "$(app_value "$app" '.status')" == active ]] || die "$app no está activo en el catálogo."
    config_set ".apps[\"$app\"].selected=$selected"
    [[ -n "$(state_get ".installed[\"$app\"].version")" ]] && state_set ".installed[\"$app\"].enabled=$selected"
  done
  [[ "$selected" == true ]] && resolve_dependencies
}

cmd_apps(){
  local action=${1:-select}; shift || true
  case "$action" in
    select) select_apps_interactive ;;
    list) catalog_list ;;
    enabled) selected_apps ;;
    enable) (( $# )) || die 'Uso: homelab apps enable APP...'; set_app_selected true "$@" ;;
    disable) (( $# )) || die 'Uso: homelab apps disable APP...'; set_app_selected false "$@" ;;
    *) die "Subcomando apps desconocido: $action" ;;
  esac
}

scaffold_app(){
  local id=${1:-} template=web-simple target
  [[ -n "$id" ]] || die 'Uso: homelab scaffold ID [PLANTILLA] [OPCIONES]'
  shift || true
  if (( $# )) && [[ "$1" != --* ]]; then template=$1; shift; fi
  [[ "$id" =~ ^[a-z0-9]+([a-z0-9-]*[a-z0-9])?$ ]] || die 'ID no válido.'
  [[ -d "$HOMELAB_ROOT/templates/apps/$template" ]] || die "Plantilla desconocida: $template"
  target="$HOMELAB_ROOT/apps/$id"
  [[ ! -e "$target" ]] || die "Ya existe: $target"
  cp -a "$HOMELAB_ROOT/templates/apps/$template" "$target"
  if ! python3 "$HOMELAB_ROOT/tools/scaffold.py" "$target" "$id" "$@"; then
    rm -rf "$target"
    die 'No se pudo generar el módulo.'
  fi
  find "$target/hooks" -type f -name '*.sh' -exec chmod 0755 {} +
  ok "Módulo borrador creado en $target"
  info "Completa el módulo, cambia status a active y ejecuta: ./homelab.sh validate-app $id"
}

cmd_validate_app(){
  local app=${1:-}
  [[ -n "$app" ]] || die 'Uso: homelab validate-app APP'
  python3 "$HOMELAB_ROOT/tools/validate.py" --app "$app"
}

cmd_test_app(){
  local app=${1:-} mode=${2:-local}
  [[ -n "$app" ]] || die 'Uso: homelab test-app APP [local|hybrid]'
  "$HOMELAB_ROOT/tests/test-app.sh" "$app" "$mode"
}
