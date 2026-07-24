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

Una aplicación pasa por precheck, configuración, backup de seguridad, hooks, pull, deploy, healthcheck y commit. Un fallo inicia rollback y se registra en la operación.

## Compatibilidad

`compat/v31/` conserva el motor Bash anterior para recuperación. El runtime 4 no lo usa como camino normal.

## Runtime

Cada versión se instala en una carpeta inmutable. `current` y `previous` son enlaces actualizados atómicamente; el rollback cambia los enlaces y verifica el runtime.

## Endurecimiento 4.1

- Los procesos externos se controlan por grupo y tienen timeout.
- Los hooks reciben un entorno mínimo.
- SQLite utiliza migraciones incrementales y leases con PID, boot ID y heartbeat.
- El backup valida montaje, sentinela, espacio e identidad Restic.
- La restauración valida archivos y rutas antes de modificar datos.
- Acceso y credenciales se declaran en cada módulo.
- El logging JSONL rota por tamaño y conserva permisos 0600.
