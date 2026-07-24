# Manual de Homelab Installer 4.1

## 1. Qué es

Homelab Installer instala y mantiene aplicaciones Docker en un servidor doméstico Ubuntu. Puede utilizarse con un menú guiado sin conocimientos avanzados y también mediante comandos. El núcleo está escrito en Python; Bash se limita al lanzador, red, montaje NAS y hooks específicos.

## 2. Aplicaciones incluidas

Nginx Proxy Manager, Pi-hole, Home Assistant, OmniTools, LubeLogger, Stirling-PDF, Nextcloud e Immich. Puedes instalar cualquier combinación y las dependencias se seleccionan automáticamente.

## 3. Primera ejecución

```bash
unzip homelab-installer-4.1.0.zip
cd homelab-installer-4.1.0
chmod +x homelab
./homelab validate
./homelab guided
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
homelab apps list
homelab apps enable immich nextcloud
homelab apps disable omnitools
homelab versions list
homelab versions check
homelab versions set immich recommended
```

Deshabilitar conserva datos. Las imágenes descargadas se fijan por digest.

## 7. Plan e instalación

```bash
homelab plan
homelab --dry-run apply
homelab apply
```

SQLite registra operación, fases y heartbeat. Una segunda ejecución no marca como fallida una instalación que continúa activa.

## 8. Dominios

Las aplicaciones pueden configurarse como públicas, solo LAN o sin proxy. El instalador puede gestionar Pi-hole, DuckDNS, certificados y Nginx Proxy Manager. Los registros y Proxy Hosts manuales no se sobrescriben.

## 9. Backups

```bash
homelab backup
homelab backup APP
```

El backend filesystem es simple, pero no cifra. Restic cifra y deduplica. Para crear el repositorio Restic por primera vez:

```bash
homelab backup --init
```

No vuelvas a usar `--init` en los backups normales. El sistema registra el identificador del repositorio para detectar rutas equivocadas.

## 10. Restauración

```bash
homelab restore APP ORIGEN --verify-only
homelab restore APP ORIGEN
```

Se verifican checksums, archivos y rutas. Antes de modificar datos se crea un backup de seguridad. Si la aplicación no supera el healthcheck se intenta rollback. No se sustituyen automáticamente secretos, `.env` ni dominios.

## 11. Tareas automáticas

- Backups: martes y viernes a las 03:00.
- Ubuntu: domingo a las 04:00, reinicio solo tras actualización correcta.
- NAS: vigilancia periódica.
- DuckDNS: actualización periódica cuando se configura.

## 12. Diagnóstico

```bash
homelab doctor
homelab --verbose doctor
```

Código 0: correcto. Código 2: avisos. Código 1: errores. El diagnóstico no inicializa Restic ni crea una carpeta de backup en un NAS ausente.

## 13. Credenciales

`/home/credenciales.txt` contiene URL y campos declarados por cada módulo. No incluye contraseñas internas de bases de datos ni tokens técnicos. Tras el primer acceso, guarda las credenciales en un gestor de contraseñas.

## 14. Runtime permanente

```bash
homelab self install
homelab self status
homelab self verify
homelab self rollback
```

Las versiones se conservan bajo `/opt/homelab-installer/releases`. Después de instalar y verificar el runtime puedes borrar la carpeta descargada.

## 15. Añadir aplicaciones

```bash
homelab scaffold ID PLANTILLA
homelab validate-app ID
homelab test-app ID local
homelab test-app ID hybrid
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
