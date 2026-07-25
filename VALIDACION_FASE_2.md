# Validación de la fase 2

Fecha: 25 de julio de 2026  
Entorno de validación: Linux, Python 3.13.5

## Base utilizada

La fase parte del paquete acumulativo de la fase 1:

```text
522d2b326d50d1f460fe163273d5582db6b1816e91258737ab04887c122a6b85  HomeLab-fase-1-integridad.zip
```

El checksum fue recalculado antes de extraer el repositorio y coincidió con el entregado.

## Validación completa

Comando:

```bash
./tests/validate.sh all
```

Resultado: correcto.

Incluyó:

- sintaxis de todos los scripts Bash;
- compilación Python;
- esquemas JSON;
- catálogo declarativo;
- enlaces locales de documentación;
- pruebas Python con cobertura obligatoria;
- 16 simulaciones de módulos;
- ejecución limpia de `catalog` y `plan`.

## Pruebas Python

Resultado:

```text
90 passed
```

La fase 1 contenía 36 pruebas. La fase 2 añade 54 casos, incluidos los parametrizados de Compose y fault injection.

## Pruebas de resiliencia acumulativas

Comando:

```bash
make test-resilience
```

Resultado:

```text
47 passed
```

Incluye las diez regresiones de la fase 1 y las pruebas de integridad y tolerancia a fallos de la fase 2.

## Cobertura

Resultado final:

```text
Cobertura total: 62,15 %
Umbral obligatorio: 60 %
```

Cobertura destacada:

- `operations/apply.py`: 70 %;
- `operations/backup.py`: 63 %;
- `operations/restore.py`: 96 %;
- `operations/domains.py`: 67 %;
- `storage.py`: 68 %;
- `runner.py`: 78 %;
- `logging.py`: 87 %;
- `systemd.py`: 85 %;
- `integrations/http.py`: 61 %.

## Simulaciones de módulos

Se completaron correctamente las 16 combinaciones:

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

El entorno no dispone del binario `docker`; por tanto, se ejecutó el renderizado y análisis YAML incluido en la simulación, pero no la validación opcional con `docker compose config`.

## systemd

`systemd-analyze` está disponible. Las pruebas generaron las nueve unidades y las pasaron por `systemd-analyze verify`.

También se validaron rutas de configuración con:

- espacios;
- caracteres `%`;
- quoting de `Environment=`;
- quoting de argumentos de `ExecStart=`.

## Backup y restauración

Las pruebas utilizaron directorios y ficheros reales en un entorno temporal. Se comprobaron:

- creación del payload;
- manifiesto;
- checksums;
- manipulación posterior;
- safety backup;
- restore;
- rollback;
- limpieza de parciales;
- retención segura.

No se utilizó una base de datos real de Nextcloud, Immich o Nginx Proxy Manager. Los hooks reales de esos módulos siguen necesitando una prueba de integración con sus contenedores.

## Herramientas de lint no disponibles

No estaban instalados:

- ShellCheck;
- Ruff;
- Mypy;
- Yamllint.

Se intentó instalar las herramientas Python, pero el índice interno no ofreció la distribución solicitada. `make lint` ejecutó las validaciones disponibles y mostró los avisos correspondientes.

El empaquetado final también se inspeccionó para confirmar que no contiene `.coverage`, `coverage.xml`, `htmlcov`, cachés de Pytest ni bytecode Python.
El generador de releases se ejecutó dos veces sobre el mismo árbol limpio y produjo un ZIP con SHA-256 idéntico en ambas ejecuciones.

Sí se ejecutaron correctamente:

- `bash -n`;
- `compileall`;
- validación de schemas y catálogo;
- comprobación de documentación;
- Pytest;
- pytest-cov;
- `systemd-analyze verify`.

## Infraestructura no disponible

No se realizaron pruebas contra:

- daemon Docker;
- contenedores reales de los ocho módulos;
- NAS NFS/SMB real;
- Pi-hole real;
- Nginx Proxy Manager real;
- DuckDNS;
- emisión de certificados;
- reinicio completo del servidor;
- actualización real entre versiones de aplicaciones.

Estas pruebas continúan siendo necesarias antes de desplegar la fase en el servidor definitivo.

## Resultado

La fase 2 supera la validación completa disponible en el entorno, eleva el umbral de cobertura y demuestra mediante fault injection que una instalación nueva vuelve al estado inicial en los trece límites comprobados.
