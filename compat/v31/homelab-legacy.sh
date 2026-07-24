#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
export HOMELAB_ROOT="$ROOT_DIR" HOMELAB_LIB_DIR="$ROOT_DIR/compat/v31/lib"

# Global options are parsed before loading core.sh because --config changes paths.
declare -a HOMELAB_ARGS=()
while (( $# )); do
  case "$1" in
    --config) (( $# >= 2 )) || { echo 'Falta el fichero tras --config' >&2; exit 2; }; export HOMELAB_CONFIG_OVERRIDE="$2"; shift 2 ;;
    --non-interactive) export HOMELAB_NON_INTERACTIVE=1; shift ;;
    --yes|-y) export HOMELAB_ASSUME_YES=1; shift ;;
    --json) export HOMELAB_JSON=1; shift ;;
    --dry-run) export HOMELAB_DRY_RUN=1; shift ;;
    --allow-insecure-permissions) export HOMELAB_ALLOW_INSECURE_PERMISSIONS=1; shift ;;
    --) shift; HOMELAB_ARGS+=("$@"); break ;;
    *) HOMELAB_ARGS+=("$1"); shift ;;
  esac
done
set -- "${HOMELAB_ARGS[@]}"

for library in core ui state catalog storage versions docker backup apps domains restore self systemd doctor config-cli docs internal; do
  # shellcheck source=/dev/null
  source "$HOMELAB_LIB_DIR/$library.sh"
done

main(){
  local command="${1:-menu}"; shift || true
  case "$command" in
    help|-h|--help) show_help; return 0 ;;
    validate) "$ROOT_DIR/tests/validate.sh"; return ;;
    validate-app) cmd_validate_app "$@"; return ;;
    test-app) cmd_test_app "$@"; return ;;
    scaffold) scaffold_app "$@"; return ;;
    docs) cmd_docs; return ;;
    catalog) catalog_list; return ;;
  esac
  init_runtime
  case "$command" in
    menu) main_menu ;;
    guided|install) guided_install ;;
    plan) cmd_plan "$@" ;;
    apply) cmd_apply "$@" ;;
    apps) cmd_apps "$@" ;;
    versions) cmd_versions "$@" ;;
    storage) configure_storage ;;
    domains) cmd_domains ;;
    pull) pull_selected_apps ;;
    start) start_selected_apps ;;
    stop) stop_selected_apps ;;
    backup) cmd_backup "$@" ;;
    restore) cmd_restore "$@" ;;
    doctor|status) HOMELAB_EXPECTED_EXIT=1; export HOMELAB_EXPECTED_EXIT; doctor "${1:-}" ;;
    timers) install_all_timers ;;
    config) cmd_config "$@" ;;
    self) cmd_self "$@" ;;
    install-self) cmd_self install ;;
    ip) run_external_script "$ROOT_DIR/scripts/configurar_ip_fija.sh" ;;
    nas) run_external_script "$ROOT_DIR/scripts/montar_nas_corregido.sh" ;;
    internal) cmd_internal "$@" ;;
    *) die "Comando desconocido: $command. Usa: homelab help" ;;
  esac
}
main "$@"
