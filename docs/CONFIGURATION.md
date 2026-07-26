# Configuración

La configuración sigue el flujo `JSON → migración → validación → modelos inmutables`. Los servicios reciben secciones tipadas de `HomelabSettings`, no diccionarios JSON abiertos.

## Comandos

```bash
homelab config get RUTA
homelab config set RUTA VALOR [--dry-run]
homelab config unset RUTA [--dry-run]
homelab config list
homelab config diff [FICHERO]
homelab config validate
homelab config edit [--dry-run]
homelab config export [FICHERO]
homelab config import FICHERO [--dry-run]
```

`set` interpreta el valor según el tipo actual del campo:

- booleanos: `true`, `false`, `sí`, `no`, `1` o `0`;
- enteros: representación decimal;
- listas: JSON explícito, por ejemplo `["Tue", "Fri"]`;
- nulos: `null` o `none`;
- cadenas: texto literal o cadena JSON entre comillas.

No se convierte silenciosamente cualquier texto que parezca JSON. `import` migra configuraciones antiguas y valida el resultado antes de guardar. `--dry-run` presenta el diff sin modificar el fichero.
