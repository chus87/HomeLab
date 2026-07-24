#!/usr/bin/env bash

normalize_version_tag(){
  local app=$1 tag=$2 strip suffix
  strip=$(version_value "$app" '.normalization.strip_prefix')
  suffix=$(version_value "$app" '.normalization.append_suffix')
  [[ -n "$strip" && "$tag" == "$strip"* ]] && tag=${tag#"$strip"}
  printf '%s%s' "$tag" "$suffix"
}

latest_version(){
  local app=$1 force=${2:-false} cache meta now expires provider repo tag
  cache="$CACHE_DIR/version-$app.json"
  meta="$CACHE_DIR/version-$app.meta.json"
  now=$(date +%s)
  expires=$(jq -r '.expires_at // 0' "$meta" 2>/dev/null || echo 0)
  provider=$(version_value "$app" '.provider.type')
  repo=$(version_value "$app" '.provider.repository')

  if [[ "$provider" == static ]]; then
    version_value "$app" '.recommended'
    return 0
  fi

  if [[ "$force" == true || ! -s "$cache" || "$now" -ge "$expires" ]]; then
    local header_file=''
    local -a headers=(-H 'Accept: application/vnd.github+json' -H 'X-GitHub-Api-Version: 2022-11-28')
    if [[ -n "${GITHUB_TOKEN:-}" ]]; then
      header_file=$(mktemp -p "$STATE_DIR" .github-header.XXXXXX)
      chmod 600 "$header_file"
      printf 'Authorization: Bearer %s\n' "$GITHUB_TOKEN" > "$header_file"
      headers+=(-H "@$header_file")
    fi
    case "$provider" in
      github_release)
        if curl -fsS --retry 2 --connect-timeout 5 --max-time 20 "${headers[@]}" \
          "https://api.github.com/repos/$repo/releases/latest" > "$cache.tmp" 2>/dev/null; then
          mv "$cache.tmp" "$cache"
        else rm -f "$cache.tmp"; fi
        ;;
      github_tag)
        if curl -fsS --retry 2 --connect-timeout 5 --max-time 20 "${headers[@]}" \
          "https://api.github.com/repos/$repo/tags?per_page=1" > "$cache.tmp" 2>/dev/null; then
          mv "$cache.tmp" "$cache"
        else rm -f "$cache.tmp"; fi
        ;;
      *) rm -f "$header_file"; return 1 ;;
    esac
    rm -f "$header_file"
    jq -n --argjson expires "$((now+21600))" --arg fetched "$(date --iso-8601=seconds)" \
      '{expires_at:$expires,fetched_at:$fetched}' > "$meta"
  fi

  case "$provider" in
    github_release) tag=$(jq -r '.tag_name // empty' "$cache" 2>/dev/null || true) ;;
    github_tag) tag=$(jq -r '.[0].name // empty' "$cache" 2>/dev/null || true) ;;
  esac
  [[ -n "$tag" ]] || return 1
  normalize_version_tag "$app" "$tag"
}

recommended_version(){ version_value "$1" '.recommended'; }

selected_version(){
  local app=$1 value
  value=$(config_get ".apps[\"$app\"].version")
  case "$value" in
    ''|recommended) recommended_version "$app" ;;
    installed)
      value=$(state_get ".installed[\"$app\"].version")
      [[ -n "$value" ]] && printf '%s' "$value" || recommended_version "$app"
      ;;
    *) printf '%s' "$value" ;;
  esac
}

valid_image_tag(){ [[ "$1" =~ ^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,127}$ ]]; }

version_status_json(){
  local app=$1 installed recommended latest selected
  installed=$(state_get ".installed[\"$app\"].version")
  recommended=$(recommended_version "$app")
  latest=$(latest_version "$app" || true)
  selected=$(selected_version "$app")
  jq -n --arg app "$app" --arg name "$(app_value "$app" '.name')" \
    --arg installed "$installed" --arg recommended "$recommended" --arg latest "$latest" --arg selected "$selected" \
    '{id:$app,name:$name,installed:($installed|select(length>0)),recommended:$recommended,latest:($latest|select(length>0)),selected:$selected}'
}

