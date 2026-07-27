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

- Todos los servicios activos usan `init: true`, `no-new-privileges`, límite de memoria y límite de PIDs.
- Bases de datos y cachés no publican puertos y se conectan únicamente a redes Docker `internal: true` cuando no necesitan salida.
- Bind mounts con `create_host_path: false`.
- El panel administrativo de Nginx Proxy Manager escucha en la IP LAN configurada; si aún no existe, utiliza `127.0.0.1`.
- Home Assistant no es privilegiado por defecto. `hardware-access` añade `privileged: true` y D-Bus únicamente cuando el operador lo habilita.
- Pi-hole no recibe `NET_ADMIN` en uso DNS normal. La función `dhcp` la añade expresamente.
- Pi-hole y Nginx Proxy Manager solo modifican recursos registrados como gestionados.
- Las imágenes desplegadas se fijan por digest.

Las excepciones se gestionan con:

```bash
nidoops apps features home-assistant
nidoops apps feature home-assistant hardware-access enable
nidoops apps feature pihole dhcp enable
nidoops plan
nidoops apply
```

Desactivar una función también requiere `plan` y `apply`. El checksum operativo incluye estas funciones, por lo que el plan genera una acción `reconfigure`.

## Actualización del sistema

La tarea semanal:

1. adquiere el bloqueo de mantenimiento;
2. ejecuta un backup completo;
3. instala actualizaciones;
4. no ejecuta `autoremove` salvo `HOMELAB_SYSTEM_AUTOREMOVE=1`;
5. reinicia únicamente si existe `/var/run/reboot-required`;
6. conserva un marcador hasta que el diagnóstico posterior al arranque termina con código 0 o 2.

## Recomendaciones externas

Firewall IPv4/IPv6, SSH con claves, 2FA, SAI, actualizaciones revisadas y copia externa cifrada. No publiques `.env`, tokens, claves Restic, bases SQLite ni logs sin revisar.
