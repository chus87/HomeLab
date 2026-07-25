# Validación de la fase 5

Fecha: 25 de julio de 2026
Base: fase 4 acumulativa
Entorno principal: Linux x86_64, CPython 3.13.5

## Resultado general

La fase 5 supera las pruebas locales disponibles y produce releases reproducibles con inventario, checksums y procedencia verificables.

## Pruebas Python

```text
130 passed
Cobertura: 64,89 %
Umbral obligatorio: 60 %
```

La fase añade diez pruebas específicas de cadena de suministro. Todas las pruebas acumulativas de las fases anteriores continúan pasando.

## Simulaciones de módulos

Se han ejecutado correctamente las 16 combinaciones:

- ocho módulos activos;
- modo local;
- modo híbrido.

Módulos:

- Nginx Proxy Manager;
- Pi-hole;
- Home Assistant;
- OmniTools;
- LubeLogger;
- Stirling-PDF;
- Nextcloud;
- Immich.

## Locks

`tools/verify_dependency_lock.py` ha verificado:

```text
18 dependencias runtime
5 dependencias de desarrollo
0 dependencias sin hash
0 rangos no fijados
0 duplicados
```

Los hashes se obtuvieron de los metadatos oficiales de los artefactos PyPI y se limitaron a wheels para las versiones y arquitecturas soportadas.

## GitHub Actions

`tools/check_action_pins.py` ha comprobado cuatro workflows:

```text
validate.yml
codeql.yml
security.yml
release.yml
```

Todas las acciones externas utilizan SHA completo y comentario de versión.

Los cuatro YAML también se han analizado correctamente mediante PyYAML.

## SBOM

Generación repetida sin diferencias:

```text
CycloneDX 1.6: 37 componentes
SPDX 2.3: 38 paquetes, incluido el proyecto raíz
```

Ambos inventarios incluyen dependencias Python e imágenes Compose.

## Construcción reproducible

`tools/check_reproducible.py` ha construido dos veces la release y ha comparado:

```text
ZIP
checksum del ZIP
TAR.GZ
checksum del TAR.GZ
SBOM CycloneDX
checksum CycloneDX
SBOM SPDX
checksum SPDX
procedencia in-toto
```

Resultado: los nueve artefactos fueron idénticos byte a byte.

## Verificación desde extracción

Se verificaron de forma independiente:

- ZIP;
- TAR.GZ.

En ambos casos se comprobó:

- checksum externo;
- extracción segura;
- carpeta raíz única;
- manifiesto interno;
- SHA256SUMS;
- ausencia de contenido no inventariado;
- SBOM y versión;
- locks y Actions;
- sintaxis Bash/Python;
- catálogo y documentación;
- 130 pruebas con cobertura desde la extracción.

## CLI limpia

Se ejecutaron desde un perfil temporal vacío y sus salidas JSON se analizaron correctamente:

```text
homelab --json catalog
homelab --json plan --save ...
homelab --json operations list
```

## Otras comprobaciones correctas

- Sintaxis Bash.
- Compilación Python.
- JSON Schema y catálogo.
- Enlaces locales de documentación.
- Seguridad de extracción ZIP/TAR.
- Procedencia cuyos subjects coinciden con los artefactos.
- Checksums externos de ZIP, TAR.GZ y SBOM.

## Comprobaciones no ejecutables en este entorno

### Descarga real de wheels

Se intentó descargar el lock completo mediante `pip --require-hashes --only-binary=:all: --no-deps`.

- El índice interno del entorno no contenía las versiones fijadas.
- El acceso directo a PyPI falló por resolución DNS bloqueada.

Por ello no pudo completarse una instalación limpia descargando los 18 wheels. Los hashes y nombres fueron contrastados con los metadatos oficiales, y la CI realizará la instalación real en Python 3.11, 3.12 y 3.13.

### Análisis conectados

No se han ejecutado localmente porque necesitan GitHub o bases de vulnerabilidades externas:

- CodeQL;
- pip-audit;
- Trivy;
- Gitleaks sobre el historial Git completo;
- attestations OIDC;
- publicación de una release.

Los workflows quedan preparados y fijados por SHA para ejecutarlos en el repositorio.

### Herramientas locales ausentes

No estaban instalados:

- Ruff;
- Mypy;
- Yamllint;
- ShellCheck.

El YAML sí se validó mediante PyYAML y todos los scripts Bash mediante `bash -n`.

### Infraestructura no disponible

No había daemon Docker, NAS, Pi-hole, Nginx Proxy Manager, DuckDNS ni hardware de Home Assistant. Las pruebas de integración real siguen requiriendo un servidor dedicado.

## Recomendaciones antes de publicar

1. Subir esta fase a una rama y abrir una pull request.
2. Comprobar que los cuatro workflows terminan correctamente.
3. Revisar cualquier alerta de seguridad sin silenciarla automáticamente.
4. Crear un tag de prueba que coincida con `VERSION`.
5. Verificar las attestations de ZIP y TAR.GZ.
6. Instalar desde la release en una VM Ubuntu 24.04 limpia.
7. Probar al menos una máquina x86_64 y, si se soportará oficialmente, una aarch64.
