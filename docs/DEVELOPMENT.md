# Desarrollo

## Requisitos

Python 3.11+, Bash y las dependencias de `requirements-dev.lock`. Docker no es necesario para la mayoría de pruebas.

## Validación

```bash
make syntax
make test-unit
make test-modules
make validate
```

La validación oficial comprueba sintaxis, esquemas, catálogo, documentación, pruebas Python, CLI limpia y simulación local/híbrida de todos los módulos. ShellCheck, Ruff, Mypy y yamllint se ejecutan cuando están instalados; en CI deben instalarse antes de `make validate`.

## Arquitectura del código

- `src/homelab/`: núcleo Python.
- `src/homelab/cli_parser.py`: definición de argumentos.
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

Genera ZIP/TAR.GZ reproducibles, manifiesto y SHA-256, y verifica ambos paquetes desde su contenido.
