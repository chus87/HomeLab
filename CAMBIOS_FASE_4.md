# HomeLab — Cambios de la fase 4

Fecha: 25 de julio de 2026
Base: resultado acumulativo de la fase 3
Objetivo: refactor arquitectónico, planes persistentes e historial operativo

## 1. División de la CLI

`src/homelab/cli.py` se reduce a 138 líneas y queda limitado a:

- construcción del parser;
- creación del contexto y runtime;
- despacho de comandos;
- tratamiento superior de errores;
- compatibilidad con el actual punto de entrada.

La implementación se distribuye en:

- `commands/catalog.py`;
- `commands/common.py`;
- `commands/configuration.py`;
- `commands/development.py`;
- `commands/interactive.py`;
- `commands/lifecycle.py`.

Los símbolos usados por versiones anteriores continúan exportándose desde `homelab.cli` cuando son necesarios para mantener compatibilidad.

## 2. Runtime coherente

Se añade `src/homelab/runtime.py`.

`Runtime.reload()` carga de nuevo configuración y lock de versiones y reconstruye conjuntamente todos los servicios dependientes:

- almacenamiento;
- hooks;
- healthchecks;
- backup;
- restauración.

Esto elimina la actualización manual y parcial de referencias que existía anteriormente. Cada comando trabaja con una instantánea coherente de configuración.

## 3. Modelos e interfaces tipadas

Se incorporan modelos inmutables para:

- configuración global;
- configuración de aplicaciones;
- red y almacenamiento;
- precondiciones de plan;
- registros de operaciones;
- pasos de operaciones.

`src/homelab/ports.py` declara protocolos para los límites principales:

- repositorio de configuración;
- estado necesario para planificación;
- historial de operaciones;
- runtime de contenedores.

El núcleo sigue aceptando la configuración JSON existente, pero la transforma en modelos tipados al entrar en planificación y operaciones.

## 4. Planes persistentes

Los planes incorporan ahora:

- `plan_id` único;
- versión del schema;
- hash de `config.json`;
- hash de `versions.lock.json`;
- hash del catálogo;
- hash del estado instalado relevante;
- checksum de entrada por aplicación;
- checksum del despliegue deseado.

Comandos añadidos:

```bash
homelab plan --save ~/homelab-plan.json
homelab apply --plan ~/homelab-plan.json
```

Un plan guardado se valida contra `schemas/plan.schema.json`. Antes de usar Docker se vuelven a calcular sus precondiciones. Si configuración, lock, catálogo o estado han cambiado, se rechaza como obsoleto.

Se incluye `examples/plan.example.json` como referencia de formato.

## 5. Historial SQLite

El schema SQLite pasa a la versión 3 mediante `m0003_operation_history.py`.

Las operaciones conservan:

- plan completo;
- precondiciones;
- operación padre;
- intento que se está reintentando;
- aplicaciones y pasos completados;
- estado final y rollback asociado.

La migración crea una copia de seguridad de la base anterior antes de aplicar cambios, siguiendo el mecanismo ya existente.

## 6. Consulta de operaciones

Se añaden:

```bash
homelab operations list
homelab operations list --limit 50
homelab operations list --command apply
homelab operations show OPERATION_ID
```

La salida normal presenta tablas legibles. `--json` devuelve objetos estructurados con operación, plan y pasos.

Se corrigió una colisión de nombres del parser: `operations list --command apply` ya no sustituye accidentalmente el comando principal `operations`.

## 7. Reanudación segura

Se añaden:

```bash
homelab apply --resume
homelab apply --resume OPERATION_ID
homelab operations resume OPERATION_ID
```

La reanudación:

1. carga el plan original desde SQLite;
2. localiza los commits, stops y pasos sin cambios ya confirmados;
3. conserva únicamente aplicaciones pendientes;
4. recalcula el plan actual;
5. compara versión, checksum de entrada y despliegue deseado;
6. rechaza cambios de intención o catálogo;
7. crea una operación hija enlazada mediante `parent_operation_id` y `retry_of`.

Las operaciones antiguas sin plan persistido se rechazan con un mensaje explícito.

## 8. Rollback histórico

Se añade:

```bash
homelab operations rollback OPERATION_ID
```

El rollback histórico es deliberadamente restrictivo:

- invierte `start` y `stop` confirmados;
- admite upgrades y downgrades únicamente si existe el backup de seguridad registrado;
- despliega primero la versión anterior y restaura después sus datos;
- rechaza instalaciones nuevas y reconfiguraciones porque no existe información suficiente para deshacerlas con seguridad;
- valida todos los requisitos antes de iniciar cualquier cambio;
- crea una nueva operación de tipo `rollback` y enlaza la original.

Después de modificar la versión deseada se reconstruye el runtime y se crea un ejecutor nuevo. Así no se reutilizan almacenamiento, hooks, healthchecks o backup con una configuración anterior. Si el intento falla antes de completarse, se restaura la versión deseada previa.

## 9. Ejecución de procesos externos

La terminación por timeout se ha reforzado:

- el PID líder continúa siendo el identificador del grupo creado con `start_new_session=True`;
- se envía `SIGTERM` al grupo completo;
- aunque el líder termine, se comprueba si el grupo sigue existiendo;
- cuando quedan hijos se escala a `SIGKILL`;
- las pruebas distinguen un proceso zombi ya detenido de un proceso realmente vivo.

## 10. Pruebas añadidas

La batería pasa de 106 a 120 pruebas.

Las pruebas de fase 4 cubren:

- tamaño y separación de la CLI;
- resolución correcta de la raíz después del movimiento de módulos;
- reconstrucción completa del runtime;
- frontera tipada de configuración;
- serialización y lectura de planes;
- rechazo de planes sin precondiciones;
- rechazo de planes obsoletos antes de Docker;
- persistencia de relaciones y pasos;
- reanudación correcta;
- rechazo de intención modificada;
- rollback de start/stop;
- rechazo seguro de instalaciones nuevas;
- parser de operaciones con filtro `--command`;
- reconstrucción del ejecutor en rollback de versión;
- terminación robusta de grupos de procesos.

## 11. Documentación

Se actualizan:

- README;
- arquitectura;
- referencia de comandos;
- manual de usuario;
- estrategia de pruebas;
- solución de problemas;
- changelog.

Se añade `docs/OPERATIONS.md` con el flujo completo de planes, historial, reanudación y rollback.

## 12. Compatibilidad

- No cambian rutas de datos ni imágenes seleccionadas.
- La migración de SQLite se ejecuta automáticamente.
- Los comandos anteriores siguen disponibles.
- Los planes creados antes de esta fase no contienen precondiciones y no pueden usarse para reanudación automática.
- El rollback histórico no sustituye al rollback interno que ya protege una aplicación durante su propio `apply`.
