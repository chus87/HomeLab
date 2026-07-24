# Stirling-PDF

Herramientas y edición de PDF.

## Integración con Homelab Installer

- Identificador: `stirling-pdf`
- Categoría: `utilities`
- Versión recomendada: `2.14.2`
- Proxy inverso: `sí`
- Backup: `sí`
- Red del host: `no`

## Almacenamiento

| Recurso | Clase | Preferencia | Fallback local | NAS |
|---|---|---|---|---|
| configs | config | local | `configs` | `- ` |
| logs | logs | local | `logs` | `- ` |
| pipeline | config | local | `pipeline` | `- ` |
| custom | config | local | `customFiles` | `- ` |

La definición ejecutable está en `compose.yaml`; el contrato del módulo está en `app.json` y la política de versiones en `versions.json`.
