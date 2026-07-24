# Home Assistant

Automatización doméstica.

## Integración con Homelab Installer

- Identificador: `home-assistant`
- Categoría: `automation`
- Versión recomendada: `2026.7.3`
- Proxy inverso: `sí`
- Backup: `sí`
- Red del host: `sí`

## Almacenamiento

| Recurso | Clase | Preferencia | Fallback local | NAS |
|---|---|---|---|---|
| config | config | local | `config` | `- ` |
| internal-backup | backup | nas | `backup` | `backups/home-assistant/internal ` |

La definición ejecutable está en `compose.yaml`; el contrato del módulo está en `app.json` y la política de versiones en `versions.json`.
