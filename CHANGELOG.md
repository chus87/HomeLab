# Changelog

## Fase 5 de cadena de suministro y CI - 2026-07-25

- Locks Python con versiones exactas y hashes SHA-256 para wheels de CPython 3.11-3.13 en x86_64/aarch64.
- Bootstrap y runtime usan `--require-hashes`, `--only-binary=:all:` y `--no-deps`.
- Añadida la dependencia transitiva `typing_extensions` y actualizado pytest a 9.0.3.
- GitHub Actions fijadas por SHA completo y matriz de validación para Python 3.11, 3.12 y 3.13 sobre Ubuntu 24.04.
- Workflows independientes para CodeQL, pip-audit, Gitleaks y Trivy.
- SBOM deterministas CycloneDX 1.6 y SPDX 2.3 con dependencias Python e imágenes Compose.
- Manifiesto y checksums verificados contra el contenido exacto de cada release.
- Procedencia local in-toto/SLSA y attestations OIDC para releases publicadas desde tags.
- Renovate ampliado a Python, acciones y Compose, con pins por digest y revisión manual.
- Añadidos validadores y pruebas de regresión específicas de cadena de suministro.

## Fase 4 de arquitectura y operaciones - 2026-07-25

- `cli.py` se reduce a un punto de entrada de 138 líneas; comandos y runtime pasan a módulos separados.
- `Runtime.reload()` reemplaza conjuntamente todos los servicios dependientes de configuración mediante una instantánea inmutable.
- Añadidos modelos tipados para configuración, planes, operaciones y pasos, además de puertos `Protocol`.
- Los planes incluyen ID, hashes de precondiciones y checksum de entrada por aplicación.
- Nuevos comandos `plan --save`, `apply --plan`, `apply --resume` y `operations list/show/resume/rollback`.
- SQLite schema 3 persiste planes, precondiciones y relaciones entre intentos.
- La reanudación omite commits confirmados y rechaza cambios en aplicaciones pendientes.
- Rollback histórico seguro para start/stop y upgrades/downgrades con backup; instalaciones y reconfiguraciones se rechazan.
- Añadido schema JSON de planes, documentación operativa y pruebas de regresión de arquitectura.
- El rollback histórico reconstruye los servicios tras cada cambio de configuración y restaura la intención anterior si el intento falla.
- El ejecutor de comandos verifica y termina el grupo de procesos completo aunque el líder ya haya salido.
- La batería acumulativa alcanza 120 pruebas y un 64,89 % de cobertura.

## Fase 3 de seguridad operativa - 2026-07-25

- Política común de Compose: `init`, `no-new-privileges`, límites de memoria y PIDs configurables.
- Redes internas para PostgreSQL, MariaDB, Redis/Valkey y otros servicios auxiliares sin necesidad de salida directa.
- El panel administrativo de Nginx Proxy Manager escucha por defecto en la IP LAN configurada o en `127.0.0.1`, nunca en todas las interfaces.
- Home Assistant elimina `privileged` y el montaje D-Bus del perfil base; la función opcional `hardware-access` los habilita expresamente.
- Pi-hole elimina `NET_ADMIN` del perfil DNS normal; la función opcional `dhcp` lo añade cuando se solicita.
- Nuevos comandos `homelab apps features APP` y `homelab apps feature APP FEATURE enable|disable`.
- El checksum de despliegue incorpora las funciones opcionales y fuerza `reconfigure` cuando cambian.
- La actualización semanal crea backup previo, evita `autoremove` salvo opt-in, reinicia solo cuando Ubuntu lo requiere y valida el servidor después del arranque.
- Añadidas pruebas de contratos de seguridad, overlays Compose, actualización del sistema y detección de cambios de funciones.

## Fase 2 de pruebas y tolerancia a fallos - 2026-07-25

- Añadida una matriz de fault injection en trece puntos del flujo `apply`.
- Backups y restauraciones filesystem se prueban con payloads reales, checksums, safety backup y rollback.
- La retención filesystem solo elimina backups gestionados y usa `created_at`, no el sufijo aleatorio del ID.
- Redacción de secretos ampliada a consola, JSONL, excepciones, Authorization, query strings, HTTP y errores de comandos.
- Los valores indicados mediante `secret_values` se eliminan también de stderr/stdout incluidos en excepciones.
- Las unidades systemd citan rutas y escapan especificadores `%`; se validan con `systemd-analyze verify`.
- Añadidos contratos automatizados para Compose y validación opcional mediante `docker compose config`.
- La cobertura mínima sube del 45 % al 60 %.
- La batería Python pasa de 36 a 90 pruebas.

## Fase 1 de integridad - 2026-07-25

- `apps enable` y `apps disable` modifican únicamente el estado deseado; SQLite cambia después de arrancar o detener Docker correctamente.
- El rollback por aplicación restaura configuración, lock de versiones, fila SQLite, secretos y ficheros gestionados.
- Las instalaciones nuevas fallidas limpian almacenamiento y proyectos creados por la operación.
- Los planes con cambios anteriores ya confirmados se registran como `partially_succeeded` y pueden continuarse regenerando el plan.
- La configuración de dominios incorpora backup previo, journal compensatorio para Pi-hole/NPM, restauración de estado y documentación.
- Las rutas privilegiadas del runtime dejan de aceptar variables de entorno y se validan antes de borrar o cambiar releases.
- Docker selecciona el digest correspondiente al repositorio solicitado.
- Restic rechaza snapshots con varios manifiestos ambiguos.
- Añadidas diez pruebas de regresión de integridad; la batería Python pasa de 26 a 36 pruebas.

## 4.1.0 - 2026-07-24

- Impide crear backups en la carpeta local subyacente cuando el NAS está desmontado.
- Restic requiere inicialización explícita mediante `homelab backup --init` y registra la identidad del repositorio.
- Los hooks usan un entorno mínimo y los procesos externos se cancelan por grupo completo.
- SQLite incorpora migraciones, propietario, heartbeat y lease de cada operación.
- Restauraciones protegidas frente a traversal, enlaces, archivos especiales y rutas no declaradas.
- Credenciales y URL de acceso pasan a declararse en cada módulo.
- Logs JSONL con rotación, compresión por el sistema y permisos 0600.
- Recarga coherente de configuración para backups y restauración.
- CLI separa el constructor del parser y elimina código muerto.
- Corregida la validación de CLI limpia desde una extracción nueva.
- Ampliada la batería a 26 pruebas unitarias y 16 simulaciones de módulos.
- Manual y documentación actualizados.

## 4.0.0 - 2026-07-24

- Núcleo Python transaccional.
- SQLite para estado e historial.
- Migración automática de configuración/estado 3.1.
- Lanzador Bash mínimo.
- Operaciones Docker, backup, restore, rollback y NAS watch en Python.
- Integraciones GitHub, DuckDNS, Pi-hole y NPM en Python.
- Runtime versionado con rollback.
- Pruebas pytest y simulación local/híbrida de ocho módulos.
- Documentación completa actualizada.

## 3.1.0

- Endurecimiento del núcleo Bash, Restic, restauración, digest y runtime versionado.
