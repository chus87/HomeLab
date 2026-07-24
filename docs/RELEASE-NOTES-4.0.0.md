# Homelab Installer 4.0.0

## Cambios principales

- Núcleo migrado de Bash a Python.
- Lanzador Bash mínimo y bootstrap automático.
- Estado transaccional SQLite.
- Plan tipado y dependencias topológicas.
- Digest exacto de imágenes.
- Backups filesystem/Restic.
- Restauración con backup previo y rollback.
- Integraciones HTTP estructuradas.
- Runtime versionado y rollback atómico.
- Migración automática desde 3.1.
- Nueva batería pytest y simulación de los ocho módulos.

## Compatibilidad

El contrato `app.json` esquema 2 y `versions.json` esquema 1 se mantiene. Los módulos 3.1 continúan siendo válidos.
