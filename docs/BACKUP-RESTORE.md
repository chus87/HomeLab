# Backups y restauración

## Objetivo

Las copias se crean de forma consistente, se verifican y se registran en SQLite. Ninguna comprobación debe convertir una carpeta local en un supuesto NAS.

## Backends

### Filesystem

Crea una carpeta por ejecución con manifiesto, SHA-256, proyecto y datos generados por el hook. Es sencillo, pero no cifra ni deduplica.

### Restic

Añade cifrado, deduplicación, snapshots y retención. El repositorio se crea una sola vez y de forma explícita:

```bash
homelab backup --init
```

Un backup normal nunca ejecuta `restic init`. El instalador registra el identificador del repositorio y rechaza una ruta que apunte a otro repositorio. Conserva fuera del servidor la contraseña de Restic.

## Protección del NAS

Antes de escribir se verifica:

- punto de montaje real;
- tipo NFS/NFS4/CIFS/SMB3;
- sentinela `NAS/dockers/.homelab-nas`;
- ruta dentro de la raíz configurada;
- espacio libre mínimo;
- prueba de escritura y `fsync`.

Si el NAS está desmontado, la operación se cancela antes de crear directorios.

## Backup manual

```bash
homelab backup
homelab backup nextcloud
```

El núcleo bloquea operaciones incompatibles, ejecuta el hook consistente, genera manifiesto, verifica integridad, aplica retención y registra el resultado.

## Restauración

```bash
homelab restore APP ORIGEN --verify-only
homelab restore APP ORIGEN
```

Antes de modificar datos se comprueba que las rutas persistentes siguen en su backend fijado. Se rechazan rutas absolutas, `..`, enlaces simbólicos o duros, dispositivos, FIFO, archivos especiales, checksums duplicados y ficheros no declarados.

La restauración utiliza la configuración activa; no sustituye automáticamente secretos, `.env`, dominios ni configuración global. Se crea un backup de seguridad y, si falla el hook o el healthcheck, se intenta rollback.

## Calendario predeterminado

- Martes a las 03:00.
- Viernes a las 03:00.
- Retención: tres copias por aplicación.

Una copia en el mismo disco no protege ante avería física. Para datos importantes utiliza NAS y una segunda copia externa o remota.
