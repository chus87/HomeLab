# Changelog

Todos los cambios relevantes del proyecto se documentan en este archivo. El formato sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el proyecto utiliza versionado semántico.

## [Unreleased]

## [6.0.0] - 2026-07-27

### Añadido

- Identidad de producto **NidoOps**, comando principal `nidoops` y compatibilidad con el lanzador histórico `homelab`.
- Modelo tipado para proyectos, servicios, perfiles y referencias de ficheros de entorno.
- Soporte seguro para `.env`, `env_file`, formatos Compose/raw, ficheros obligatorios y permisos de secretos.
- Motor extensible de reglas y decisiones graduadas: conservar, eliminar, remapear, aportar archivos, revisar manualmente o cancelar.
- Sesiones reanudables con estados explícitos para archivos y decisiones pendientes.
- Importación de varios Compose, overrides, perfiles y archivos asociados revisados.
- Actualización mediante `refresh-compose`, diff de seguridad y reutilización de autorizaciones únicamente cuando coincide su huella.
- Estrategias de backup para PostgreSQL, MySQL/MariaDB, MongoDB, SQLite y datos generales.
- Caché por contenido SHA-256 y presupuestos automatizados de rendimiento.
- Pruebas deterministas de entradas variables, integridad, colisiones, interrupciones e invariantes arquitectónicas.

### Cambiado

- Las características especiales dejan de ser bloqueos genéricos y se presentan como decisiones explicadas al usuario.
- Los secretos y `.env` permanecen en el directorio de ejecución y nunca se incorporan al catálogo o al ZIP.
- Los archivos públicos asociados se copian atómicamente, sin colisiones, enlaces simbólicos ni cambios de contenido.
- La ayuda, los ejemplos, el manual y la documentación generada utilizan el nombre NidoOps.
- El umbral de cobertura continúa fijado en el 100 % de líneas y ramas.

### Seguridad

- Las autorizaciones avanzadas quedan ligadas al servicio, campo, valor y huella SHA-256 exactos.
- Una actualización invalida cualquier autorización cuyo contenido haya cambiado.
- La caché, los ficheros asociados y las copias se verifican antes de utilizarse.
- Los rechazos absolutos se reservan a corrupción, traversal, enlaces peligrosos, SSRF, cambios durante la copia o falta de integridad.

### Calidad

- 508 pruebas con cobertura del 100 % de 10.746 sentencias y 2.832 ramas.
- Campaña de 52 mutaciones críticas, todas detectadas.

## [5.0.0] - 2026-07-26

### Añadido

- Importador asistido de Docker Compose externos mediante URL HTTPS o archivo local.
- Descarga por streaming con límites, validación de red pública, redirecciones controladas y SHA-256.
- Parser YAML limitado en tamaño, profundidad, nodos, anclas y tipos.
- Análisis estático de montajes, puertos, secretos, imágenes, namespaces, dispositivos, capacidades y archivos externos.
- Transformación de volúmenes Docker en bind mounts administrados, redes aisladas, logging rotativo y `no-new-privileges`.
- Clasificación automática SSD/NAS con bases de datos y cachés forzadas a almacenamiento local.
- Informes `IMPORT_REPORT.md` y `IMPORT_REPORT.json`.
- Manual sencillo para personas no técnicas y documentación técnica del modelo de confianza.

### Cambiado

- Textos del menú, ayuda y asistente más cercanos y fáciles de entender.
- La categoría «runtime permanente» pasa a mostrarse como «instalación permanente».
- La salida JSON y los códigos técnicos permanecen estables para automatización.

### Seguridad

- El importador no ejecuta Docker ni `docker compose config` sobre material remoto no revisado.
- Se bloquean `include`, `extends`, builds, ficheros externos, rutas sensibles, socket/API de Docker, modo privilegiado, dispositivos, GPU, namespaces especiales, `volumes_from` y runtimes personalizados.
- Las etiquetas y enlaces heredados se eliminan del módulo generado.


### Añadido

