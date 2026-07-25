# Cadena de suministro y releases verificables

Homelab Installer reduce la dependencia de resoluciones dinámicas durante la instalación y deja inventario suficiente para auditar cada release.

## Dependencias Python

`requirements.lock` y `requirements-dev.lock` contienen versiones exactas y hashes SHA-256 de los wheels permitidos. El lock runtime cubre CPython 3.11, 3.12 y 3.13 sobre Linux x86_64 y aarch64.

El bootstrap y el runtime permanente instalan mediante:

```bash
python -m pip install \
  --require-hashes \
  --only-binary=:all: \
  --no-deps \
  -r requirements.lock
```

Esto impide:

- resolver versiones no declaradas;
- descargar distribuciones fuente durante la instalación;
- aceptar un artefacto cuyo hash no esté autorizado;
- incorporar transitivas nuevas de forma implícita.

Comprueba los locks con:

```bash
make verify-locks
```

Cuando se actualice una dependencia deben revisarse sus transitivas y regenerarse los hashes oficiales de todos los wheels soportados. Renovate puede proponer la versión, pero no debe fusionarse una actualización hasta que el lock completo y sus hashes estén revisados.

## GitHub Actions

Todas las acciones externas se fijan mediante un SHA completo de 40 caracteres. El comentario conserva la versión legible:

```yaml
uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6.1.0
```

`tools/check_action_pins.py` rechaza referencias como `@main`, `@master` o `@v4`.

## SBOM

Cada release contiene:

- `SBOM.cdx.json`: CycloneDX 1.6;
- `SBOM.spdx.json`: SPDX 2.3.

Los inventarios incluyen:

- dependencias Python runtime y de desarrollo;
- hashes permitidos;
- ámbito de cada dependencia;
- imágenes declaradas por los módulos Compose;
- relación de dependencia con Homelab Installer.

Los SBOM se generan de forma determinista en `dist/`:

```bash
make sbom
```

La construcción copia el árbol fuente a un directorio temporal, añade allí los SBOM y los manifiestos internos y crea los archivos finales. Ningún artefacto generado se escribe en la raíz del repositorio.

## Manifiesto y checksums

Cada archivo dentro de la release, salvo los propios manifiestos, aparece en:

- `RELEASE-MANIFEST.json`, con ruta, tamaño, modo y SHA-256;
- `SHA256SUMS.txt`, con el checksum de contenido.

Fuera del paquete se publican checksums para ZIP, TAR.GZ y ambos SBOM. `verify_release.py` comprueba:

- checksum externo, cuando está presente;
- extracción segura sin traversal ni enlaces;
- carpeta raíz única;
- correspondencia exacta entre contenido, manifiesto y sumas;
- SBOM y versión;
- locks y acciones;
- validación rápida desde la extracción.

## Procedencia

`make package` genera un statement in-toto con predicado SLSA en:

```text
dist/homelab-installer-VERSION.provenance.json
```

La procedencia relaciona los artefactos publicados con sus SHA-256, la versión, `SOURCE_DATE_EPOCH`, el constructor y los hashes de los locks.

En releases creadas desde un tag, GitHub Actions añade además attestations firmadas mediante identidad OIDC para ZIP y TAR.GZ.

## CI de seguridad

Los workflows separados comprueban:

- Python 3.11, 3.12 y 3.13 sobre Ubuntu 24.04;
- CodeQL con consultas ampliadas;
- `pip-audit` sobre locks con hashes y sin resolución;
- Gitleaks sobre el historial disponible;
- Trivy para vulnerabilidades, secretos y configuraciones;
- construcción reproducible y publicación desde tags `vX.Y.Z`.

Las acciones tienen permisos mínimos por workflow. La publicación exige que el tag coincida exactamente con `VERSION`.

## Verificación local

```bash
make supply-chain
make package
python3 tools/verify_supply_chain.py
```

Para comprobar reproducibilidad, construye dos veces con el mismo árbol y `SOURCE_DATE_EPOCH`, mueve los artefactos de la primera construcción y compara sus SHA-256.

## Límites

Los hashes garantizan la identidad de los artefactos autorizados, no que su contenido sea seguro. Los SBOM describen lo declarado por el proyecto, pero no sustituyen un análisis de imágenes descargadas ni una inspección del sistema desplegado. Las attestations de GitHub solo existen para releases construidas por el workflow de tags.
