# Seguridad

## Ejecución

- El núcleo se ejecuta como usuario normal.
- `sudo` se limita a operaciones del sistema.
- Los comandos externos se ejecutan como listas de argumentos, no cadenas de shell.
- Cada proceso externo se inicia en un grupo propio; timeout o cancelación terminan también sus hijos.

## Hooks

Los hooks no heredan el entorno completo del usuario. Reciben únicamente `PATH`, `HOME`, locale y las variables `HOMELAB_*`, `APP_*` y `STORAGE_*` documentadas. Esto evita filtrar tokens, agentes SSH o credenciales de la sesión.

## Secretos

- Los `.env` se analizan sin `source`.
- Los secretos no se guardan en SQLite ni aparecen en logs.
- Directorios de secretos: `700`; ficheros: `600`.
- `/home/credenciales.txt` contiene únicamente campos declarados por cada módulo.
- La contraseña de Restic debe conservarse también fuera del servidor.

## Backups y restauración

- Se verifica el montaje real antes de escribir en NAS.
- Restic no se inicializa de forma implícita.
- Los backups se verifican por SHA-256.
- La restauración rechaza traversal, enlaces y archivos especiales.
- Antes de restaurar se crea una copia de seguridad y existe rollback.

## Docker y red

- Bases de datos sin puertos públicos.
- Bind mounts con `create_host_path: false`.
- Pi-hole y Nginx Proxy Manager solo modifican recursos registrados como gestionados.
- Las imágenes desplegadas se fijan por digest.

## Recomendaciones externas

Firewall IPv4/IPv6, SSH con claves, 2FA, SAI, actualizaciones revisadas y copia externa cifrada. No publiques `.env`, tokens, claves Restic, bases SQLite ni logs sin revisar.
