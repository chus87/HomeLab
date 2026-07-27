# Manual de NidoOps 6

## 1. Qué es

Homelab Installer instala y mantiene aplicaciones Docker en un servidor doméstico Ubuntu. Puede utilizarse con un menú guiado sin conocimientos avanzados y también mediante comandos. El núcleo está escrito en Python; Bash se limita al lanzador, red, montaje NAS y hooks específicos.

## 2. Aplicaciones incluidas

Nginx Proxy Manager, Pi-hole, Home Assistant, OmniTools, LubeLogger, Stirling-PDF, Nextcloud e Immich. Puedes instalar cualquier combinación y las dependencias se seleccionan automáticamente.

## 3. Primera ejecución

```bash
unzip NidoOps-6.0.0.zip
cd NidoOps-6.0.0
chmod +x nidoops
./nidoops validate
./nidoops guided
```

Ejecuta como usuario normal. El programa pedirá `sudo` solo cuando una tarea del sistema lo requiera.

## 4. Flujo guiado

1. Diagnóstico previo.
2. IP fija.
3. Almacenamiento local o NAS.
4. Selección de aplicaciones.
5. Selección de versiones.
6. Dominios y certificados.
7. Revisión del plan.
8. Aplicación o reanudación.
9. Tareas automáticas.
10. Diagnóstico final.

## 5. Almacenamiento

Sin NAS, los datos se guardan en `~/dockers/<app>/data`. Con NAS, únicamente recursos adecuados como fotos o archivos de usuario se almacenan en red; bases de datos y configuración crítica permanecen en SSD. Las rutas quedan fijadas y no cambian automáticamente.

El NAS debe ser un montaje NFS/SMB real y contener `dockers/.homelab-nas`. Si desaparece, las aplicaciones dependientes se detienen y los backups se cancelan antes de crear carpetas locales por error.

## 6. Aplicaciones y versiones

```bash
nidoops apps list
nidoops apps enable immich nextcloud
nidoops apps disable omnitools
nidoops versions list
nidoops versions check
nidoops versions set immich recommended
```

Habilitar o deshabilitar solo cambia la selección deseada. Ejecuta después `nidoops plan` y `nidoops apply` para arrancar o detener los servicios. Deshabilitar conserva datos. Las imágenes descargadas se fijan por digest.

## 7. Plan e instalación

```bash
nidoops plan
nidoops --dry-run apply
nidoops apply
```

SQLite registra operación, fases y heartbeat. Una segunda ejecución no marca como fallida una instalación que continúa activa. La transacción es por aplicación: si un módulo anterior ya se confirmó y otro falla, la operación queda como parcialmente completada y el siguiente plan continúa desde el estado real.

## 8. Dominios

Las aplicaciones pueden configurarse como públicas, solo LAN o sin proxy. El instalador puede gestionar Pi-hole, DuckDNS, certificados y Nginx Proxy Manager. Los registros y Proxy Hosts manuales no se sobrescriben.

## 9. Seguridad de contenedores

Los servicios usan `no-new-privileges`, proceso init y límites configurables. Bases de datos y cachés permanecen en redes internas. Las excepciones no se activan automáticamente:

```bash
nidoops apps features home-assistant
nidoops apps feature home-assistant hardware-access enable
nidoops apps feature pihole dhcp enable
nidoops plan
nidoops apply
```

`hardware-access` habilita el modo privilegiado y D-Bus para Home Assistant. `dhcp` añade `NET_ADMIN` a Pi-hole. No actives estas funciones si no las necesitas.

## 10. Backups

```bash
nidoops backup
nidoops backup APP
```

El backend filesystem es simple, pero no cifra. Restic cifra y deduplica. Para crear el repositorio Restic por primera vez:

```bash
nidoops backup --init
```

No vuelvas a usar `--init` en los backups normales. El sistema registra el identificador del repositorio para detectar rutas equivocadas.

## 11. Restauración

```bash
nidoops restore APP ORIGEN --verify-only
nidoops restore APP ORIGEN
```

Se verifican checksums, archivos y rutas. Antes de modificar datos se crea un backup de seguridad. Si la aplicación no supera el healthcheck se intenta rollback. No se sustituyen automáticamente secretos, `.env` ni dominios.

## 12. Tareas automáticas

- Backups: martes y viernes a las 03:00.
- Ubuntu: domingo a las 04:00; crea backup previo, no ejecuta `autoremove` automáticamente y reinicia solo si Ubuntu lo requiere. Tras el arranque ejecuta un diagnóstico antes de cerrar el mantenimiento.
- NAS: vigilancia periódica.
- DuckDNS: actualización periódica cuando se configura.

## 13. Diagnóstico

```bash
nidoops doctor
nidoops --verbose doctor
```

Código 0: correcto. Código 2: avisos. Código 1: errores. El diagnóstico no inicializa Restic ni crea una carpeta de backup en un NAS ausente.

## 14. Credenciales

`/home/credenciales.txt` contiene URL y campos declarados por cada módulo. No incluye contraseñas internas de bases de datos ni tokens técnicos. Tras el primer acceso, guarda las credenciales en un gestor de contraseñas.

## 15. Runtime permanente

```bash
nidoops self install
nidoops self status
nidoops self verify
nidoops self rollback
```

Las versiones se conservan bajo `/opt/homelab-installer/releases`. Después de instalar y verificar el runtime puedes borrar la carpeta descargada.

## 16. Añadir aplicaciones

```bash
nidoops scaffold ID PLANTILLA
nidoops validate-app ID
nidoops test-app ID local
nidoops test-app ID hybrid
```

La aplicación vive en `apps/<id>/`. El módulo declara dependencias, almacenamiento, proxy, acceso, credenciales, backup, restauración y healthcheck; no se modifica el núcleo.

## 16. Carpetas importantes

```text
~/.config/homelab/config.json
~/.config/homelab/versions.lock.json
~/.config/homelab/secrets/
~/.local/state/homelab/state.db
~/.local/state/homelab/logs/
~/dockers/
/opt/homelab-installer/
```

## 17. Seguridad básica

Utiliza firewall, SSH con claves, 2FA, SAI y al menos una copia externa. No publiques `.env`, tokens, claves Restic, bases SQLite ni logs sin revisar.
