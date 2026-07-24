# Nginx Proxy Manager

Proxy inverso, HTTPS y certificados.

## Integración con Homelab Installer

- Identificador: `nginx-proxy-manager`
- Categoría: `infrastructure`
- Versión recomendada: `2.15.1`
- Proxy inverso: `no`
- Backup: `sí`
- Red del host: `no`

## Almacenamiento

| Recurso | Clase | Preferencia | Fallback local | NAS |
|---|---|---|---|---|
| npm-data | application | local | `npm` | `- ` |
| letsencrypt | certificates | local | `letsencrypt` | `- ` |
| database | database | local | `postgres` | `- ` |

La definición ejecutable está en `compose.yaml`; el contrato del módulo está en `app.json` y la política de versiones en `versions.json`.
