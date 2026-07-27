# Referencia de comandos

> Documento generado desde el registro tipado de comandos. No mantengas listas paralelas.

## Opciones globales

`--config`, `--non-interactive`, `--yes`, `--json`, `--json-lines`, `--dry-run`, 
`--allow-insecure-permissions`, `--verbose` y `--version`.

## Interfaces

### `nidoops menu`

Abre el menú interactivo por categorías

- Uso: `nidoops menu`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops menu
```

### `nidoops tui`

Abre la interfaz avanzada opcional

- Uso: `nidoops tui`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops tui
```

### `nidoops autocomplete`

Genera autocompletado desde el registro de comandos

- Uso: `nidoops autocomplete {bash,zsh,fish}`.
- `shell`: Sin descripción adicional; valores: `bash`, `zsh`, `fish`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops autocomplete bash
```

## Instalación

### `nidoops guided`

Ejecuta el asistente guiado de instalación

- Uso: `nidoops guided`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops guided
```

## Diagnóstico

### `nidoops status`

Resumen rápido del estado del sistema

- Uso: `nidoops status [--limit LIMIT]`.
- `--limit`: Número de operaciones recientes (predeterminado: 5); predeterminado: `5`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1, 2, 3, 4.

Ejemplos:

```bash
nidoops status
nidoops --json status
```

### `nidoops doctor`

Revisa el sistema con detalle y explica cómo resolver cada problema

- Uso: `nidoops doctor [{preflight,full}]`.
- `mode`: Sin descripción adicional; valores: `preflight`, `full`; predeterminado: `full`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1, 2, 3, 4.

Ejemplos:

```bash
nidoops doctor preflight
nidoops doctor full
```

## Operaciones

### `nidoops plan`

Te enseña qué va a cambiar antes de tocar el sistema

- Uso: `nidoops plan [--save PATH]`.
- `--save`: Guarda el plan con sus precondiciones.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops plan
nidoops plan --save plan.json
```

### `nidoops apply`

Aplica los cambios aprobados o continúa una operación interrumpida

- Uso: `nidoops apply [--plan PATH] [--resume [OPERATION_ID]]`.
- `--plan`: Aplica un plan guardado.
- `--resume`: Reanuda una operación fallida.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1, 3, 5, 6, 8, 75.

Ejemplos:

```bash
nidoops apply
nidoops apply --resume latest
```

### `nidoops operations`

Consulta trabajos anteriores, continúa uno interrumpido o deshaz cambios

- Uso: `nidoops operations ACCIÓN ...`.
- Subcomandos: `list`, `show`, `resume`, `rollback`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops operations list
nidoops operations rollback OP_ID
```

## Aplicaciones

### `nidoops apps`

Elige aplicaciones y activa solo las funciones que necesitas

- Uso: `nidoops apps ACCIÓN ...`.
- Subcomandos: `select`, `list`, `enabled`, `enable`, `disable`, `features`, `feature`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops apps list
nidoops apps enable pihole
```

### `nidoops versions`

Consulta versiones y elige cuál quieres instalar

- Uso: `nidoops versions ACCIÓN ...`.
- Subcomandos: `list`, `check`, `refresh`, `select`, `set`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops versions check
nidoops versions set pihole 2026.01
```

### `nidoops catalog`

Muestra el catálogo validado

