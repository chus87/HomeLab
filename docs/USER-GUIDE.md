# Manual de usuario

## Modos de uso

### Menú

```bash
homelab
```

### Instalación guiada completa

```bash
homelab guided
```

### Automatización

```bash
homelab --non-interactive --yes plan
homelab --non-interactive --yes apply
```

Usa `--dry-run` para ver comandos sin aplicarlos y `--json` para salida procesable.

## Flujo recomendado

1. `homelab doctor preflight`
2. `homelab ip`
3. `homelab nas` o seleccionar almacenamiento local
4. `homelab apps select`
5. `homelab versions select`
6. `homelab domains --configure`
7. `homelab plan`
8. `homelab apply`
9. `homelab timers`
10. `homelab doctor`

## Estado y reanudación

Cada operación se registra en SQLite con PID, arranque del sistema y heartbeat. Solo se marca como abandonada cuando su proceso ya no está activo; una segunda ejecución no invalida una instalación en curso. Las fases idempotentes reutilizan secretos, rutas, imágenes y configuraciones ya válidas.

## Aplicaciones

`apps list` muestra selección, instalación y versión. `apps enable` añade dependencias obligatorias. `apps disable` detiene una aplicación al aplicar el plan, sin borrar datos.

## Versiones

La versión recomendada es la probada por el catálogo. La última versión se consulta externamente y puede requerir confirmación. Después de descargar una imagen, el instalador guarda su digest para reproducibilidad.

## Almacenamiento

- `local`: todo bajo `~/dockers`.
- `auto`: usa NAS si existe al fijar la instalación; en caso contrario, local.
- `hybrid`: datos voluminosos en NAS y bases/configuración en local.

Las rutas quedan fijadas. La aparición de un NAS no mueve datos automáticamente, y la desaparición de un NAS no activa un fallback silencioso.

## Backups

```bash
homelab backup
homelab backup immich
```

Los backups pueden usar filesystem o Restic. Para crear por primera vez un repositorio Restic ejecuta `homelab backup --init`. Un backup normal nunca inicializa un repositorio. Antes de restaurar, el sistema valida el origen y crea una copia de seguridad del estado actual.

## Dominios

Cada aplicación puede configurarse como:

- `public`: LAN e Internet.
- `lan`: solo subred local.
- `none`: sin Proxy Host.

El reconciliador conserva recursos manuales y solo modifica los registrados como gestionados.

## Tareas automáticas

Valores predeterminados:

- Backup: martes y viernes a las 03:00.
- Actualización de Ubuntu y reinicio: domingo a las 04:00.
- Vigilancia del NAS: periódica.
- DuckDNS: periódica cuando está activado.
