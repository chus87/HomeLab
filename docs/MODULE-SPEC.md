# Contrato de módulos — esquema 2

Este documento define el contrato estable que debe cumplir cualquier aplicación
integrada en Homelab Installer 4. El contrato se mantiene compatible con la versión 3.1. El objetivo es que añadir una aplicación
consista únicamente en crear `apps/<id>/`.

## 1. Estructura mínima

```text
apps/<id>/
├── app.json
├── versions.json
├── compose.yaml
├── README.md
├── nginx-advanced.conf        opcional
└── hooks/
    ├── configure.sh           obligatorio
    └── ...                    opcionales
```

El nombre de la carpeta debe coincidir exactamente con `app.json.id`.

## 2. `app.json`

Debe cumplir `schemas/app.schema.json` y usar:

```json
"schema_version": 2
```

No se admiten propiedades desconocidas.

### Identidad

| Campo | Uso |
|---|---|
| `id` | Identificador estable en minúsculas y guiones. |
| `name` | Nombre visible. |
| `description` | Descripción breve. |
| `category` | Agrupación del catálogo. |
| `status` | `active`, `draft` o `deprecated`. |
| `homepage` | Página oficial. |
| `order` | Orden de instalación y presentación. |

Un módulo `draft` se valida, pero no aparece como instalable.

### Dependencias

```json
"dependencies": {
  "required": ["nginx-proxy-manager"],
  "optional": []
}
```

Las dependencias obligatorias se seleccionan automáticamente. No se permiten
referencias inexistentes ni ciclos.

### Capacidades

```json
"capabilities": {
  "proxy": true,
  "dns": true,
  "backup": true,
  "restore": false,
  "host_network": false
}
```

Estas capacidades permiten al núcleo mostrar, planificar y validar el módulo
sin conocer su implementación.

### Seguridad

```json
"security": {
  "no_new_privileges": true,
  "privileged": "never",
  "capabilities": [],
  "optional_features": [],
  "notes": []
}
```

`privileged` puede ser `never`, `optional` o `required`. Toda excepción debe quedar documentada. El Compose base debe usar el mínimo privilegio; una función opcional genera `compose.features.yaml` desde `configure.sh`. Los identificadores de funciones se declaran en `optional_features`, se validan contra la configuración y forman parte del checksum operativo del despliegue.

Cada servicio debe declarar, salvo incompatibilidad oficial documentada:

- `init: true`;
- `security_opt: [no-new-privileges:true]`;
- `mem_limit` configurable;
- `pids_limit` configurable.

Bases de datos y cachés no deben publicar puertos y deben usar redes internas cuando no necesitan salida.

### Almacenamiento

Cada recurso persistente contiene:

| Campo | Significado |
|---|---|
| `id` | Nombre lógico único. |
| `env` | Variable que recibirá el hook de configuración. |
| `class` | Tipo: database, bulk, config, cache, etc. |
| `preferred` | `local` o `nas`. |
| `local` | Ruta relativa bajo `~/dockers/<app>/data`. |
| `nas` | Ruta relativa bajo `NAS/dockers`; puede estar vacía. |
| `network_allowed` | Permite o prohíbe almacenamiento de red. |
| `write_ids` | UID/GID que deben escribir. |
| `fallback_mode` | Permiso alternativo si no hay ACL. |

Reglas obligatorias:

- Toda persistencia debe tener fallback local.
- Una base de datos debe declarar `network_allowed: false` salvo justificación
  documentada y validada.
- Las rutas son relativas, no contienen `..` y no pueden escapar de las raíces
  gestionadas.
- El Compose utiliza la variable escrita por `configure.sh`, no rutas literales.

### Puertos del host

```json
"host_ports": [
  {"protocol": "tcp", "port": 8123, "scope": "lan"}
]
```

El núcleo comprueba colisiones antes del primer despliegue.

### Proxy y DNS

```json
"proxy": {
  "enabled": true,
  "host": "paperless",
  "port": 8000,
  "scheme": "http",
  "websocket": true,
  "default_access": "lan"
},
"dns": {"suggested_prefix": "paperless"}
```

El módulo no llama directamente a la API de Pi-hole o NPM. El núcleo utiliza
esta declaración y `nginx-advanced.conf`.

### Acceso y credenciales

El núcleo no contiene casos especiales por aplicación. El módulo declara cómo mostrar el primer acceso:

```json
"access": {"protocol": "http", "direct_port": 8000},
"credentials": {
  "mode": "generated",
  "fields": [
    {"label": "Usuario", "source": "secret", "key": "APP_ADMIN_USER"},
    {"label": "Contraseña", "source": "secret", "key": "APP_ADMIN_PASSWORD"}
  ],
  "onboarding_note": "Completa el primer acceso desde la interfaz."
}
```

`source` puede ser `secret`, `config` o `literal`. Solo se exportan los campos declarados. No deben declararse contraseñas internas de bases de datos ni tokens técnicos. `direct_port` puede ser `null` cuando el acceso solo se realiza mediante proxy.

### Backup y restauración

```json
"backup": {"supported": true, "consistency": "quiesced"},
"restore": {"supported": false, "documentation": "docs/BACKUP-RESTORE.md"}
```

Valores de consistencia:

- `online`: copia segura mientras la aplicación continúa funcionando.
- `quiesced`: se pausa escritura o se usa modo mantenimiento.
- `offline`: se detiene el proyecto.
- `metadata-only`: no hay datos de usuario persistentes.

Si `restore.supported` es verdadero, debe existir el hook `restore`.

### Salud

