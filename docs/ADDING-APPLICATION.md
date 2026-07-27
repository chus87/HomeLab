# Añadir una aplicación

## Objetivo

Añadir una aplicación no debe requerir cambios en `homelab`, `src/homelab/`, menús,
Pi-hole, Nginx Proxy Manager, backups o systemd. El núcleo descubre el módulo.

## 1. Elegir plantilla

| Plantilla | Uso |
|---|---|
| `web-simple` | Una imagen con interfaz web. |
| `web-postgres` | Aplicación web y PostgreSQL. |
| `web-postgres-redis` | Aplicación, PostgreSQL y Redis. |
| `host-network` | Aplicación que necesita red del host. |

## 2. Generar el borrador

```bash
nidoops scaffold paperless-ngx web-postgres-redis
```

Se crea:

```text
apps/paperless-ngx/
```

El módulo comienza como `draft`, por lo que no aparece en la instalación.

## 3. Investigar la fuente oficial

Documenta antes de programar:

- Compose oficial o guía de contenedor;
- imágenes y tags;
- puertos internos;
- variables obligatorias;
- persistencia;
- UID/GID;
- requisitos de red;
- procedimiento de backup;
- procedimiento de actualización;
- healthcheck;
- cabeceras o WebSockets del proxy.

Usa fuentes oficiales y conserva enlaces en el README del módulo.

## 4. Completar `app.json`

Define dependencias, capacidades, almacenamiento, puertos, proxy, DNS, backup,
restauración, salud y hooks. Sigue `MODULE-SPEC.md`.

## 5. Completar `versions.json`

Separa la versión recomendada de la infraestructura. Fija imágenes auxiliares
por etiqueta estable o digest. No uses `latest`.

## 6. Escribir el Compose

El Compose debe leer rutas y secretos desde `.env`. No debe crear directorios silenciosamente ni publicar bases de datos. Añade `init`, `no-new-privileges`, límites configurables de memoria/PIDs y redes internas para datastores.

No introduzcas `privileged`, `cap_add`, red del host, dispositivos o sockets del host sin declararlo en `app.json.security`. Cuando sea opcional, conserva un perfil base seguro y genera `compose.features.yaml` únicamente al activar la función.

## 7. Implementar `configure.sh`

Responsabilidades habituales:

1. Cargar `hook-api.sh`.
2. Obtener secretos persistentes con `hook_secret_get`.
3. Escribir `.env` de forma determinista.
4. Incluir versión, rutas, red, zona horaria y configuración.
5. No arrancar contenedores.

## 8. Implementar el backup

El hook debe producir una copia consistente. Ejemplos:

- `pg_dump` para PostgreSQL;
- `mariadb-dump` para MariaDB;
- modo mantenimiento de la aplicación;
- `rsync` o `tar` para datos;
- parada temporal cuando no existe otro mecanismo seguro.

Usa `trap` para recuperar el servicio incluso si la copia falla.

## 9. Implementar restauración y salud

Toda aplicación con datos persistentes debe valorar un hook `restore.sh`. El hook
utiliza las rutas actuales de `.env`, no credenciales del backup. Añade también
un healthcheck de aplicación cuando `running` no demuestre que el servicio está
preparado.

Prueba mínima:

```bash
nidoops backup APP
nidoops restore APP BACKUP --verify-only
nidoops restore APP BACKUP
nidoops doctor
```

## 10. Proxy y DNS

Declara destino y prefijo. El núcleo crea las entradas; no implementes llamadas
directas a las APIs.

Coloca ajustes avanzados de Nginx en:

```text
nginx-advanced.conf
```

## 11. Validar

```bash
nidoops validate-app paperless-ngx
nidoops test-app paperless-ngx local
nidoops test-app paperless-ngx hybrid
```

El modo híbrido debe mantener local cualquier recurso que prohíba red.

## 12. Documentar

El README del módulo debe incluir:

- descripción y fuente oficial;
- primer acceso;
- almacenamiento;
- puertos;
- backup;
- actualización;
- limitaciones;
- restauración.

Regenera el catálogo:

```bash
nidoops docs
```

## 13. Activar

Cambia:

```json
"status": "draft"
```

por:

```json
"status": "active"
```

solo después de una prueba real.

## 14. Validación completa

```bash
make validate
```

## 15. Pull request

Incluye:

- módulo completo;
- documentación;
- pruebas realizadas;
- versión recomendada;
- evidencia de instalación local;
- evidencia de backup y actualización;
- riesgos o funciones pendientes.
