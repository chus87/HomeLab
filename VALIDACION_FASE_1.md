# Validación de la fase 1

Fecha: 25 de julio de 2026  
Entorno de validación: Linux, Python 3.13.5

## Base utilizada

Se verificó el paquete `homelab-installer-4.1.0.zip` antes de extraerlo.

```text
b49b7cea718cf6b41097021b1c596a6cb6d32cc2cc828266e8dcfce5d2803158
```

El checksum calculado coincidió con el fichero `.sha256` suministrado.

## Validación completa del proyecto

Comando:

```bash
./tests/validate.sh all
```

Resultado: correcto.

Incluyó:

- sintaxis Bash mediante `bash -n`;
- compilación y validación Python;
- validación de esquemas y catálogo;
- catálogo válido con ocho aplicaciones activas y ningún borrador;
- comprobación de enlaces locales de documentación;
- batería completa de pruebas Python;
- simulación local e híbrida de cada módulo;
- ejecución limpia de catálogo y plan mediante CLI.

## Pruebas Python

Resultado final:

```text
36 passed
```

La base original ejecutaba 26 pruebas. Esta fase incorpora diez pruebas de regresión nuevas.

## Simulaciones de módulos

Se completaron correctamente 16 simulaciones:

| Aplicación | Local | Híbrido |
|---|---:|---:|
| Nginx Proxy Manager | Correcto | Correcto |
| Pi-hole | Correcto | Correcto |
| Home Assistant | Correcto | Correcto |
| OmniTools | Correcto | Correcto |
| LubeLogger | Correcto | Correcto |
| Stirling-PDF | Correcto | Correcto |
| Nextcloud | Correcto | Correcto |
| Immich | Correcto | Correcto |

## Cobertura

Comando:

```bash
PYTHONPATH=src python3 -m pytest \
  --cov=src/homelab \
  --cov-report=term \
  --cov-fail-under=45 \
  -q tests/python
```

Resultado:

```text
36 passed
Cobertura total: 57,69 %
Umbral exigido: 45 %
```

Cobertura de las áreas principales modificadas:

- `operations/apply.py`: 70 %;
- `operations/domains.py`: 67 %;
- `db/store.py`: 75 %;
- `services/docker.py`: 48 %;
- `versions.py`: 68 %.

## Comprobaciones adicionales

Ejecutadas correctamente:

```bash
python3 -m compileall -q src tools tests/python
git diff --check
```

La release final también se valida mediante:

```bash
python3 tools/verify_release.py dist/homelab-installer-4.1.0.zip
```

Esta comprobación extrae el paquete en un directorio temporal, rechaza rutas y enlaces inseguros, verifica todos los checksums internos y vuelve a ejecutar la validación rápida desde una extracción limpia.

## Herramientas no disponibles en el entorno

No se pudieron ejecutar de forma independiente:

- Ruff;
- Mypy;
- Yamllint;
- ShellCheck.

No estaban instaladas y el índice de paquetes del entorno devolvió un error HTTP 503 en los intentos de instalación. La sintaxis Bash, la compilación Python, los esquemas, el catálogo, las pruebas, la documentación y las simulaciones sí se validaron mediante las herramientas incluidas en el repositorio.

## Pruebas que requieren infraestructura real

No se realizaron despliegues reales contra:

- un daemon Docker con los ocho servicios;
- un NAS NFS/SMB;
- una instancia real de Pi-hole;
- una instancia real de Nginx Proxy Manager;
- DuckDNS y emisión real de certificados;
- systemd y reinicios del servidor.

Las integraciones modificadas se comprobaron mediante dobles controlados y pruebas de regresión, pero deben validarse de nuevo en el servidor definitivo antes de considerar la fase desplegada en producción.

## Resultado

La fase 1 supera todas las validaciones ejecutables en este entorno. No se detectaron fallos en la batería final ni diferencias con espacios o conflictos de parche.