- Uso: `nidoops catalog`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops catalog
nidoops --json catalog
```

### `nidoops import-compose`

Estudia un Docker Compose externo y prepara una aplicación revisable, sin ejecutarla

- Uso: `nidoops import-compose [--override IMPORT_OVERRIDES]
                              [--profile IMPORT_PROFILES]
                              [--files-dir IMPORT_FILES_DIR]
                              [--app-id IMPORT_APP_ID] [--name IMPORT_NAME]
                              [--description IMPORT_DESCRIPTION]
                              [--category IMPORT_CATEGORY]
                              [--homepage IMPORT_HOMEPAGE]
                              [--access {none,lan,public}]
                              [--proxy-service IMPORT_PROXY_SERVICE]
                              [--proxy-port IMPORT_PROXY_PORT]
                              [--storage RECURSO=local|nas]
                              [--value VARIABLE=VALOR]
                              [--image-tag SERVICIO=ETIQUETA]
                              [--accept-risk CÓDIGO]
                              [--risk-action CÓDIGO=ACCIÓN]
                              [--risk-reason CÓDIGO=MOTIVO]
                              [--keep-port SERVICIO:PUERTO/PROTOCOLO]
                              [--activate] [--allow-http]
                              [--max-bytes IMPORT_MAX_BYTES]
                              [--session IMPORT_SESSION] [--resume]
                              [--refresh-source] [--no-cache]
                              source`.
- `source`: URL HTTPS o ruta local del archivo Compose principal.
- `--override`: Compose adicional; se aplica en el orden indicado; predeterminado: `[]`.
- `--profile`: Perfil de Compose que quieres activar; predeterminado: `[]`.
- `--files-dir`: Carpeta con .env, configs, secrets, Dockerfile u otros archivos asociados.
- `--app-id`: Sin descripción adicional.
- `--name`: Sin descripción adicional.
- `--description`: Sin descripción adicional.
- `--category`: Sin descripción adicional; predeterminado: `other`.
- `--homepage`: Sin descripción adicional.
- `--access`: Sin descripción adicional; valores: `none`, `lan`, `public`.
- `--proxy-service`: Sin descripción adicional.
- `--proxy-port`: Sin descripción adicional.
- `--storage`: Sin descripción adicional; predeterminado: `[]`.
- `--value`: Sin descripción adicional; predeterminado: `[]`.
- `--image-tag`: Sin descripción adicional; predeterminado: `[]`.
- `--accept-risk`: Sin descripción adicional; predeterminado: `[]`.
- `--risk-action`: Sin descripción adicional; predeterminado: `[]`.
- `--risk-reason`: Sin descripción adicional; predeterminado: `[]`.
- `--keep-port`: Sin descripción adicional; predeterminado: `[]`.
- `--activate`: Deja el módulo visible tras generarlo.
- `--allow-http`: Permite HTTP sin cifrar; no recomendado.
- `--max-bytes`: Sin descripción adicional; predeterminado: `2097152`.
- `--session`: Identificador de una sesión de importación.
- `--resume`: Continúa una sesión guardada.
- `--refresh-source`: Ignora la caché y vuelve a descargar.
- `--no-cache`: No lee ni escribe la caché de importación.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.
- Alias: `import-app`.

Ejemplos:

```bash
nidoops import-compose https://ejemplo/compose.yaml
nidoops import-compose ./compose.yaml --dry-run
```

### `nidoops refresh-compose`

Compara una nueva versión de un Compose importado y prepara un borrador de actualización

- Uso: `nidoops refresh-compose [--override IMPORT_OVERRIDES]
                               [--profile IMPORT_PROFILES]
                               [--files-dir IMPORT_FILES_DIR]
                               [--app-id IMPORT_APP_ID] [--name IMPORT_NAME]
                               [--description IMPORT_DESCRIPTION]
                               [--category IMPORT_CATEGORY]
                               [--homepage IMPORT_HOMEPAGE]
                               [--access {none,lan,public}]
                               [--proxy-service IMPORT_PROXY_SERVICE]
                               [--proxy-port IMPORT_PROXY_PORT]
                               [--storage RECURSO=local|nas]
                               [--value VARIABLE=VALOR]
                               [--image-tag SERVICIO=ETIQUETA]
                               [--accept-risk CÓDIGO]
                               [--risk-action CÓDIGO=ACCIÓN]
                               [--risk-reason CÓDIGO=MOTIVO]
                               [--keep-port SERVICIO:PUERTO/PROTOCOLO]
                               [--activate] [--allow-http]
                               [--max-bytes IMPORT_MAX_BYTES]
                               [--session IMPORT_SESSION] [--resume]
                               [--refresh-source] [--no-cache]
                               refresh_app_id source`.
- `refresh_app_id`: Aplicación importada que quieres actualizar.
- `source`: URL HTTPS o ruta local del archivo Compose principal.
- `--override`: Compose adicional; se aplica en el orden indicado; predeterminado: `[]`.
- `--profile`: Perfil de Compose que quieres activar; predeterminado: `[]`.
- `--files-dir`: Carpeta con .env, configs, secrets, Dockerfile u otros archivos asociados.
- `--app-id`: Sin descripción adicional.
- `--name`: Sin descripción adicional.
- `--description`: Sin descripción adicional.
- `--category`: Sin descripción adicional; predeterminado: `other`.
- `--homepage`: Sin descripción adicional.
- `--access`: Sin descripción adicional; valores: `none`, `lan`, `public`.
- `--proxy-service`: Sin descripción adicional.
- `--proxy-port`: Sin descripción adicional.
- `--storage`: Sin descripción adicional; predeterminado: `[]`.
- `--value`: Sin descripción adicional; predeterminado: `[]`.
- `--image-tag`: Sin descripción adicional; predeterminado: `[]`.
- `--accept-risk`: Sin descripción adicional; predeterminado: `[]`.
- `--risk-action`: Sin descripción adicional; predeterminado: `[]`.
- `--risk-reason`: Sin descripción adicional; predeterminado: `[]`.
- `--keep-port`: Sin descripción adicional; predeterminado: `[]`.
- `--activate`: Deja el módulo visible tras generarlo.
- `--allow-http`: Permite HTTP sin cifrar; no recomendado.
- `--max-bytes`: Sin descripción adicional; predeterminado: `2097152`.
- `--session`: Identificador de una sesión de importación.
- `--resume`: Continúa una sesión guardada.
- `--refresh-source`: Ignora la caché y vuelve a descargar.
- `--no-cache`: No lee ni escribe la caché de importación.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.
- Alias: `refresh-app`.

Ejemplos:

```bash
nidoops refresh-compose immich-custom https://ejemplo/compose.yaml
```

## Configuración

### `nidoops storage`

Decide qué guardar en el SSD y qué guardar en el NAS

- Uso: `nidoops storage`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops storage
```

