# Arquitectura

## Capas

```text
Bash mínimo          homelab, bootstrap y tareas de sistema
Python               CLI, configuración, catálogo, plan, operaciones y APIs
SQLite               estado operativo, historial y migraciones
JSON/YAML             configuración deseada y módulos
Docker Compose        definición de aplicaciones
Hooks Bash            lógica específica de cada módulo
```

## Principio modular

El núcleo no contiene listas de servicios. Descubre `apps/*/app.json`, valida sus descriptores, resuelve dependencias y ejecuta capacidades declaradas.

## Configuración frente a estado

- `config.json`: intención del usuario.
- `versions.lock.json`: versiones e imágenes exactas.
- `state.db`: realidad operativa e historial.
- `secrets/`: credenciales fuera de SQLite.

SQLite utiliza claves foráneas, WAL, sincronización completa y transacciones.

## Operación transaccional

Una aplicación pasa por precheck, configuración, backup de seguridad, hooks, pull, deploy, healthcheck y commit. El commit no se considera confirmado hasta guardar el lock de versiones y el estado SQLite. Si falla cualquier fase, el rollback restaura Docker, ficheros gestionados, configuración, lock, fila de aplicación y secretos; una instalación nueva elimina además los recursos creados por esa operación.

La atomicidad es **por aplicación**, no por plan completo. Si una aplicación anterior ya terminó correctamente y otra posterior falla, la operación se registra como `partially_succeeded`. Al ejecutar de nuevo `nidoops plan` y `nidoops apply`, el plan se reconstruye desde la realidad persistida y continúa con lo pendiente.

`apps enable` y `apps disable` solo cambian `config.json`. El campo `applications.enabled` de SQLite se actualiza después de que Docker haya arrancado o detenido el servicio correctamente.

La reconciliación de dominios crea primero un backup de Nginx Proxy Manager y mantiene un journal compensatorio de registros Pi-hole, Proxy Hosts, certificado nuevo, estado gestionado y documentación. Un fallo intenta deshacer las mutaciones en orden inverso y registra el resultado del rollback.

## Runtime

Cada versión se instala en una carpeta inmutable. `current` y `previous` son enlaces actualizados atómicamente; el rollback cambia los enlaces y verifica el runtime.

## Endurecimiento del núcleo

- Los procesos externos se controlan por grupo y tienen timeout.
- Los hooks reciben un entorno mínimo.
- SQLite utiliza migraciones incrementales y leases con PID, boot ID y heartbeat.
- El backup valida montaje, sentinela, espacio e identidad Restic.
- La restauración valida archivos y rutas antes de modificar datos.
- Acceso y credenciales se declaran en cada módulo.
- El logging JSONL rota por tamaño y conserva permisos 0600.

## Seguridad operativa

El descriptor de módulo declara una sección `security` con privilegios, capacidades y funciones opcionales. El Compose base utiliza el perfil menos privilegiado. Las excepciones se generan en `compose.features.yaml`, situado entre `compose.yaml` y `compose.lock.yaml` en el orden de combinación.

El checksum persistido no es solo el checksum estático del módulo: combina el módulo con las funciones opcionales activadas. De este modo, habilitar o deshabilitar `hardware-access` o `dhcp` produce una acción `reconfigure` incluso cuando la versión de la aplicación no cambia.

Las redes internas separan bases de datos y cachés. Los servicios que necesitan salida disponen además de una red de egress o de la red externa de proxy, sin exponer los datastores.

La actualización de Ubuntu crea un backup antes de `apt-get`, no elimina paquetes automáticamente salvo opt-in y utiliza un servicio posterior al arranque para cerrar el marcador de mantenimiento únicamente después de un diagnóstico aceptable.

## Arquitectura de aplicación

`cli.py` es el punto de entrada; `cli_dispatch.py` resuelve el adaptador y `command_registry.py` es la fuente única para parser, ayuda, documentación, autocompletado y categorías. El menú reutiliza esos metadatos, aunque conserva un registro separado de invocaciones por compatibilidad. Los comandos se separan en `commands/catalog.py`, `commands/configuration.py`, `commands/lifecycle.py`, `commands/interactive.py` y `commands/development.py`. La construcción del grafo de dependencias reside en `runtime.py`.

La configuración cargada es una instantánea tipada. Las migraciones se ejecutan de forma explícita (`v1 → v2 → v3 → v4`) y conservan una copia previa. `Runtime.reload()` no modifica referencias una a una: reconstruye el grafo completo de servicios para que almacenamiento, hooks, healthcheck, backup y restore compartan exactamente la misma configuración.

Los límites entre planificación, estado, configuración y contenedores disponen de `Protocol` en `ports.py`. Muchas fronteras externas convierten diccionarios en modelos tipados e inmutables de configuración, planes, operaciones, backups, NAS, DNS y Proxy Hosts. Aún quedan rutas heredadas basadas en `JsonObject` y accesos dinámicos, especialmente alrededor de `Runtime.config`, catálogo y adaptadores de comandos; `StateStore` y estas rutas se conservan como compatibilidad transitoria.

La ruta principal de la CLI avanza hacia `argparse → Request → UseCase → Result → Presenter`. Los casos de uso de planificación, aplicación, historial, estado, doctor, dominios, runtime, aplicaciones y configuración viven en `use_cases/` y no dependen de `argparse.Namespace`. Algunos handlers heredados todavía contienen presentación u orquestación propia. `HomelabApplication` agrupa los casos de uso y `composition.py` construye sus dependencias para reutilizarlos desde la TUI y futuras interfaces.

La persistencia se divide en `db/connection.py`, `db/unit_of_work.py` y repositorios especializados para aplicaciones, operaciones, backups, dominios, NAS y Restic. `StateStore` se conserva como fachada compatible, pero las nuevas consultas pueden devolver modelos tipados y las escrituras coordinadas utilizan una unidad de trabajo explícita.

Las integraciones HTTP validan la forma del JSON antes de construir DTOs inmutables. GitHub Releases, Docker y Nginx Proxy Manager no introducen respuestas arbitrarias directamente en la lógica de dominio.

Cada plan contiene precondiciones SHA-256 de configuración, lock, catálogo y estado, además de un hash de entrada por aplicación. Un plan guardado se valida contra `schemas/plan.schema.json`; un cambio invalida el plan antes de ejecutar Docker.

SQLite persiste el plan, precondiciones, relación padre/reintento y pasos. La reanudación crea una operación nueva enlazada y solo incluye aplicaciones pendientes cuya intención siga coincidiendo. El rollback histórico es un caso de uso separado y restrictivo: no desinstala instalaciones nuevas ni revierte configuraciones sin instantánea.

## Entrada, salida y superficies de usuario

`PromptPort` desacopla preguntas y secretos mediante `ConsolePrompt`, `NonInteractivePrompt` y `ScriptedPrompt`. Los presentadores humano, JSON y JSON Lines se seleccionan en la raíz de composición. La TUI usa un controlador headless y la misma fachada de aplicación; no importa handlers de CLI.

## Puntos calientes divididos

`operations/apply/` separa contexto transaccional, pipeline, ejecución, resultado y compensación. `operations/domains/` separa modelos, estado deseado, documentación y reconciliación de Proxy Hosts. `process_execution.py` divide petición, spawn, monitorización, timeout, terminación y sanitización, mientras `runner.py` conserva la API compatible.
