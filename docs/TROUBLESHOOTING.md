# Solución de problemas

## Diagnóstico

```bash
homelab doctor
homelab --verbose doctor
```

Código `2` significa avisos sin errores críticos.

## Operación interrumpida

Repite:

```bash
homelab plan
homelab apply
```

El estado SQLite conserva fases y marca operaciones abandonadas.

## NAS no disponible

```bash
findmnt
homelab doctor
journalctl -u homelab-nas-watch.service
```

Las aplicaciones dependientes se detienen; no se cambia a local automáticamente.

## Aplicación no saludable

```bash
cd ~/dockers/APLICACION
docker compose ps
docker compose logs --tail 200
```

## Runtime

```bash
homelab self status
homelab self verify
homelab self rollback
```


## Backup cancelado por NAS

Comprueba:

```bash
findmnt -T /RUTA/DEL/NAS
ls -l /RUTA/DEL/NAS/dockers/.homelab-nas
homelab doctor
```

No crees manualmente la carpeta de backups bajo un punto de montaje ausente. Corrige primero el montaje.

## Restic no inicializado

Tras revisar la ruta y exportar la contraseña, ejecuta una sola vez:

```bash
homelab backup --init
```

Los backups posteriores se ejecutan sin `--init`.
