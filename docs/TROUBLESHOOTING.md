# Solución de problemas

## Diagnóstico

```bash
homelab doctor
homelab --verbose doctor
```

Código `2` significa avisos sin errores críticos.

## Operación interrumpida

Consulta primero la operación:

```bash
homelab operations list --command apply
homelab operations show OPERATION_ID
homelab apply --resume OPERATION_ID
```

Si la intención cambió, genera un plan nuevo. SQLite conserva el plan, las fases y los enlaces entre el intento original y su reanudación.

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
