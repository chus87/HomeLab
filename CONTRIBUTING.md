# Contribuir

El objetivo es mantener un núcleo genérico. Una aplicación nueva debe añadirse únicamente en `apps/<id>/`.

## Flujo para una aplicación

1. Leer `docs/MODULE-SPEC.md` y `docs/ADDING-APPLICATION.md`.
2. Ejecutar `homelab scaffold ID PLANTILLA`.
3. Completar descriptor, versiones, Compose, hooks y README.
4. Declarar dependencias y almacenamiento local/NAS.
5. Implementar healthcheck, backup y restore cuando se anuncien.
6. Ejecutar:

```bash
homelab validate-app ID
homelab test-app ID local
homelab test-app ID hybrid
make validate
```

## Reglas del núcleo

- Python tipado para estado, planificación, APIs y operaciones.
- Bash solo para lanzador, bootstrap, sistema y hooks justificados.
- Escrituras atómicas y estado SQLite transaccional.
- Comandos externos como listas de argumentos.
- Secretos fuera de logs, SQLite y argumentos de procesos.
- No usar `source` con `.env`.
- No usar `latest` en módulos activos.
- No publicar puertos de bases de datos.
- No usar `0777` salvo opción explícita.
- Todo cambio incompatible necesita migración y versión mayor.

## Pruebas

```bash
make syntax
make test-unit
make test-coverage
make test-resilience
make test-modules
make validate
make supply-chain
make package
```

La cobertura mínima global es del 60 %. Consulta `docs/TESTING.md` para la matriz de fallos y los niveles de validación.

Antes de activar un módulo, pruébalo realmente en local y, cuando proceda, NFS/SMB, actualización, backup, restauración y pérdida temporal del NAS.

## Dependencias y workflows

No edites una versión Python sin actualizar los hashes de todos los wheels soportados. No uses acciones GitHub por etiqueta o rama: fija el SHA completo y deja la versión en un comentario. Todo cambio de imágenes o dependencias debe regenerar los SBOM.