- Planes persistentes con precondiciones, reanudación y rollback histórico controlado.
- Historial de operaciones y pasos en SQLite, con relaciones entre intentos y rollbacks.
- Funciones opcionales de seguridad para Home Assistant (`hardware-access`) y Pi-hole (`dhcp`).
- Matriz de inyección de fallos para instalación, backup, restauración, dominios y procesos externos.
- Validaciones de contratos Compose, systemd, NAS, secretos y cadena de suministro.
- Locks Python con versiones exactas y hashes SHA-256.
- SBOM CycloneDX/SPDX, procedencia in-toto y releases reproducibles.
- Workflows de CodeQL, auditoría de dependencias, Gitleaks y Trivy.

### Cambiado

- La CLI se divide en comandos especializados y utiliza un runtime recargable.
- Los planes comparan configuración, catálogo, lock, estado instalado y entrada de cada aplicación.
- Los ocho módulos aplican `init`, `no-new-privileges` y límites configurables de memoria y procesos.
- Las bases de datos y cachés se aíslan mediante redes Docker internas.
- El panel de Nginx Proxy Manager escucha por defecto en la IP LAN o en `127.0.0.1`.
- Home Assistant y Pi-hole dejan de recibir privilegios elevados salvo activación explícita.
- La actualización del sistema crea backup previo, evita `autoremove` por defecto y reinicia solo cuando Ubuntu lo requiere.
- Los artefactos de release se generan en un área temporal y en `dist/`, sin modificar la raíz del repositorio.
- La suite de pruebas se organiza por comportamiento y el umbral mínimo de cobertura es del 60 %.

### Corregido

- `apps enable` y `apps disable` ya no confunden el estado deseado con el estado aplicado.
- El rollback restaura de forma coherente configuración, lock, SQLite, secretos, proyecto y almacenamiento creado.
- Las instalaciones nuevas fallidas limpian únicamente los recursos creados por la operación.
- Los cambios parciales quedan registrados y pueden reanudarse sin repetir aplicaciones confirmadas.
- La gestión de dominios revierte cambios ya aplicados en Pi-hole y Nginx Proxy Manager cuando falla una fase posterior.
- Docker selecciona el digest correspondiente al repositorio solicitado.
- Restic rechaza restauraciones ambiguas con más de un manifiesto.
- Los procesos externos terminan el grupo completo y redactan secretos en comandos y errores.
- Las unidades systemd escapan correctamente rutas con espacios y especificadores `%`.

### Seguridad

- Rutas privilegiadas del runtime constantes y verificadas antes de operaciones destructivas.
- Redacción de secretos en consola, logs JSONL, HTTP, query strings, excepciones y subprocesses.
- Retención de backups limitada a directorios gestionados y sin seguimiento de enlaces simbólicos.
- Dependencias instaladas con `--require-hashes`, `--only-binary=:all:` y `--no-deps`.
- GitHub Actions fijadas por SHA completo.

## [4.1.0] - 2026-07-24

### Añadido

- Identidad persistente de repositorios Restic e inicialización explícita con `homelab backup --init`.
- Migraciones SQLite, propietario, heartbeat y lease de operaciones.
- Logs JSONL rotativos con permisos restrictivos.
- Credenciales y URL de acceso declaradas por módulo.

### Cambiado

- Los hooks se ejecutan con entorno mínimo.
- La restauración valida traversal, enlaces, archivos especiales y rutas declaradas.
- La configuración se recarga de forma coherente para backup y restauración.

### Corregido

- Prevención de backups en la carpeta local subyacente cuando el NAS está desmontado.
- Cancelación de procesos externos por grupo completo.
- Validación de la CLI desde una extracción limpia.

## [4.0.0] - 2026-07-24

- Núcleo Python transaccional y lanzador Bash mínimo.
- Estado e historial en SQLite.
- Migración automática de configuración y estado desde 3.1.
- Operaciones Docker, backup, restore, rollback y vigilancia del NAS en Python.
- Integraciones con GitHub, DuckDNS, Pi-hole y Nginx Proxy Manager.
- Runtime versionado con rollback.
- Catálogo declarativo y pruebas de los ocho módulos.

## [3.1.0]

- Endurecimiento del núcleo Bash, Restic, restauración, digest y runtime versionado.
