# LubeLogger

Historial y mantenimiento de vehículos.

## Integración con Homelab Installer

- Identificador: `lubelogger`
- Categoría: `productivity`
- Versión recomendada: `v1.7.0`
- Proxy inverso: `sí`
- Backup: `sí`
- Red del host: `no`

## Almacenamiento

| Recurso | Clase | Preferencia | Fallback local | NAS |
|---|---|---|---|---|
| data | application | local | `app` | `- ` |
| keys | secrets | local | `keys` | `- ` |

La definición ejecutable está en `compose.yaml`; el contrato del módulo está en `app.json` y la política de versiones en `versions.json`.
