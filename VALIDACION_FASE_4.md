# HomeLab — Validación de la fase 4

Fecha: 25 de julio de 2026

## Entorno

- Python 3.13.5.
- Linux x86_64, kernel 6.12.13.
- systemd 257 y `systemd-analyze` disponibles.
- Sin cliente ni daemon Docker.
- Sin NAS, Pi-hole, Nginx Proxy Manager, DuckDNS o servidor Ubuntu dedicado.
- Ruff, Mypy, Yamllint y ShellCheck no instalados.

## Validación oficial

Se ejecutó la suite integral en segundo plano para evitar el límite de duración de una llamada interactiva:

```bash
TEST_TIMEOUT=420 ./tests/validate.sh all
```

Resultado final: código 0.

## Resultados

- Sintaxis de todos los scripts Bash: correcta.
- Compilación de Python: correcta.
- Catálogo: 8 aplicaciones activas y 0 borradores.
- JSON Schema y catálogo: correctos.
- Enlaces locales de documentación: correctos.
- 120 pruebas Python: correctas.
- Cobertura global: 64,89 %, superior al mínimo obligatorio del 60 %.
- 16 simulaciones de módulos: correctas.
- CLI limpia con HOME, configuración, estado y caché vacíos: correcta.
- Generación y lectura de planes persistentes: correcta.
- Rechazo de planes obsoletos antes de consultar Docker: correcto.
- Persistencia del historial SQLite schema 3: correcta.
- Reanudación con omisión de commits confirmados: correcta.
- Rechazo de reanudación tras cambiar la intención pendiente: correcto.
- Rollback histórico de start/stop: correcto.
- Rechazo previo de rollback no seguro: correcto.
- Reconstrucción del ejecutor después de recargar configuración: correcta.
- Terminación completa de grupos de procesos externos: correcta.

## Incidencias encontradas durante la validación

### Colisión del argumento `--command`

El filtro:

```bash
homelab operations list --command apply
```

utilizaba inicialmente el mismo atributo interno que el subcomando principal. Esto podía provocar que el despachador intentase ejecutar `apply` o entrar en otro flujo. Se cambió el destino interno a `operation_command` y se añadió una prueba de regresión.

### Proceso hijo interpretado como vivo

Una ejecución completa mostró que el líder de un grupo podía terminar tras `SIGTERM` mientras un hijo quedaba pendiente de recolección. El ejecutor comprueba ahora el grupo incluso después de terminar el líder y escala a `SIGKILL`. La prueba distingue procesos zombis, que ya no ejecutan código, de procesos activos.

### Ejecutor obsoleto en rollback de versión

El rollback histórico construía inicialmente su ejecutor antes de cambiar la versión deseada. Aunque el runtime se recargaba, el ejecutor conservaba servicios ligados a la configuración anterior. Ahora se crea un ejecutor nuevo después de `Runtime.reload()` y se prueba expresamente la versión observada por cada instancia.

## Empaquetado y reproducibilidad

El paquete se construye mediante `tools/build_release.py`, que:

- excluye `.git`, cachés, bytecode, entornos virtuales, cobertura y `dist`;
- regenera `RELEASE-MANIFEST.json` y `SHA256SUMS.txt`;
- fija timestamps y metadatos del archivo;
- genera ZIP y TAR.GZ deterministas.

Se construyó la release y se ejecutó:

```bash
python3 tools/verify_release.py dist/homelab-installer-4.1.0.zip
```

La verificación extrajo el archivo en una carpeta temporal y validó checksums internos, schemas, sintaxis y la suite rápida desde la copia extraída. Resultado: correcto.

La construcción se repitió dos veces partiendo del mismo árbol. Los dos ZIP obtenidos tuvieron exactamente el mismo SHA-256, por lo que la salida es reproducible byte a byte.

## Herramientas no disponibles

La validación oficial emite avisos, no errores, por ausencia de:

- ShellCheck;
- Ruff;
- Mypy;
- Yamllint.

Estas herramientas deben ejecutarse en la CI de la fase 5 o en una estación que disponga de las dependencias de desarrollo.

## Comprobaciones de infraestructura pendientes

No ha sido posible validar en este entorno:

- aplicación de un plan contra Docker real;
- reanudación después de un fallo real de contenedor;
- rollback de una actualización real de Nextcloud o Immich;
- restauración de una base de datos real durante rollback histórico;
- desconexión y reconexión de un NAS;
- Pi-hole, Nginx Proxy Manager y DuckDNS reales;
- permisos y locks bajo varios procesos de usuario simultáneos;
- migración de una instalación productiva con historial amplio.

Antes de producción debe realizarse una prueba controlada con, al menos, una aplicación sencilla y otra con base de datos, incluyendo fallo entre aplicaciones, reanudación y rollback histórico.
