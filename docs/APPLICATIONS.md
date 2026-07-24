# Catálogo de aplicaciones

> Documento generado automáticamente con `./homelab.sh docs`. No lo edites a mano.

| Aplicación | Categoría | Recomendada | Proxy | Red host | Backup | NAS preferido |
|---|---|---:|---|---|---|---|
| [Nginx Proxy Manager](../apps/nginx-proxy-manager/README.md) | infrastructure | `2.15.1` | no | no | sí | — |
| [Pi-hole](../apps/pihole/README.md) | infrastructure | `2026.07.2` | sí | sí | sí | — |
| [Home Assistant](../apps/home-assistant/README.md) | automation | `2026.7.3` | sí | sí | sí | internal-backup |
| [OmniTools](../apps/omnitools/README.md) | utilities | `0.6.0` | sí | no | sí | — |
| [LubeLogger](../apps/lubelogger/README.md) | productivity | `v1.7.0` | sí | no | sí | — |
| [Stirling-PDF](../apps/stirling-pdf/README.md) | utilities | `2.14.2` | sí | no | sí | — |
| [Nextcloud](../apps/nextcloud/README.md) | storage | `34.0.1-apache` | sí | no | sí | user-data |
| [Immich](../apps/immich/README.md) | media | `v3.0.3` | sí | no | sí | library |

## Fichas

### Nginx Proxy Manager

Proxy inverso, HTTPS y certificados.

- **ID:** `nginx-proxy-manager`
- **Versión recomendada:** `2.15.1`
- **Dependencias obligatorias:** ninguna
- **Puertos del host:** `tcp/80`, `tcp/81`, `tcp/443`
- **Proxy:** No usa Proxy Host.
- **Datos preferentemente locales:** npm-data, letsencrypt, database
- **Datos preferentemente en NAS:** ninguno
- **Backup:** sí; consistencia `quiesced`
- **Restauración automática:** sí
- **Imágenes:**
  - `docker.io/jc21/nginx-proxy-manager:{version}`
  - `docker.io/library/postgres:17.10-alpine`

### Pi-hole

DNS local y bloqueo de publicidad.

- **ID:** `pihole`
- **Versión recomendada:** `2026.07.2`
- **Dependencias obligatorias:** ninguna
- **Puertos del host:** `tcp/53`, `udp/53`, `tcp/8081`
- **Proxy:** `http://host.docker.internal:8081`; acceso propuesto `lan`.
- **Datos preferentemente locales:** config, dnsmasq
- **Datos preferentemente en NAS:** ninguno
- **Backup:** sí; consistencia `quiesced`
- **Restauración automática:** sí
- **Imágenes:**
  - `docker.io/pihole/pihole:{version}`

### Home Assistant

Automatización doméstica.

- **ID:** `home-assistant`
- **Versión recomendada:** `2026.7.3`
- **Dependencias obligatorias:** ninguna
- **Puertos del host:** `tcp/8123`
- **Proxy:** `http://host.docker.internal:8123`; acceso propuesto `public`.
- **Datos preferentemente locales:** config
- **Datos preferentemente en NAS:** internal-backup
- **Backup:** sí; consistencia `quiesced`
- **Restauración automática:** sí
- **Imágenes:**
  - `ghcr.io/home-assistant/home-assistant:{version}`

### OmniTools

Herramientas web de propósito general.

- **ID:** `omnitools`
- **Versión recomendada:** `0.6.0`
- **Dependencias obligatorias:** `nginx-proxy-manager`
- **Puertos del host:** ninguno
- **Proxy:** `http://omnitools:80`; acceso propuesto `lan`.
- **Datos preferentemente locales:** ninguno
- **Datos preferentemente en NAS:** ninguno
- **Backup:** sí; consistencia `metadata-only`
- **Restauración automática:** sí
- **Imágenes:**
  - `docker.io/iib0011/omni-tools:{version}`

### LubeLogger

Historial y mantenimiento de vehículos.

- **ID:** `lubelogger`
- **Versión recomendada:** `v1.7.0`
- **Dependencias obligatorias:** `nginx-proxy-manager`
- **Puertos del host:** ninguno
- **Proxy:** `http://lubelogger:8080`; acceso propuesto `public`.
- **Datos preferentemente locales:** data, keys
- **Datos preferentemente en NAS:** ninguno
- **Backup:** sí; consistencia `quiesced`
- **Restauración automática:** sí
- **Imágenes:**
  - `ghcr.io/hargata/lubelogger:{version}`

### Stirling-PDF

Herramientas y edición de PDF.

- **ID:** `stirling-pdf`
- **Versión recomendada:** `2.14.2`
- **Dependencias obligatorias:** `nginx-proxy-manager`
- **Puertos del host:** ninguno
- **Proxy:** `http://stirling-pdf:8080`; acceso propuesto `lan`.
- **Datos preferentemente locales:** configs, logs, pipeline, custom
- **Datos preferentemente en NAS:** ninguno
- **Backup:** sí; consistencia `quiesced`
- **Restauración automática:** sí
- **Imágenes:**
  - `docker.io/stirlingtools/stirling-pdf:{version}`

### Nextcloud

Nube personal y sincronización de archivos.

- **ID:** `nextcloud`
- **Versión recomendada:** `34.0.1-apache`
- **Dependencias obligatorias:** `nginx-proxy-manager`
- **Puertos del host:** ninguno
- **Proxy:** `http://nextcloud:80`; acceso propuesto `public`.
- **Datos preferentemente locales:** html, database
- **Datos preferentemente en NAS:** user-data
- **Backup:** sí; consistencia `quiesced`
- **Restauración automática:** sí
- **Imágenes:**
  - `docker.io/library/nextcloud:{version}`
  - `docker.io/library/mariadb:11.8.8`
  - `docker.io/library/redis:8.2.7-alpine`

### Immich

Gestión privada de fotografías y vídeos.

- **ID:** `immich`
- **Versión recomendada:** `v3.0.3`
- **Dependencias obligatorias:** `nginx-proxy-manager`
- **Puertos del host:** ninguno
- **Proxy:** `http://immich-server:2283`; acceso propuesto `public`.
- **Datos preferentemente locales:** database, model-cache
- **Datos preferentemente en NAS:** library
- **Backup:** sí; consistencia `quiesced`
- **Restauración automática:** sí
- **Imágenes:**
  - `ghcr.io/immich-app/immich-server:{version}`
  - `ghcr.io/immich-app/immich-machine-learning:{version}`
  - `docker.io/valkey/valkey:9@sha256:4963247afc4cd33c7d3b2d2816b9f7f8eeebab148d29056c2ca4d7cbc966f2d9`
  - `ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0@sha256:bcf63357191b76a916ae5eb93464d65c07511da41e3bf7a8416db519b40b1c23`

## Orden de instalación

1. **Nginx Proxy Manager** (`nginx-proxy-manager`), dependencias: ninguna.
2. **Pi-hole** (`pihole`), dependencias: ninguna.
3. **Home Assistant** (`home-assistant`), dependencias: ninguna.
4. **OmniTools** (`omnitools`), dependencias: nginx-proxy-manager.
5. **LubeLogger** (`lubelogger`), dependencias: nginx-proxy-manager.
6. **Stirling-PDF** (`stirling-pdf`), dependencias: nginx-proxy-manager.
7. **Nextcloud** (`nextcloud`), dependencias: nginx-proxy-manager.
8. **Immich** (`immich`), dependencias: nginx-proxy-manager.
