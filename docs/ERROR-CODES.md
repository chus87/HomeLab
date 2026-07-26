# Códigos de error

Los errores de aplicación heredan de `HomelabError` y pueden incluir código, causa, aplicación, operación, fase, reintentabilidad, recomendación, comando sugerido y errores secundarios de rollback.

| Código simbólico | Significado |
|---|---|
| `OPERATION_FAILED` | Fallo operativo genérico. |
| `INVALID_CONFIGURATION` | Configuración inválida. |
| `VALIDATION_FAILED` | Entrada o contrato no válido. |
| `MISSING_DEPENDENCY` | Falta una herramienta o extra opcional. |
| `CONFLICT` | El estado actual impide la operación. |
| `CANCELLED` | Cancelación explícita o segura. |
| `LOCKED` | Existe un bloqueo operativo. |
| `NAS_UNAVAILABLE` | El almacenamiento NAS no está disponible. |
| `DOCKER_ERROR` | Docker o Compose devolvió un error. |
| `HEALTHCHECK_FAILED` | El despliegue no alcanzó un estado saludable. |
| `BACKUP_FAILED` | Falló la creación o verificación de un backup. |
| `RESTORE_FAILED` | Falló una restauración. |
| `ROLLBACK_FAILED` | Falló la compensación; se conserva también el error primario. |
| `INTERNAL_ERROR` | Error interno no clasificado. |

Los códigos de salida del proceso se documentan por comando en [Referencia de comandos](COMMAND-REFERENCE.md). Un código simbólico describe la causa para automatización; el código de salida describe la clase general de terminación del proceso.
