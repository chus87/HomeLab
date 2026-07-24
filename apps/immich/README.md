# Immich

Gestión privada de fotografías y vídeos.

## Integración con Homelab Installer

- Identificador: `immich`
- Categoría: `media`
- Versión recomendada: `v3.0.3`
- Proxy inverso: `sí`
- Backup: `sí`
- Red del host: `no`

## Almacenamiento

| Recurso | Clase | Preferencia | Fallback local | NAS |
|---|---|---|---|---|
| library | bulk | nas | `library` | `immich/library ` |
| database | database | local | `postgres` | `- ` |
| model-cache | cache | local | `model-cache` | `- ` |

La definición ejecutable está en `compose.yaml`; el contrato del módulo está en `app.json` y la política de versiones en `versions.json`.