versions_list(){
  local app installed recommended latest selected
  printf '%-24s %-18s %-18s %-18s %s\n' APLICACIÓN INSTALADA RECOMENDADA ÚLTIMA SELECCIONADA
  while read -r app; do
    installed=$(state_get ".installed[\"$app\"].version")
    recommended=$(recommended_version "$app")
    latest=$(latest_version "$app" || true)
    selected=$(selected_version "$app")
    printf '%-24s %-18s %-18s %-18s %s\n' "$app" "${installed:--}" "$recommended" "${latest:--}" "$selected"
  done < <(app_ids)
}

set_version_choice(){
  local app=$1 choice=$2 latest installed
  [[ -f "$(versions_manifest "$app")" ]] || die "Aplicación desconocida: $app"
  case "$choice" in
    recommended) choice=$(recommended_version "$app") ;;
    latest)
      latest=$(latest_version "$app" true || true)
      [[ -n "$latest" ]] || die "No se pudo consultar la última versión de $app"
      if [[ "$latest" != "$(recommended_version "$app")" && "$(version_value "$app" '.latest_requires_confirmation')" == true && "${HOMELAB_ASSUME_YES:-0}" != 1 ]]; then
        confirm "$app: $latest no está validada por el catálogo. ¿Seleccionarla?" N || return 1
      fi
      choice=$latest
      ;;
    installed)
      installed=$(state_get ".installed[\"$app\"].version")
      [[ -n "$installed" ]] || die "$app no está instalada."
      choice=$installed
      ;;
  esac
  valid_image_tag "$choice" || die "Etiqueta de versión no válida: $choice"
  if command -v docker >/dev/null 2>&1 && ! verify_images_available "$app" "$choice"; then
    confirm "$app: alguna imagen no pudo verificarse para $choice. ¿Guardar la versión de todos modos?" N || return 1
  fi
  config_set ".apps[\"$app\"].version=\$v" --arg v "$choice"
  ok "$app: versión seleccionada $choice"
}

select_versions_interactive(){
  header 'VERSIONES DE APLICACIONES'
  resolve_dependencies
  local app installed recommended latest current choice custom
  while read -r app; do
    installed=$(state_get ".installed[\"$app\"].version")
    recommended=$(recommended_version "$app")
    latest=$(latest_version "$app" || true)
    current=$(selected_version "$app")
    printf '\n%b%s%b\n' "$C_BOLD" "$(app_value "$app" '.name')" "$C_RESET"
    printf '  Instalada:    %s\n  Recomendada:  %s\n  Última:       %s\n  Seleccionada: %s\n' \
      "${installed:-no instalada}" "$recommended" "${latest:-no disponible}" "$current"
    printf '  R=recomendada, U=última, M=instalada, C=otra, Enter=mantener\n'
    read -r -p '  Elección: ' choice
    case "${choice^^}" in
      '') : ;;
      R) set_version_choice "$app" recommended ;;
      U) set_version_choice "$app" latest ;;
      M) set_version_choice "$app" installed ;;
      C)
        read -r -p '  Versión exacta: ' custom
        confirm 'Una versión personalizada puede necesitar cambios de módulo. ¿Continuar?' N || continue
        set_version_choice "$app" "$custom"
        ;;
      *) warn 'Elección ignorada.' ;;
    esac
  done < <(selected_apps)
}

cmd_versions(){
  local action=${1:-interactive}; shift || true
  case "$action" in
    interactive|select) select_versions_interactive ;;
    list) versions_list ;;
    check)
      if (( $# )); then version_status_json "$1" | jq .
      else while read -r app; do version_status_json "$app"; done < <(app_ids) | jq -s .; fi
      ;;
    set)
      (( $# == 2 )) || die 'Uso: homelab versions set APP recommended|latest|installed|VERSIÓN'
      set_version_choice "$1" "$2"
      ;;
    refresh)
      if (( $# )); then latest_version "$1" true
      else while read -r app; do printf '%s %s\n' "$app" "$(latest_version "$app" true || echo no-disponible)"; done < <(app_ids); fi
      ;;
    check-images)
      (( $# >= 1 )) || die 'Uso: homelab versions check-images APP [VERSIÓN]'
      verify_images_available "$1" "${2:-$(selected_version "$1")}" 
      ;;
    *) die "Subcomando versions desconocido: $action" ;;
  esac
}