### `nidoops config`

Lee, valida, compara, importa y modifica configuración

- Uso: `nidoops config ACCIÓN ...`.
- Subcomandos: `show`, `list`, `get`, `validate`, `set`, `unset`, `diff`, `edit`, `export`, `import`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops config get storage.mode
nidoops config set storage.mode hybrid
```

### `nidoops ip`

Ejecuta el asistente de red

- Uso: `nidoops ip`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: sí.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops ip
```

### `nidoops nas`

Ejecuta el asistente de montaje NAS

- Uso: `nidoops nas`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: sí.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops nas
```

## Dominios

### `nidoops domains`

Prepara nombres locales, certificados y accesos mediante Nginx Proxy Manager

- Uso: `nidoops domains [--configure]`.
- `--configure`: Configura dominios antes de reconciliar.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops domains
nidoops domains --configure
```

## Mantenimiento

### `nidoops pull`

Descarga las imágenes seleccionadas

- Uso: `nidoops pull`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops pull
```

### `nidoops start`

Arranca las aplicaciones seleccionadas

- Uso: `nidoops start`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops start
```

### `nidoops stop`

Detiene las aplicaciones instaladas

- Uso: `nidoops stop`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops stop
```

## Backups

### `nidoops backup`

Crea copias de seguridad o prepara su destino

- Uso: `nidoops backup [--init] [app_id]`.
- `app_id`: Aplicación concreta; por defecto, todas las activas.
- `--init`: Inicializa explícitamente el repositorio Restic.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops backup
nidoops backup pihole
```

### `nidoops restore`

Comprueba una copia de seguridad o recupera tus datos

- Uso: `nidoops restore [--verify-only] app_id source`.
- `app_id`: Sin descripción adicional.
- `source`: Sin descripción adicional.
- `--verify-only`: Verifica sin restaurar.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops restore pihole /ruta/backup
```

## Instalación permanente

### `nidoops timers`

Activa las copias, actualizaciones y comprobaciones automáticas

- Uso: `nidoops timers`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: sí.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops timers
```

### `nidoops self`

Instala, comprueba o recupera la versión permanente de NidoOps

- Uso: `nidoops self ACCIÓN ...`.
- Subcomandos: `install`, `update`, `status`, `rollback`, `verify`, `prune`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: sí.
- Códigos de salida: 0, 1.
- Alias: `install-self`.

Ejemplos:

```bash
nidoops self status
nidoops self rollback
```

## Desarrollo

### `nidoops validate`

Ejecuta las validaciones del repositorio

- Uso: `nidoops validate [{fast,integration,all}]`.
- `suite`: Sin descripción adicional; valores: `fast`, `integration`, `all`; predeterminado: `all`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops validate fast
```

### `nidoops validate-app`

Valida un módulo de aplicación

- Uso: `nidoops validate-app app_id`.
- `app_id`: Sin descripción adicional.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops validate-app pihole
```

### `nidoops test-app`

Prueba un módulo en un perfil simulado

- Uso: `nidoops test-app app_id [{local,hybrid}]`.
- `app_id`: Sin descripción adicional.
- `mode`: Sin descripción adicional; valores: `local`, `hybrid`; predeterminado: `local`.
- Modifica el sistema: no.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops test-app pihole local
```

### `nidoops scaffold`

Crea un módulo desde una plantilla

- Uso: `nidoops scaffold [--name NAME] [--description DESCRIPTION]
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
nidoops scaffold demo web-simple
```

### `nidoops docs`

Regenera la documentación derivada

- Uso: `nidoops docs`.
- Modifica el sistema: sí.
- Requiere privilegios elevados: no.
- Códigos de salida: 0, 1.

Ejemplos:

```bash
nidoops docs
```
