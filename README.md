# HomeLab 5

Instalador modular para desplegar y mantener aplicaciones domésticas con Docker Compose en Ubuntu Server.

HomeLab utiliza un **núcleo Python transaccional**, un lanzador Bash mínimo y módulos declarativos independientes. Puede trabajar con almacenamiento local o con NAS NFS/SMB, crear dominios locales, Proxy Hosts, certificados, backups y tareas programadas.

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
unzip HomeLab-5.0.0.zip
cd HomeLab-5.0.0
chmod +x homelab
./homelab validate
./homelab guided
```

Ejecuta `homelab` como usuario normal, sin `sudo`.

## Características

- Menú por categorías, asistente reanudable, CLI no interactiva y TUI opcional.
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
- Migración automática desde HomeLab Installer 3.1.
- Importación asistida de Docker Compose externos, siempre con análisis previo y sin ejecutar contenedores durante el estudio.
- Mensajes y preguntas más sencillos, con explicaciones sobre las consecuencias de cada decisión.

## Comandos principales

```bash
homelab menu
homelab guided
homelab catalog
homelab import-compose https://ejemplo/compose.yaml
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
homelab status
homelab doctor
homelab autocomplete bash
homelab tui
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

- [Índice de documentación](docs/README.md)
- [Primera instalación](docs/QUICKSTART.md)
- [Manual de usuario](docs/USER-GUIDE.md)
- [Referencia de comandos](docs/COMMAND-REFERENCE.md)
- [Configuración](docs/CONFIGURATION.md)
- [Salida JSON](docs/JSON-OUTPUT.md)
- [Códigos de error](docs/ERROR-CODES.md)
- [Asistente guiado](docs/GUIDED-INSTALLATION.md)
- [TUI opcional](docs/TUI.md)
- [Arquitectura](docs/ARCHITECTURE.md)
- [Planes e historial de operaciones](docs/OPERATIONS.md)
- [Migración desde 3.1](docs/MIGRATION-3.1-TO-4.0.md)
- [Contrato de módulos](docs/MODULE-SPEC.md)
- [Importar un Docker Compose externo](docs/IMPORTACION-ASISTIDA-COMPOSE.md)
- [Manual sencillo para personas no técnicas](docs/MANUAL-PARA-PERSONAS-NO-TECNICAS.md)
- [Añadir una aplicación](docs/ADDING-APPLICATION.md)
- [Almacenamiento](docs/STORAGE.md)
- [Versiones](docs/VERSIONS.md)
- [Backups y restauración](docs/BACKUP-RESTORE.md)
- [Seguridad](docs/SECURITY.md)
- [Desarrollo](docs/DEVELOPMENT.md)
- [Estrategia de pruebas](docs/TESTING.md)
- [Cadena de suministro](docs/SUPPLY-CHAIN.md)
- [Solución de problemas](docs/TROUBLESHOOTING.md)
- [Historial de cambios](CHANGELOG.md)

## Validación

```bash
make validate
make mutation
make supply-chain
make package
```

La validación ejecuta sintaxis Bash/Python, esquemas, catálogo, higiene del árbol, locks con hashes, acciones fijadas por SHA, SBOM, cobertura de líneas y ramas con un umbral combinado del 100 %, pruebas de resiliencia y simulaciones local/híbrida de los ocho módulos. Cuando están disponibles, también valida Compose y las unidades systemd con sus herramientas nativas.

## Limitación

Las pruebas automatizadas no sustituyen una comprobación real contra el NAS, DuckDNS y Nginx Proxy Manager del usuario. Después del primer despliegue ejecuta:

```bash
homelab doctor
```
