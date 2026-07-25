# Homelab Installer 4.1

Instalador modular para desplegar y mantener aplicaciones domésticas con Docker Compose en Ubuntu Server.

La versión 4 utiliza un **núcleo Python transaccional**, un lanzador Bash mínimo y módulos declarativos independientes. Puede trabajar con almacenamiento local o con NAS NFS/SMB, crear dominios locales, Proxy Hosts, certificados, backups y tareas programadas.

## Aplicaciones incluidas

- Nginx Proxy Manager
- Pi-hole
- Home Assistant
- OmniTools
- LubeLogger
- Stirling-PDF
- Nextcloud
- Immich

Las aplicaciones se seleccionan individualmente. Añadir una nueva aplicación consiste en crear `apps/<id>/`; el núcleo no contiene casos especiales para el catálogo.

## Inicio rápido

```bash
unzip homelab-installer-4.1.0.zip
cd homelab-installer-4.1.0
chmod +x homelab
./homelab validate
./homelab guided
```

Ejecuta `homelab` como usuario normal, sin `sudo`.

## Características

- Menú guiado y CLI no interactiva.
- Selección de aplicaciones y dependencias automáticas.
- Versiones recomendadas, últimas versiones y lock por digest.
- Estado operativo SQLite con WAL, migraciones, leases, historial, reanudación y rollback controlado.
- Plan previo, planes persistentes con precondiciones y modo `--dry-run`.
- Almacenamiento local cuando no existe NAS.
- Almacenamiento híbrido manteniendo bases de datos en SSD.
- Hooks Bash aislados del entorno del usuario y compatibles con los módulos anteriores.
- Backups filesystem o Restic cifrado y deduplicado, con verificación estricta del NAS.
- Restauración con backup previo, validación de archivos y rollback.
- Pi-hole, DuckDNS, certificados y Nginx Proxy Manager.
- Vigilancia del NAS y arranque ordenado.
- Runtime versionado en `/opt/homelab-installer/releases/`.
- Dependencias con hashes, acciones fijadas por SHA, SBOM CycloneDX/SPDX y procedencia verificable.
- Migración automática desde Homelab Installer 3.1.

## Comandos principales

```bash
homelab menu
homelab guided
homelab catalog
homelab apps list
homelab apps enable immich nextcloud
homelab versions check
homelab storage
homelab domains --configure
homelab plan --save ~/homelab-plan.json
homelab apply --plan ~/homelab-plan.json
homelab operations list
homelab backup
homelab restore APP ORIGEN
homelab doctor
homelab timers
homelab self install
```

## Estructura persistente

```text
~/.config/homelab/config.json          configuración deseada
~/.config/homelab/versions.lock.json   versiones e imágenes exactas
~/.config/homelab/secrets/             secretos de aplicaciones
~/.local/state/homelab/state.db        estado e historial SQLite
~/dockers/                              proyectos y datos locales
NAS/dockers/                            datos voluminosos, si se selecciona
NAS/dockers/backups/                    backups, si existe NAS
```

## Documentación

- [Manual PDF](docs/MANUAL-HOMELAB-INSTALLER-4.1.pdf)
- [Primera instalación](docs/QUICKSTART.md)
- [Manual de usuario](docs/USER-GUIDE.md)
- [Referencia de comandos](docs/COMMAND-REFERENCE.md)
- [Arquitectura](docs/ARCHITECTURE.md)
- [Planes e historial de operaciones](docs/OPERATIONS.md)
- [Migración desde 3.1](docs/MIGRATION-3.1-TO-4.0.md)
- [Contrato de módulos](docs/MODULE-SPEC.md)
- [Añadir una aplicación](docs/ADDING-APPLICATION.md)
- [Almacenamiento](docs/STORAGE.md)
- [Versiones](docs/VERSIONS.md)
- [Backups y restauración](docs/BACKUP-RESTORE.md)
- [Seguridad](docs/SECURITY.md)
- [Desarrollo](docs/DEVELOPMENT.md)
- [Estrategia de pruebas](docs/TESTING.md)
- [Cadena de suministro](docs/SUPPLY-CHAIN.md)
- [Solución de problemas](docs/TROUBLESHOOTING.md)
- [Plan de endurecimiento 4.1](docs/PLAN-HARDENING-4.1.0.md)
- [Notas de la versión](docs/RELEASE-NOTES-4.1.0.md)

## Validación

```bash
make validate
make supply-chain
make package
```

La validación ejecuta sintaxis Bash/Python, esquemas, catálogo, locks con hashes, acciones fijadas por SHA, SBOM, al menos un 60 % de cobertura, pruebas de resiliencia y simulaciones local/híbrida de los ocho módulos. Cuando están disponibles, también valida Compose y las unidades systemd con sus herramientas nativas.

## Limitación

Las pruebas automatizadas no sustituyen una instalación real contra el NAS, router, DuckDNS y Nginx Proxy Manager del usuario. Después del primer despliegue ejecuta:

```bash
homelab doctor
```
