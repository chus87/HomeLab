# Planes e historial de operaciones

## Planes persistentes

Un plan normal se calcula desde `config.json`, `versions.lock.json`, el catálogo y el estado SQLite:

```bash
homelab plan
```

Para revisarlo o trasladarlo a otra sesión del mismo servidor:

```bash
homelab plan --save ~/homelab-plan.json
homelab apply --plan ~/homelab-plan.json
```

El plan usa el esquema `schemas/plan.schema.json` e incluye:

- identificador del plan;
- fecha de generación;
- aplicaciones y acciones;
- versión actual y objetivo;
- rutas, dominio y dependencias;
- checksum del despliegue deseado;
- hashes de configuración, lock, catálogo y estado instalado.

Antes de ejecutar un plan guardado, Homelab vuelve a calcular las precondiciones. Si algo ha cambiado, se detiene antes de usar Docker. No edites un plan para forzar su aplicación: genera otro.

## Historial

```bash
homelab operations list
homelab operations list --limit 50
homelab operations list --command apply
homelab operations show OPERATION_ID
```

`show` presenta el estado general y cada paso registrado. El plan original también se conserva en SQLite para reanudación y diagnóstico.

Estados habituales:

- `running`: operación activa;
- `succeeded`: completada;
- `failed`: falló antes de confirmar cambios anteriores;
- `partially_succeeded`: una o más aplicaciones anteriores quedaron confirmadas;
- `cancelled`: cancelada por el usuario;
- `rolled_back`: revertida posteriormente mediante otra operación.

## Reanudación

```bash
homelab apply --resume
homelab apply --resume OPERATION_ID
homelab operations resume OPERATION_ID
```

La reanudación:

1. carga el plan persistido;
2. descarta aplicaciones cuyo `commit`, `stop` o paso sin cambios ya terminó;
3. comprueba que el catálogo no ha cambiado;
4. recalcula el plan de las aplicaciones pendientes;
5. rechaza la operación si cambió su versión, configuración, red, almacenamiento o checksum deseado;
6. crea una nueva operación enlazada mediante `parent_operation_id` y `retry_of`.

Las operaciones antiguas, creadas antes de que se persistieran planes, no pueden reanudarse automáticamente.

## Rollback histórico

```bash
homelab operations rollback OPERATION_ID
```

El rollback histórico es deliberadamente restrictivo:

- puede invertir un `start` o `stop` confirmado;
- puede volver a la versión anterior de un `upgrade` o `downgrade` cuando existe el backup de seguridad registrado;
- restaura los datos desde ese backup después de desplegar la versión anterior;
- no desinstala automáticamente una instalación nueva;
- no revierte una reconfiguración porque el plan anterior no contiene una copia completa de todos los ajustes;
- valida todos los requisitos antes de iniciar para evitar un rollback parcial previsible.

El rollback crea su propia operación. Si termina correctamente, la operación original pasa a `rolled_back` y conserva el identificador de la operación que la revirtió.
