# Nextcloud

Nube personal y sincronización de archivos.

## Integración con Homelab Installer

- Identificador: `nextcloud`
- Categoría: `storage`
- Versión recomendada: `34.0.1-apache`
- Proxy inverso: `sí`
- Backup: `sí`
- Red del host: `no`

## Almacenamiento

| Recurso | Clase | Preferencia | Fallback local | NAS |
|---|---|---|---|---|
| html | application | local | `html` | `- ` |
| user-data | bulk | nas | `user-files` | `nextcloud/data ` |
| database | database | local | `database` | `- ` |

La definición ejecutable está en `compose.yaml`; el contrato del módulo está en `app.json` y la política de versiones en `versions.json`.
