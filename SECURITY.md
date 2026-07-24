# Política de seguridad

No publiques tokens, contraseñas, `.env`, claves Restic ni logs sin revisar.

## Controles

- Núcleo ejecutado como usuario normal.
- Elevación limitada a tareas del sistema.
- Estado SQLite y configuración atómica.
- Secretos con permisos restrictivos y fuera de SQLite.
- Parser `.env` sin ejecución de shell.
- Rutas confinadas a raíces gestionadas.
- Bloqueos de mantenimiento y aplicación.
- Imágenes fijadas por digest.
- Backup previo a actualización/restauración y rollback.
- Recursos manuales de Pi-hole/NPM preservados.
- Runtime versionado con rollback.

## Responsabilidad del operador

Mantén firewall IPv4/IPv6, SSH con claves, 2FA, SAI y una copia externa cifrada. No expongas Pi-hole ni el puerto 81 a Internet.

Los hooks se ejecutan con un entorno mínimo y los procesos externos se cancelan por grupo. Los backups verifican el montaje real y Restic nunca se inicializa de forma implícita.
