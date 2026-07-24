# Pi-hole

DNS local y bloqueo de publicidad.

## Integración con Homelab Installer

- Identificador: `pihole`
- Categoría: `infrastructure`
- Versión recomendada: `2026.07.2`
- Proxy inverso: `sí`
- Backup: `sí`
- Red del host: `sí`

## Almacenamiento

| Recurso | Clase | Preferencia | Fallback local | NAS |
|---|---|---|---|---|
| config | config | local | `etc-pihole` | `- ` |
| dnsmasq | config | local | `etc-dnsmasq.d` | `- ` |

La definición ejecutable está en `compose.yaml`; el contrato del módulo está en `app.json` y la política de versiones en `versions.json`.
