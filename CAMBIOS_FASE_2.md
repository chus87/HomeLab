# Cambios de la fase 2 — Pruebas y tolerancia a fallos

Fecha: 25 de julio de 2026  
Base acumulativa: `HomeLab-fase-1-integridad.zip`  
SHA-256 de la base: `522d2b326d50d1f460fe163273d5582db6b1816e91258737ab04887c122a6b85`

## Objetivo

Esta fase comprueba mediante pruebas automatizadas que las protecciones introducidas en la fase 1 funcionan cuando una operación falla en puntos concretos. También refuerza la redacción de secretos, la retención de backups filesystem y la generación de unidades systemd.

No incorpora nuevas aplicaciones ni aplica todavía el endurecimiento general de contenedores previsto para la fase 3.

## Cambios realizados

### 1. Matriz de inyección de fallos de `apply`

Se fuerza un fallo en trece límites independientes:

1. precheck;
2. `docker compose config`;
3. hook `configure`;
4. hook `pre_apply`;
5. hook `pre_install`;
6. descarga de imágenes;
7. creación del lock de imágenes;
8. despliegue;
9. healthcheck;
10. hook `post_install`;
11. hook `post_apply`;
12. commit de `versions.lock.json`;
13. commit de SQLite.

En todos los escenarios se comprueba que el rollback restaura o elimina correctamente:

- la fila de aplicación en SQLite;
- `config.json`;
- `versions.lock.json`;
- el secreto de la aplicación;
- el proyecto Compose;
- los directorios de almacenamiento creados durante la instalación.

Cuando el despliegue ya había comenzado también se comprueba que se ejecuta `docker compose down`.

### 2. Backup y restauración filesystem reales

Las pruebas ya no se limitan a dobles que devuelven un resultado predefinido. Se construyen payloads filesystem reales con:

- proyecto;
- datos persistentes;
- `manifest.json`;
- `SHA256SUMS`;
- registro de backup;
- safety backup previo a la restauración.

Se validan estos escenarios:

- creación y verificación correcta;
- detección de manipulación de datos;
- limpieza de directorios `.partial-*` tras un fallo;
- restauración correcta;
- modo `verify_only` sin modificar datos;
- fallo del hook de restauración y rollback correcto;
- fallo de healthcheck;
- fallo simultáneo de restauración y rollback.

### 3. Retención filesystem segura

`BackupManager._filesystem_retention()` deja de borrar cualquier directorio encontrado bajo la carpeta de backups.

Ahora solo considera gestionable una entrada que cumpla todos estos requisitos:

- nombre con formato de ID de backup;
- directorio real, no enlace simbólico;
- `manifest.json` regular;
- `SHA256SUMS` regular;
- `backup_id` del manifiesto igual al nombre del directorio;
- `created_at` válido.

La ordenación usa `created_at`, evitando que dos backups creados en el mismo segundo se ordenen por el sufijo aleatorio. Se admiten timestamps históricos sin zona horaria interpretándolos como UTC.

Directorios personales, enlaces simbólicos, entradas ambiguas o backups sin metadatos válidos quedan fuera de la eliminación automática.

### 4. Redacción de secretos

La redacción se aplica ahora a:

- formato dotenv;
- pares `clave=valor` y `clave: valor`;
- JSON;
- query strings;
- `api_key`, access tokens y refresh tokens;
- cabeceras `Authorization: Bearer`;
- cabeceras `Authorization: Basic`;
- mensajes de consola;
- logs JSONL;
- trazas de excepciones;
- errores HTTP;
- errores generados por comandos externos.

`CommandRunner.secret_values` ya no protege únicamente la representación del comando: también elimina esos valores de stdout o stderr cuando se incluyen en una excepción.

### 5. Errores HTTP

`HttpClient` redacta antes de construir una excepción:

- la URL;
- las query strings;
- el cuerpo de error;
- las excepciones generadas por HTTPX;
- la dirección usada en errores de JSON inválido.

La respuesta sigue limitada a los primeros 1.000 caracteres para no introducir cuerpos extensos en los diagnósticos.

### 6. Unidades systemd verificables

Las rutas utilizadas en `Environment=` y `ExecStart=` se citan explícitamente.

También se escapan los caracteres `%`, porque systemd los interpreta como especificadores. Se rechazan valores que contengan NUL o saltos de línea.

Las pruebas generan las nueve unidades y comprueban su sintaxis con `systemd-analyze verify`, incluyendo una ruta de configuración con espacios y `%`.

### 7. Contratos de Docker Compose

Se añadieron pruebas para los ocho módulos activos que comprueban:

- nombre estable del proyecto;
- estructura de servicios;
- imágenes válidas y sin `latest`;
- binds con `create_host_path: false`;
- variables declaradas por runtime, almacenamiento o hook `configure`;
- bases de datos con almacenamiento local y sin red.

La simulación de módulos continúa ejecutándose en modo local e híbrido. Cuando el comando `docker compose` está disponible, también ejecuta `docker compose config --quiet` sobre el fichero y entorno generados.

### 8. Cobertura y comandos de desarrollo

- El mínimo global sube del 45 % al 60 %.
- `tests/validate.sh` aplica el umbral durante la validación oficial.
- Se añade `make test-resilience`.
- Se añade `docs/TESTING.md` con la estrategia de pruebas y los límites de la simulación.
- El empaquetador excluye informes y cachés locales de cobertura (`.coverage`, `coverage.xml` y `htmlcov`).

## Pruebas añadidas

La batería Python pasa de 36 a 90 pruebas.

Nuevos grupos principales:

- 13 escenarios de fault injection de instalación;
- 7 escenarios de backup/restauración;
- 3 escenarios de retención;
- 9 comprobaciones de redacción y errores;
- 3 comprobaciones adicionales de NAS;
- validación de quoting y unidades systemd;
- 17 contratos Compose y almacenamiento de módulos.

## Archivos modificados o añadidos

### Núcleo

- `src/homelab/integrations/http.py`
- `src/homelab/logging.py`
- `src/homelab/operations/backup.py`
- `src/homelab/runner.py`
- `src/homelab/systemd.py`

### Pruebas y validación

- `tests/python/module_simulation.py`
- `tests/python/test_compose_contracts.py`
- `tests/python/test_phase2_resilience.py`
- `tests/validate.sh`
- `Makefile`
- `tools/build_release.py`

### Documentación

- `docs/TESTING.md`
- `docs/DEVELOPMENT.md`
- `README.md`
- `CONTRIBUTING.md`
- `CHANGELOG.md`
- `CAMBIOS_FASE_2.md`
- `VALIDACION_FASE_2.md`

Los manifiestos y checksums de release se regeneran durante el empaquetado.

## Compatibilidad

- No cambia el esquema de `config.json`.
- No cambia el esquema SQLite.
- No cambia el contrato de los módulos.
- No cambia el formato de backup.
- Los backups filesystem ya existentes siguen siendo restaurables.
- La versión interna permanece en 4.1.0; el nombre del ZIP externo identifica la fase acumulativa.
- La retención ignora de forma conservadora entradas antiguas que no puedan identificarse inequívocamente como backups gestionados. Esas entradas pueden revisarse o eliminarse manualmente después de verificarlas.
