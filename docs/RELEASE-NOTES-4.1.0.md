# Homelab Installer 4.1.0

Versión de endurecimiento y mantenimiento sobre el núcleo Python 4.0.

## Seguridad y fiabilidad

- Protección contra NAS desmontado en backups y restauraciones.
- Inicialización explícita e identidad persistente de Restic.
- Entorno mínimo para hooks.
- Cancelación de grupos completos de procesos.
- Restauración segura frente a traversal, enlaces y archivos especiales.
- Credenciales declarativas por módulo.
- Rotación de logs con permisos 0600.

## Estado y código

- Migraciones SQLite incrementales.
- Lease de operaciones con PID, boot ID y heartbeat.
- Consultas agrupadas y transacciones.
- Recarga coherente de configuración.
- Parser CLI separado.
- Código muerto eliminado.
- Corregida la validación desde HOME limpio.

## Compatibilidad

No cambia el contrato `app.json` schema 2 ni `versions.json` schema 1. Los ocho módulos de 4.0 continúan siendo compatibles.

## Pruebas

- 26 pruebas Python.
- 8 módulos validados.
- 16 simulaciones: local e híbrida para cada módulo.
- Verificación desde ZIP y TAR.GZ limpios antes de publicar.

No sustituye una prueba real con el NAS, router, Pi-hole, DuckDNS y Nginx Proxy Manager finales.
