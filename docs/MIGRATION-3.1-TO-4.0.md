# Migración de 3.1 a 4.0

## Datos conservados

- `config.json`
- `versions.lock.json`
- secretos
- proyectos `~/dockers`
- datos locales/NAS
- dominios
- backups

## Proceso automático

1. Lee configuración esquema 3.
2. Crea `config.json.before-v4`.
3. Migra al esquema 4.
4. Valida y escribe atómicamente.
5. Crea `state.db`.
6. Importa `state.json`.
7. Conserva `state.json.v31-backup`.
8. Marca operaciones antiguas interrumpidas.
9. Regenera el plan sin modificar aplicaciones.

## Procedimiento recomendado

```bash
homelab self install
homelab config validate
homelab plan
homelab doctor
```

No borres las copias `.before-v4` y `.v31-backup` hasta verificar instalación, backup y restauración.

## Volver al runtime anterior

```bash
homelab self rollback
```

El rollback del runtime no revierte automáticamente datos de las aplicaciones ni migraciones ejecutadas por ellas. Antes de una actualización importante, crea un backup.
