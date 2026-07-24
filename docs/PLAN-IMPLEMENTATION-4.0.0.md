# Plan de implementación 4.0.0

La migración se ejecutó en cuatro fases:

1. Núcleo Python, configuración esquema 4, SQLite, catálogo, dependencias, versiones y plan.
2. Docker Compose, almacenamiento, hooks, healthchecks, backups, restauración, rollback y vigilancia del NAS.
3. GitHub, DuckDNS, Pi-hole, Nginx Proxy Manager, certificados y reconciliación de dominios.
4. Limpieza de Bash, runtime atómico, compatibilidad 3.1, documentación, pruebas y publicación reproducible.

Criterios principales:

- Compatibilidad del contrato de módulos v2/v1.
- Comandos de usuario conservados.
- Estado deseado separado de estado real.
- Secretos fuera de SQLite.
- Operaciones reanudables y rollback.
- Validación local/híbrida de todos los módulos.
