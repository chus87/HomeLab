# Changelog

## 4.1.0 - 2026-07-24

- Impide crear backups en la carpeta local subyacente cuando el NAS está desmontado.
- Restic requiere inicialización explícita mediante `homelab backup --init` y registra la identidad del repositorio.
- Los hooks usan un entorno mínimo y los procesos externos se cancelan por grupo completo.
- SQLite incorpora migraciones, propietario, heartbeat y lease de cada operación.
- Restauraciones protegidas frente a traversal, enlaces, archivos especiales y rutas no declaradas.
- Credenciales y URL de acceso pasan a declararse en cada módulo.
- Logs JSONL con rotación, compresión por el sistema y permisos 0600.
- Recarga coherente de configuración para backups y restauración.
- CLI separa el constructor del parser y elimina código muerto.
- Corregida la validación de CLI limpia desde una extracción nueva.
- Ampliada la batería a 26 pruebas unitarias y 16 simulaciones de módulos.
- Manual y documentación actualizados.

## 4.0.0 - 2026-07-24

- Núcleo Python transaccional.
- SQLite para estado e historial.
- Migración automática de configuración/estado 3.1.
- Lanzador Bash mínimo.
- Operaciones Docker, backup, restore, rollback y NAS watch en Python.
- Integraciones GitHub, DuckDNS, Pi-hole y NPM en Python.
- Runtime versionado con rollback.
- Pruebas pytest y simulación local/híbrida de ocho módulos.
- Documentación completa actualizada.

## 3.1.0

- Endurecimiento del núcleo Bash, Restic, restauración, digest y runtime versionado.