```json
"health": {"strategy": "compose", "timeout": 600}
```

- `compose`: se inspecciona el healthcheck o estado de los contenedores.
- `hook`: el módulo implementa `healthcheck.sh`.

### Hooks

Los nombres permitidos son:

```text
configure
pre_install
post_install
pre_upgrade
post_upgrade
pre_apply
post_apply
post_domain
healthcheck
backup
verify_backup
restore
pre_remove
post_remove
```

Las rutas deben tener forma `hooks/nombre.sh` y ser ejecutables.

## 3. `versions.json`

Debe cumplir `schemas/versions.schema.json` y usar `schema_version: 1`.

Ejemplo:

```json
{
  "schema_version": 1,
  "recommended": "2.18.4",
  "provider": {
    "type": "github_release",
    "repository": "paperless-ngx/paperless-ngx",
    "channel": "stable",
    "include_prereleases": false
  },
  "normalization": {
    "strip_prefix": "v",
    "append_suffix": ""
  },
  "latest_requires_confirmation": true,
  "version_env": "PAPERLESS_NGX_VERSION",
  "images": [
    {
      "name": "server",
      "reference": "ghcr.io/paperless-ngx/paperless-ngx:{version}",
      "versioned": true
    }
  ],
  "compatibility": {
    "minimum_supported": "",
    "maximum_supported": "",
    "notes": []
  }
}
```

Una referencia versionada debe contener `{version}`. Las imágenes auxiliares
pueden fijarse por etiqueta o digest y declarar `versioned: false`.

## 4. `compose.yaml`

Reglas:

- `name` debe coincidir con el ID del módulo.
- Todos los contenedores usan `restart: unless-stopped` salvo motivo documentado.
- No se usa `latest` en módulos activos.
- Los servicios internos no publican puertos innecesarios.
- Las bases de datos usan redes internas.
- Los bind mounts usan `create_host_path: false`.
- La versión principal procede de la variable declarada en `versions.json`.
- El Compose debe poder renderizarse con `.env` generado por `configure.sh`.

## 5. API de hooks

Los hooks se ejecutan con Bash estricto y pueden cargar:

```bash
source "$HOMELAB_LIB_DIR/hook-api.sh"
```

Variables estables:

```text
APP_ID / HOMELAB_APP_ID
APP_DIR / HOMELAB_APP_DIR
APP_VERSION / HOMELAB_APP_VERSION
APP_DOMAIN / HOMELAB_APP_DOMAIN
APP_ACCESS / HOMELAB_APP_ACCESS
HOMELAB_CONFIG_FILE
HOMELAB_STATE_FILE
HOMELAB_LOCK_FILE
HOMELAB_SECRETS_DIR
HOMELAB_ADMIN_USER
HOMELAB_ADMIN_EMAIL
HOMELAB_TIMEZONE
HOMELAB_SERVER_IP
HOMELAB_PROXY_NETWORK
HOMELAB_BACKUP_ROOT
HOMELAB_STORAGE_MODE
HOMELAB_STORAGE_BACKEND
HOMELAB_APP_STORAGE_JSON
STORAGE_<ENV_DECLARADA>
HOMELAB_DRY_RUN
```

Funciones de `hook-api.sh`:

```text
hook_secret_get
hook_secret_set
hook_random
env_quote
hook_docker
hook_compose
hook_log
hook_require
```

Los secretos se guardan fuera de la carpeta de aplicación y se reutilizan.

### Códigos de salida

| Código | Interpretación |
|---:|---|
| `0` | Correcto. |
| `10` | No hay trabajo; el núcleo continúa. |
| `20` | Fallo temporal; el núcleo reintenta hasta tres veces. |
| Otros | Error fatal del hook. |

Los hooks deben ser idempotentes: repetirlos no debe borrar datos ni generar
secretos diferentes.

## 6. API de backup

El hook `backup` recibe:

```text
APP_ID
APP_DIR
BACKUP_TMP
BACKUP_ROOT
HOMELAB_CONFIG_FILE
HOMELAB_STATE_FILE
```

Puede cargar `backup-api.sh`, que ofrece:

```text
bdocker, broot, bcompose, bproject_running
btar, brsync, benv, bfatal
bstop, brestart, bassert_file
bdata, bregister_external
buntar_restore, brsync_restore, brestore_tree
```

`benv` analiza `.env` como datos y nunca lo ejecuta. `bdata` copia al staging
con filesystem y registra la ruta directamente en el snapshot cuando el backend
es Restic.

El hook `backup` escribe dentro de `BACKUP_TMP` o registra rutas externas. El
núcleo añade proyecto, manifiesto, sumas SHA-256, backend y retención.

El hook `restore` recibe `RESTORE_SOURCE` y debe restaurar sobre las rutas de la
instalación activa. No debe sustituir `.env`, Compose ni credenciales. El núcleo
crea un backup previo, ejecuta el healthcheck y recupera ese backup si falla.

## 7. Compatibilidad futura

- El núcleo soporta actualmente `app.json schema_version: 2`.
- Un cambio incompatible incrementará el esquema.
- Un instalador antiguo rechazará módulos de un esquema futuro.
- Las migraciones de datos específicas deben implementarse en hooks de upgrade
  o en una futura tabla explícita de migraciones del módulo.

## 8. Criterio de aceptación

Un módulo está listo cuando supera:

```bash
homelab validate-app <id>
homelab test-app <id> local
homelab test-app <id> hybrid
homelab validate
```

Además debe probarse en una máquina o VM antes de marcarlo como `active`.
