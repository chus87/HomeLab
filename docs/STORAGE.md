# Almacenamiento

## Sin NAS

Todas las rutas persistentes usan:

```text
~/dockers/<app>/data/<recurso>
~/dockers/backups/<app>
```

## Modo híbrido

Los recursos `preferred: nas`, con `network_allowed: true`, pueden usar `NAS/dockers`. Bases de datos con `network_allowed: false` permanecen locales.

## Fijación

La selección de backend se fija al instalar. No hay movimiento automático posterior.

## Seguridad del NAS

Se comprueba:

- montaje real NFS/NFS4/CIFS;
- sentinela `.homelab-nas`;
- ruta bajo la raíz gestionada;
- escritura del UID/GID declarado;
- ACL, propietario o grupo seguro.

No se utiliza `0777` salvo petición explícita con `--allow-insecure-permissions`.
