# Cambios de la fase 5: cadena de suministro y CI

Fecha: 25 de julio de 2026
Base: resultado acumulativo de la fase 4
Versión funcional conservada: 4.1.0

## Objetivo

Reducir resoluciones dinámicas, identificar todos los componentes publicados y preparar releases reproducibles, auditables y atestables sin modificar el comportamiento funcional del instalador.

## 1. Dependencias Python verificadas

Se han reemplazado los locks basados únicamente en versiones por locks con versiones exactas y hashes SHA-256.

### `requirements.lock`

- 18 paquetes runtime.
- Dependencias directas y transitivas completas.
- Wheels autorizados para CPython 3.11, 3.12 y 3.13.
- Cobertura de Linux x86_64 y aarch64 para los paquetes con extensiones nativas.
- Añadido `typing_extensions`, necesario para cerrar correctamente las transitivas en Python 3.11 y 3.12.

### `requirements-dev.lock`

- Incluye el lock runtime.
- Cinco dependencias exactas para pruebas.
- Pytest actualizado de 9.0.2 a 9.0.3.
- Declaradas explícitamente las transitivas `coverage`, `iniconfig` y `pluggy`.

El bootstrap y el runtime permanente instalan ahora con:

```text
--require-hashes
--only-binary=:all:
--no-deps
```

Esto impide que pip resuelva versiones, descargue distribuciones fuente o acepte un wheel no autorizado.

## 2. Validación automática de locks

Nuevo `tools/verify_dependency_lock.py`:

- rechaza rangos y dependencias sin `==`;
- rechaza paquetes sin hashes SHA-256;
- rechaza índices, enlaces y opciones no permitidas;
- detecta duplicados;
- comprueba que las dependencias directas de `pyproject.toml` estén en el lock runtime;
- comprueba que el lock de desarrollo incluya el runtime y todas las herramientas de prueba necesarias.

Las utilidades comunes se encuentran en `tools/supply_chain.py`.

## 3. GitHub Actions fijadas por SHA

Todas las acciones externas de los workflows están fijadas mediante un commit SHA completo de 40 caracteres. El comentario conserva la versión legible.

Nuevo `tools/check_action_pins.py`:

- permite acciones locales y contenedores explícitos;
- rechaza ramas, tags y referencias parciales;
- exige un comentario `# vX.Y.Z` junto al SHA.

## 4. CI separada por responsabilidad

### `.github/workflows/validate.yml`

- Ubuntu 24.04 fijo.
- Matriz Python 3.11, 3.12 y 3.13.
- Instalación desde los locks con hashes.
- Validación completa antes de construir.
- Publicación de todos los artefactos de release.

### `.github/workflows/codeql.yml`

- Análisis Python.
- Consultas `security-extended`.
- Ejecución en push, pull request y semanalmente.

### `.github/workflows/security.yml`

- `pip-audit` sobre los locks, con hashes y sin resolución.
- Gitleaks sobre el historial disponible.
- Trivy para vulnerabilidades, secretos y errores de configuración.
- Resultados Trivy en SARIF.

### `.github/workflows/release.yml`

- Se activa únicamente con tags `v*`.
- Rechaza tags que no coincidan exactamente con `VERSION`.
- Construye y valida la release.
- Genera attestations OIDC para ZIP y TAR.GZ.
- Publica ZIP, TAR.GZ, SBOM, checksums y procedencia.

## 5. SBOM deterministas

Nuevo `tools/generate_sbom.py` genera:

- `SBOM.cdx.json`, CycloneDX 1.6;
- `SBOM.spdx.json`, SPDX 2.3.

El inventario incluye:

- todas las dependencias Python runtime y de desarrollo;
- hashes y ámbito de cada dependencia;
- imágenes declaradas en los ocho módulos Compose;
- relaciones de dependencia con Homelab Installer.

Los identificadores, orden, timestamps y seriales se generan de manera determinista.

## 6. Manifiesto y verificación de release

`tools/verify_release.py` se ha ampliado para comprobar:

- checksum externo del archivo, cuando existe;
- extracción segura;
- una única carpeta raíz;
- correspondencia exacta entre el contenido real, `RELEASE-MANIFEST.json` y `SHA256SUMS.txt`;
- rutas, tamaños y checksums;
- ausencia de archivos no inventariados;
- validez básica y versión de ambos SBOM;
- locks y pins de Actions;
- validación rápida desde la propia extracción.

## 7. Procedencia in-toto/SLSA

Nuevo `tools/generate_provenance.py` genera un statement in-toto con predicado SLSA que relaciona:

- ZIP;
- TAR.GZ;
- SBOM CycloneDX;
- SBOM SPDX;
- hashes de los locks;
- versión y `SOURCE_DATE_EPOCH`;
- constructor utilizado.

`tools/verify_supply_chain.py` comprueba que todos los subjects de la procedencia coincidan con los artefactos reales.

## 8. Reproducibilidad automatizada

Nuevo `tools/check_reproducible.py`:

1. construye todos los artefactos;
2. registra sus SHA-256;
3. repite la construcción desde el mismo árbol;
4. exige que los nueve artefactos sean idénticos byte a byte.

El objetivo `make package` utiliza esta comprobación antes de verificar ZIP y TAR.GZ.

## 9. Renovate

`renovate.json` incluye ahora:

- Docker Compose;
- GitHub Actions;
- dependencias PEP 621;
- requirements de pip;
- pins por digest;
- agrupación de actualizaciones Python menores;
- revisión manual de todos los cambios;
- etiqueta específica para actualizaciones mayores.

Renovate puede proponer versiones, pero los hashes de los locks deben revisarse antes de fusionar.

## 10. Nuevos comandos de desarrollo

```bash
make verify-locks
make sbom
make supply-chain
make reproducible
make package
```

## 11. Pruebas añadidas

Nuevo `tests/python/test_phase5_supply_chain.py`, con diez pruebas para:

- formato y contenido de locks;
- rechazo de dependencias no fijadas o sin hashes;
- flags de instalación estricta;
- pins SHA de Actions;
- determinismo de los SBOM;
- cobertura de paquetes e imágenes;
- estructura SPDX;
- matriz CI;
- workflows de seguridad y release;
- objetivos Makefile.

La batería acumulativa pasa de 120 a 130 pruebas.

## 12. Documentación

Añadido `docs/SUPPLY-CHAIN.md` y actualizados:

- `README.md`;
- `SECURITY.md`;
- `CONTRIBUTING.md`;
- `CHANGELOG.md`;
- `docs/DEVELOPMENT.md`;
- `docs/TESTING.md`;
- `docs/RELEASE-CHECKLIST.md`.

## Compatibilidad

No se cambia el formato de configuración, SQLite, módulos o comandos de usuario. El cambio relevante es operativo: la instalación de dependencias necesita un wheel cuyo hash esté autorizado en el lock. Plataformas Python o arquitecturas nuevas deberán añadirse expresamente.
