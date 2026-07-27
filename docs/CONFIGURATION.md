# Configuración

La configuración sigue el flujo `JSON → migración → validación → modelos inmutables`. Los servicios reciben secciones tipadas de `HomelabSettings`, no diccionarios JSON abiertos.

## Comandos

```bash
nidoops config get RUTA
nidoops config set RUTA VALOR [--dry-run]
nidoops config unset RUTA [--dry-run]
nidoops config list
nidoops config diff [FICHERO]
nidoops config validate
nidoops config edit [--dry-run]
nidoops config export [FICHERO]
nidoops config import FICHERO [--dry-run]
```

`set` interpreta el valor según el tipo actual del campo:

- booleanos: `true`, `false`, `sí`, `no`, `1` o `0`;
- enteros: representación decimal;
- listas: JSON explícito, por ejemplo `["Tue", "Fri"]`;
- nulos: `null` o `none`;
- cadenas: texto literal o cadena JSON entre comillas.

No se convierte silenciosamente cualquier texto que parezca JSON. `import` migra configuraciones antiguas y valida el resultado antes de guardar. `--dry-run` presenta el diff sin modificar el fichero.
