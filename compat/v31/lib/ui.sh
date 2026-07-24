#!/usr/bin/env bash

header(){ printf '\n%b%s%b\n%s\n' "$C_BOLD" "$1" "$C_RESET" "$(printf '=%.0s' $(seq 1 ${#1}))"; }
pause(){ [[ "$HOMELAB_NON_INTERACTIVE" == 1 ]] || read -r -p 'Pulsa Enter para continuar...' _; }

main_menu(){
  while true; do
    clear 2>/dev/null || true
    printf '%bHOMELAB INSTALLER %s%b\n' "$C_BOLD" "$HOMELAB_VERSION" "$C_RESET"
    cat <<'EOF'

INSTALACIÓN
  1) Diagnóstico previo
  2) Configurar IP fija
  3) Configurar o revisar almacenamiento/NAS
  4) Seleccionar aplicaciones
  5) Consultar y seleccionar versiones
  6) Configurar dominios, Pi-hole, DuckDNS y certificados
  7) Mostrar plan de ejecución
  8) Aplicar o reanudar el plan

MANTENIMIENTO
  9) Arrancar aplicaciones
 10) Detener aplicaciones
 11) Descargar imágenes
 12) Ejecutar backup ahora
 13) Instalar/reparar tareas programadas
 14) Diagnóstico completo
 15) Ver catálogo y estado de módulos
 16) Configurar backend de backups
 17) Restaurar una aplicación
 18) Estado/rollback del runtime

DESARROLLO
 19) Validar el repositorio
 20) Regenerar documentación del catálogo
 21) Crear un módulo nuevo

 A) Instalación guiada completa
 Q) Salir
EOF
    read -r -p 'Opción: ' option
    case "${option^^}" in
      1) doctor preflight || true; pause;;
      2) run_external_script "$HOMELAB_ROOT/scripts/configurar_ip_fija.sh"; pause;;
      3) configure_storage; pause;;
      4) select_apps_interactive; pause;;
      5) select_versions_interactive; pause;;
      6) cmd_domains; pause;;
      7) cmd_plan; pause;;
      8) cmd_apply; pause;;
      9) start_selected_apps; pause;;
      10) stop_selected_apps; pause;;
      11) pull_selected_apps; pause;;
      12) run_backup_now; pause;;
      13) install_all_timers; pause;;
      14) doctor || true; pause;;
      15) catalog_list; pause;;
      16) configure_backup_backend; pause;;
      17)
        read -r -p 'Aplicación: ' restore_app
        read -r -p 'Ruta o snapshot del backup: ' restore_source
        cmd_restore "$restore_app" "$restore_source"; pause;;
      18) cmd_self status; confirm '¿Volver a la versión anterior del runtime?' N && cmd_self rollback; pause;;
      19) "$HOMELAB_ROOT/tests/validate.sh"; pause;;
      20) cmd_docs; pause;;
      21)
        read -r -p 'ID de la aplicación: ' app_id
        read -r -p 'Plantilla [web-simple]: ' template
        scaffold_app "$app_id" "${template:-web-simple}"; pause;;
      A) guided_install; pause;;
      Q) return;;
      *) warn 'Opción no válida.'; sleep 1;;
    esac
  done
}

guided_install(){
  header 'INSTALACIÓN GUIADA'
  doctor preflight || true
  if confirm '¿Quieres revisar o configurar la IP fija?' S; then run_external_script "$HOMELAB_ROOT/scripts/configurar_ip_fija.sh"; fi
  configure_storage
  if confirm '¿Quieres configurar ahora el sistema de backups? Restic es la opción recomendada.' S; then
    configure_backup_backend
  fi
  select_apps_interactive
  select_versions_interactive
  configure_domains_interactive
  cmd_plan
  confirm '¿Aplicar el plan mostrado?' N || { info 'Plan no aplicado.'; return 0; }
  cmd_apply
}
