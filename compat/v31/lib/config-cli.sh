#!/usr/bin/env bash

cmd_config(){
  local action=${1:-show} path=${2:-}
  case "$action" in
    show) jq . "$CONFIG_FILE" ;;
    export)
      [[ -n "$path" ]] || die 'Uso: homelab config export FICHERO'
      cp -a "$CONFIG_FILE" "$path"; chmod 600 "$path"; ok "Configuración exportada: $path"
      ;;
    import)
      [[ -n "$path" && -f "$path" ]] || die 'Uso: homelab config import FICHERO'
      validate_runtime_json "$path" "$HOMELAB_ROOT/schemas/config.schema.json"
      cp -a "$CONFIG_FILE" "$CONFIG_FILE.before-import-$(date +%Y%m%d-%H%M%S)"
      install -m 0600 "$path" "$CONFIG_FILE"
      migrate_config
      ok 'Configuración importada. Ejecuta homelab plan antes de aplicar.'
      ;;
    path) printf '%s\n' "$CONFIG_FILE" ;;
    *) die "Subcomando config desconocido: $action" ;;
  esac
}
