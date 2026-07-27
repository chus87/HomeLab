# Manual de usuario

## Modos de uso

### Menú

```bash
homelab
```

### Instalación guiada completa

```bash
nidoops guided
```

### Automatización

```bash
nidoops --non-interactive --yes plan
nidoops --non-interactive --yes apply
```

Usa `--dry-run` para ver comandos sin aplicarlos, `--json` para un documento procesable y `--json-lines` para eventos independientes.

## Flujo recomendado

1. `nidoops status`
2. `nidoops doctor preflight` - revisión rápida antes de cambiar nada
3. `nidoops ip`
4. `nidoops nas` o seleccionar almacenamiento local
5. `nidoops apps select`
6. `nidoops versions select`
7. `nidoops domains --configure`
8. `nidoops plan --save ~/homelab-plan.json`
9. `nidoops apply --plan ~/homelab-plan.json`
10. `nidoops timers`
11. `nidoops doctor`

## Estado, historial y reanudación

Cada operación se registra en SQLite con PID, arranque del sistema, heartbeat, plan y pasos. Solo se marca como abandonada cuando su proceso ya no está activo; una segunda ejecución no invalida una instalación en curso.

```bash
nidoops operations list
nidoops operations show OPERATION_ID
nidoops apply --resume OPERATION_ID
```

La reanudación omite aplicaciones ya confirmadas y vuelve a comprobar la intención de las pendientes. Si cambió su configuración o el catálogo, exige generar un plan nuevo. Consulta [Planes e historial](OPERATIONS.md) para conocer las restricciones del rollback histórico.

## Aplicaciones

`apps list` muestra selección, instalación y versión. `apps enable` añade dependencias obligatorias al estado deseado y `apps disable` las deselecciona. Ninguno de los dos comandos arranca o detiene contenedores inmediatamente: revisa `nidoops plan` y ejecuta `nidoops apply`. Deshabilitar conserva los datos.

## Versiones

La versión recomendada es la probada por el catálogo. La última versión se consulta externamente y puede requerir confirmación. Después de descargar una imagen, el instalador guarda su digest para reproducibilidad.

## Almacenamiento

- `local`: todo bajo `~/dockers`.
- `auto`: usa NAS si existe al fijar la instalación; en caso contrario, local.
- `hybrid`: datos voluminosos en NAS y bases/configuración en local.

Las rutas quedan fijadas. La aparición de un NAS no mueve datos automáticamente, y la desaparición de un NAS no activa un fallback silencioso.

## Backups

```bash
nidoops backup
nidoops backup immich
```

Los backups pueden usar filesystem o Restic. Para crear por primera vez un repositorio Restic ejecuta `nidoops backup --init`. Un backup normal nunca inicializa un repositorio. Antes de restaurar, el sistema valida el origen y crea una copia de seguridad del estado actual.

## Dominios

Cada aplicación puede configurarse como:

- `public`: LAN e Internet.
- `lan`: solo subred local.
- `none`: sin Proxy Host.

El reconciliador conserva recursos manuales y solo modifica los registrados como gestionados. Antes de cambiar Pi-hole o Nginx Proxy Manager crea una copia de seguridad y, si una operación falla, intenta restaurar los registros, Proxy Hosts, estado gestionado y documentación anteriores.

## Funciones de seguridad opcionales

El perfil base evita privilegios innecesarios. Consulta y modifica excepciones con:

```bash
nidoops apps features APP
nidoops apps feature APP FEATURE enable|disable
```

Actualmente `home-assistant/hardware-access` habilita privilegios y D-Bus, y `pihole/dhcp` añade `NET_ADMIN`. Después hay que ejecutar `nidoops plan` y `nidoops apply`.

## Tareas automáticas

Valores predeterminados:

- Backup: martes y viernes a las 03:00.
- Actualización de Ubuntu: domingo a las 04:00, con backup previo y reinicio solo cuando Ubuntu lo requiere.
- Vigilancia del NAS: periódica.
- DuckDNS: periódica cuando está activado.

## Configuración avanzada

`nidoops config` permite leer, modificar, restaurar, comparar, validar, editar, exportar e importar. Consulta [Configuración](CONFIGURATION.md) para el tipado estricto y el modo `--dry-run`.

## Incorporar una aplicación desde un Docker Compose

```bash
nidoops import-compose URL_HTTPS
```

NidoOps descarga el archivo con límites, lo lee sin ejecutarlo, muestra bloqueos y avisos, pregunta dónde guardar los datos y prepara un módulo en borrador. No se inicia ningún contenedor durante el estudio. Consulta [Importación asistida](IMPORTACION-ASISTIDA-COMPOSE.md).

## TUI opcional

Instala el extra `tui` y ejecuta `nidoops tui`. La carcasa actual ofrece navegación y estado general; el controlador reutilizable ya cubre diagnóstico, aplicaciones, planes, operaciones, backups, dominios, runtime y configuración, pero todavía faltan pantallas Textual especializadas para ejecutar visualmente todas esas acciones.
