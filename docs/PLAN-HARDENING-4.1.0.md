# Plan de endurecimiento 4.1.0

## Objetivo

Convertir 4.0 en una base segura para uso continuado sin cambiar la arquitectura ni el contrato de módulos.

## Bloques ejecutados

1. Seguridad de procesos: entorno mínimo, grupos, timeout y cancelación.
2. Estado: migraciones SQLite, lease, heartbeat y detección de operaciones realmente abandonadas.
3. Almacenamiento: validación del montaje real, sentinela, espacio, escritura y rutas fijadas.
4. Backups: Restic explícito, identidad de repositorio, checksums estrictos y retención.
5. Restauración: validación del origen, backup previo, healthcheck y rollback.
6. Modularidad: acceso y credenciales declarativos.
7. Mantenibilidad: parser separado, logs rotativos, limpieza y pruebas.
8. Publicación: documentación, PDF, paquetes reproducibles y validación limpia.
