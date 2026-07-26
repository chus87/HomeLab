# Desarrollo

## Requisitos

Python 3.11+, Bash y las dependencias de `requirements-dev.lock`. Docker no es necesario para la mayoría de pruebas.

## Validación

```bash
make syntax
make test-unit
make test-coverage
make test-resilience
make test-modules
make validate
make supply-chain
make clean
```

La validación oficial comprueba sintaxis, esquemas, catálogo, documentación, limpieza del árbol, cobertura combinada de líneas y ramas mínima del 100 %, CLI limpia y simulación local/híbrida de todos los módulos. Consulta [Estrategia de pruebas](TESTING.md) para la matriz de inyección de fallos, Compose, systemd, NAS y restauración. ShellCheck, Ruff, Mypy y yamllint se ejecutan cuando están instalados; en CI se instalan antes de `make validate`.

## Arquitectura del código

- `src/homelab/`: núcleo Python.
- `src/homelab/command_registry.py`: fuente única del parser, categorías, ayuda, documentación y autocompletado; el menú conserva temporalmente un registro de invocaciones.
- `src/homelab/cli_parser.py`: parser generado desde el registro.
- `src/homelab/application.py` y `composition.py`: fachada y raíz de composición.
- `src/homelab/use_cases/`: peticiones y resultados tipados reutilizados por CLI y TUI.
- `src/homelab/prompts.py` y `presentation.py`: puertos de entrada y presentadores.
- `src/homelab/db/migrations/`: migraciones SQLite incrementales.
- `apps/`: módulos declarativos.
- `lib/`: API Bash estable para hooks y backup/restore.
- `system/`: tareas que justifican Bash y elevación.
- `tools/`: validación, scaffolding, publicación y restauración segura.

## Añadir aplicaciones

```bash
homelab scaffold paperless-ngx web-postgres-redis
homelab validate-app paperless-ngx
homelab test-app paperless-ngx local
homelab test-app paperless-ngx hybrid
```

Reglas: no añadir casos especiales al núcleo, no incluir secretos, mantener fallback local, no colocar bases de datos en red sin soporte oficial y declarar acceso/credenciales en `app.json`.

## Publicación

```bash
make package
```

Genera en `dist/` ZIP/TAR.GZ reproducibles, manifiesto, checksums, SBOM CycloneDX/SPDX y procedencia in-toto, y verifica ambos paquetes desde su contenido. La construcción no modifica la raíz del repositorio. Consulta [Cadena de suministro](SUPPLY-CHAIN.md).


## Higiene del repositorio

`tools/check_repository.py` rechaza cachés, bytecode, informes temporales y artefactos de release fuera de `dist/`. Ejecuta `make clean` antes de revisar o empaquetar cambios. Los informes puntuales de una ejecución deben publicarse como artefactos externos, no añadirse al árbol fuente.
