# Cambios de la fase 1 — Integridad y correcciones críticas

Fecha: 25 de julio de 2026  
Base: Homelab Installer 4.1.0  
SHA-256 de la base: `b49b7cea718cf6b41097021b1c596a6cb6d32cc2cc828266e8dcfce5d2803158`

## Objetivo

Esta fase refuerza la coherencia entre el estado deseado, Docker, SQLite, los ficheros de configuración, los secretos y el lock de versiones. No incorpora nuevas aplicaciones ni realiza el refactor arquitectónico previsto para fases posteriores.

## Cambios realizados

### 1. Estado deseado frente a estado aplicado

- `homelab apps enable` y `homelab apps disable` ya no modifican directamente `applications.enabled` en SQLite.
- Estos comandos cambian únicamente `config.json`.
- SQLite se actualiza después de que `docker compose up` o `docker compose stop` haya terminado correctamente.
- Si Docker no puede detener una aplicación, el estado aplicado permanece intacto.

### 2. Rollback coherente por aplicación

El ejecutor conserva antes de cada cambio:

- configuración completa;
- `versions.lock.json`;
- fila de la aplicación en SQLite;
- secreto global de la aplicación;
- ficheros gestionados del proyecto, incluida `.secrets/`;
- existencia previa de las rutas de almacenamiento.

Si falla la configuración, descarga, despliegue, healthcheck, hook o commit:

- se detiene el despliegue nuevo cuando corresponde;
- se restauran los ficheros gestionados;
- se restaura la configuración;
- se restaura el lock de versiones;
- se restaura o elimina la fila SQLite;
- se restaura el secreto mediante escritura atómica;
- se recuperan los datos desde el backup de seguridad en actualizaciones compatibles;
- una instalación nueva fallida elimina únicamente las rutas creadas por esa operación.

La limpieza rechaza rutas externas y cualquier componente enlazado simbólicamente.

### 3. Commit de estado y lock

- El lock de versiones se escribe antes de confirmar la fila SQLite.
- Si la escritura del estado falla después de modificar el lock, el rollback restaura ambos.
- `VersionLockStore` incorpora restauración completa mediante escritura atómica.
- `StateStore` puede restaurar exactamente una fila anterior o eliminar una instalación no confirmada.

### 4. Plan parcialmente completado

- Si una aplicación ya se confirmó y una posterior falla, la operación se registra como `partially_succeeded`.
- Estas operaciones se consideran reanudables.
- Al volver a ejecutar `homelab plan` y `homelab apply`, el plan se reconstruye desde el estado confirmado y procesa lo pendiente.
- La atomicidad continúa siendo por aplicación, no por plan completo.

### 5. Dominios, Pi-hole y Nginx Proxy Manager

- La operación de dominios queda registrada en SQLite.
- Se crea un backup de Nginx Proxy Manager antes de modificar DNS o Proxy Hosts.
- Se conserva una instantánea de los registros Pi-hole, recursos gestionados y documentación.
- Cada creación, actualización o eliminación de Proxy Host se registra en un journal compensatorio.
- Ante un fallo, las mutaciones se deshacen en orden inverso.
- Se elimina un certificado recién creado cuando la operación no llega a confirmarse.
- Se restauran los registros DNS, el estado gestionado y los documentos anteriores.
- Cuando existía una configuración de dominio previa, se vuelve a ejecutar el hook `post_domain` con ese dominio.

Limitación conocida: la actualización pública de DuckDNS no puede deshacerse de forma fiable mediante su API. Además, un módulo que introduzca efectos externos en `post_domain` debe proporcionar en el futuro un contrato específico de compensación; actualmente el único hook de este tipo puede restaurar un dominio gestionado anterior.

### 6. Rutas privilegiadas del runtime

- Se ignoran `HOMELAB_RUNTIME_BASE` y `HOMELAB_RUNTIME_BIN`.
- Las rutas de producción quedan fijadas en `/opt/homelab-installer` y `/usr/local/bin/homelab`.
- Las rutas alternativas solo pueden inyectarse explícitamente desde código, principalmente para pruebas.
- Se rechazan bases, binarios, releases y enlaces simbólicos inseguros.
- Las eliminaciones usan `rm -rf --` después de validar que el destino es una release directa del directorio permitido.
- `current` y `previous` se validan antes de cambiar o podar versiones.

### 7. Digest correcto de imágenes Docker

- Ya no se utiliza ciegamente el primer elemento de `RepoDigests`.
- Se normaliza el nombre del repositorio solicitado.
- Se selecciona únicamente el digest que corresponde a ese repositorio.
- Si Docker no devuelve un digest válido, se conserva la referencia original en vez de fijar un digest ajeno.

### 8. Restauración Restic no ambigua

- Una restauración Restic exige exactamente un `manifest.json`.
- Los snapshots sin manifiesto o con varios manifiestos se rechazan antes de modificar datos.

## Pruebas de regresión añadidas

Se añadieron pruebas para:

1. separación entre selección deseada y estado aplicado;
2. registro de planes parcialmente completados;
3. reanudación de una operación `partially_succeeded`;
4. rollback completo de una instalación nueva que falla durante el commit;
5. conservación del estado aplicado cuando falla `docker compose stop`;
6. rechazo de almacenamiento con componentes simbólicos;
7. selección del digest del repositorio correcto;
8. rechazo de varios manifiestos Restic;
9. rechazo de rutas privilegiadas manipuladas mediante entorno;
10. rollback de Pi-hole, NPM, SQLite y documentación ante un fallo de dominios.

## Archivos modificados

- `src/homelab/cli.py`
- `src/homelab/db/store.py`
- `src/homelab/integrations/npm.py`
- `src/homelab/integrations/pihole.py`
- `src/homelab/operations/apply.py`
- `src/homelab/operations/backup.py`
- `src/homelab/operations/domains.py`
- `src/homelab/self_runtime.py`
- `src/homelab/services/docker.py`
- `src/homelab/versions.py`
- `tests/python/test_phase1_integrity.py`
- `CHANGELOG.md`
- `docs/ARCHITECTURE.md`
- `docs/COMMAND-REFERENCE.md`
- `docs/MANUAL.md`
- `docs/USER-GUIDE.md`
- `CAMBIOS_FASE_1.md`
- `VALIDACION_FASE_1.md`
- manifiestos de release regenerados durante el empaquetado.

## Compatibilidad

- No cambia el esquema de `config.json` ni exige migración manual.
- No cambia el esquema físico de SQLite.
- No cambia el contrato de los módulos existentes.
- La diferencia visible es deliberada: `apps enable/disable` ya no finge que Docker ha aplicado el cambio.
- La versión interna permanece en 4.1.0 para conservar compatibilidad con el paquete base; el ZIP externo identifica claramente esta variante como fase 1.
