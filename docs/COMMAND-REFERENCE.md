# Referencia de comandos

> Documento generado desde el registro tipado de comandos. No mantengas listas paralelas.

## Opciones globales

`--config`, `--non-interactive`, `--yes`, `--json`, `--json-lines`, `--dry-run`, 
`--allow-insecure-permissions`, `--verbose` y `--version`.

## Interfaces

### `homelab menu`

Abre el menú interactivo por categorías

- Uso: `homelab menu`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab menu
```

### `homelab tui`

Abre la interfaz avanzada opcional

- Uso: `homelab tui`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab tui
```

### `homelab autocomplete`

Genera autocompletado desde el registro de comandos

- Uso: `homelab autocomplete {bash,zsh,fish}`.
- `shell`: Sin descripción adicional; valores: `bash`, `zsh`, `fish`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab autocomplete bash
```

## Instalación

### `homelab guided`

Ejecuta el asistente guiado de instalación

- Uso: `homelab guided`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab guided
```

## Diagnóstico

### `homelab status`

Resumen rápido del estado del sistema

- Uso: `homelab status [--limit LIMIT]`.
- `--limit`: Número de operaciones recientes (predeterminado: 5); predeterminado: `5`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1, 2, 3, 4.

Ejemplos:

```bash
homelab status
homelab --json status
```

### `homelab doctor`

Diagnóstico detallado con causas y recomendaciones

- Uso: `homelab doctor [{preflight,full}]`.
- `mode`: Sin descripción adicional; valores: `preflight`, `full`; predeterminado: `full`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1, 2, 3, 4.

Ejemplos:

```bash
homelab doctor preflight
homelab doctor full
```

## Operaciones

### `homelab plan`

Calcula el plan de cambios sin aplicarlo

- Uso: `homelab plan [--save PATH]`.
- `--save`: Guarda el plan con sus precondiciones.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab plan
homelab plan --save plan.json
```

### `homelab apply`

Aplica o reanuda un plan transaccional

- Uso: `homelab apply [--plan PATH] [--resume [OPERATION_ID]]`.
- `--plan`: Aplica un plan guardado.
- `--resume`: Reanuda una operación fallida.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1, 3, 5, 6, 8, 75.

Ejemplos:

```bash
homelab apply
homelab apply --resume latest
```

### `homelab operations`

Consulta, reanuda o revierte operaciones

- Uso: `homelab operations ACCIÓN ...`.
- Subcomandos: `list`, `show`, `resume`, `rollback`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab operations list
homelab operations rollback OP_ID
```

## Aplicaciones

### `homelab apps`

Gestiona aplicaciones y funciones opcionales

- Uso: `homelab apps ACCIÓN ...`.
- Subcomandos: `select`, `list`, `enabled`, `enable`, `disable`, `features`, `feature`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab apps list
homelab apps enable pihole
```

### `homelab versions`

Consulta y fija versiones

- Uso: `homelab versions ACCIÓN ...`.
- Subcomandos: `list`, `check`, `refresh`, `select`, `set`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab versions check
homelab versions set pihole 2026.01
```

### `homelab catalog`

Muestra el catálogo validado

- Uso: `homelab catalog`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab catalog
homelab --json catalog
```

## Configuración

### `homelab storage`

Configura almacenamiento local, NAS o híbrido

- Uso: `homelab storage`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab storage
```

### `homelab config`

Lee, valida, compara, importa y modifica configuración

- Uso: `homelab config ACCIÓN ...`.
- Subcomandos: `show`, `list`, `get`, `validate`, `set`, `unset`, `diff`, `edit`, `export`, `import`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab config get storage.mode
homelab config set storage.mode hybrid
```

### `homelab ip`

Ejecuta el asistente de red

- Uso: `homelab ip`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: sí.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab ip
```

### `homelab nas`

Ejecuta el asistente de montaje NAS

- Uso: `homelab nas`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: sí.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab nas
```

## Dominios

### `homelab domains`

Configura y reconcilia DNS, certificados y proxy hosts

- Uso: `homelab domains [--configure]`.
- `--configure`: Configura dominios antes de reconciliar.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab domains
homelab domains --configure
```

## Mantenimiento

### `homelab pull`

Descarga las imágenes seleccionadas

- Uso: `homelab pull`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab pull
```

### `homelab start`

Arranca las aplicaciones seleccionadas

- Uso: `homelab start`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab start
```

### `homelab stop`

Detiene las aplicaciones instaladas

- Uso: `homelab stop`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab stop
```

## Backups

### `homelab backup`

Crea o inicializa backups

- Uso: `homelab backup [--init] [app_id]`.
- `app_id`: Aplicación concreta; por defecto, todas las activas.
- `--init`: Inicializa explícitamente el repositorio Restic.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab backup
homelab backup pihole
```

### `homelab restore`

Verifica o restaura un backup

- Uso: `homelab restore [--verify-only] app_id source`.
- `app_id`: Sin descripción adicional.
- `source`: Sin descripción adicional.
- `--verify-only`: Verifica sin restaurar.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab restore pihole /ruta/backup
```

## Runtime permanente

### `homelab timers`

Instala servicios y temporizadores systemd

- Uso: `homelab timers`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: sí.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab timers
```

### `homelab self`

Gestiona el runtime permanente versionado

- Uso: `homelab self ACCIÓN ...`.
- Subcomandos: `install`, `update`, `status`, `rollback`, `verify`, `prune`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: sí.
- Códigos de salida: 0, 1.
- Alias: `install-self`.

Ejemplos:

```bash
homelab self status
homelab self rollback
```

## Desarrollo

### `homelab validate`

Ejecuta las validaciones del repositorio

- Uso: `homelab validate [{fast,integration,all}]`.
- `suite`: Sin descripción adicional; valores: `fast`, `integration`, `all`; predeterminado: `all`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab validate fast
```

### `homelab validate-app`

Valida un módulo de aplicación

- Uso: `homelab validate-app app_id`.
- `app_id`: Sin descripción adicional.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab validate-app pihole
```

### `homelab test-app`

Prueba un módulo en un perfil simulado

- Uso: `homelab test-app app_id [{local,hybrid}]`.
- `app_id`: Sin descripción adicional.
- `mode`: Sin descripción adicional; valores: `local`, `hybrid`; predeterminado: `local`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab test-app pihole local
```

### `homelab scaffold`

Crea un módulo desde una plantilla

- Uso: `homelab scaffold [--name NAME] [--description DESCRIPTION]
                        [--category CATEGORY] [--homepage HOMEPAGE]
                        [--image IMAGE] [--port PORT]
                        [--repository REPOSITORY]
                        [--provider {static,github_release,github_tag}]
                        [--recommended RECOMMENDED]
                        app_id [template]`.
- `app_id`: Sin descripción adicional.
- `template`: Sin descripción adicional; predeterminado: `web-simple`.
- `--name`: Sin descripción adicional.
- `--description`: Sin descripción adicional.
- `--category`: Sin descripción adicional; predeterminado: `other`.
- `--homepage`: Sin descripción adicional; predeterminado: `https://example.invalid/`.
- `--image`: Sin descripción adicional.
- `--port`: Sin descripción adicional.
- `--repository`: Sin descripción adicional; predeterminado: ``.
- `--provider`: Sin descripción adicional; valores: `static`, `github_release`, `github_tag`; predeterminado: `static`.
- `--recommended`: Sin descripción adicional; predeterminado: `0.1.0`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab scaffold demo web-simple
```

### `homelab docs`

Regenera la documentación derivada

- Uso: `homelab docs`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
homelab docs
```
