# Incorporación asistida de aplicaciones externas

## Objetivo

NidoOps puede estudiar uno o varios archivos Docker Compose y preparar un módulo revisable sin ejecutar ningún contenedor durante el análisis.

```text
Compose original
→ descarga o lectura local
→ análisis estático
→ archivos y decisiones pendientes
→ plan de importación
→ módulo borrador
→ validación y pruebas
→ activación
→ plan general
→ instalación confirmada
```

Importar no significa instalar. El resultado normal es un módulo en estado `draft`.

## Comandos

```bash
nidoops import-compose URL_O_ARCHIVO
nidoops import-compose compose.yaml --override compose.gpu.yaml --profile gpu
nidoops import-compose compose.yaml --files-dir ./archivos
nidoops import-compose compose.yaml --session-id fotos --resume
nidoops refresh-compose ID URL_O_ARCHIVO
```

Los aliases heredados `homelab` e `import-app` continúan disponibles durante la transición.

## Principios de seguridad

1. No se ejecuta el Compose recibido durante su estudio.
2. Las URLs usan HTTPS por defecto y se protegen contra SSRF.
3. El YAML se analiza con límites de tamaño, nodos, profundidad, anclas y alias.
4. Los archivos externos se confinan a una carpeta elegida por el usuario.
5. Los enlaces simbólicos y las rutas que escapan de esa carpeta se rechazan.
6. Las decisiones peligrosas quedan ligadas a la huella SHA-256 exacta de lo autorizado.
7. Si el contenido cambia, NidoOps vuelve a preguntar.
8. Los secretos no se incluyen en el catálogo, en informes ni en el ZIP del proyecto.
9. La generación se realiza en staging y se publica de forma atómica.
10. La instalación sigue requiriendo validación, plan y confirmación.

## Estados reanudables

Una importación puede quedar en uno de estos estados:

```text
acquired
parsed
analysed
waiting_for_files
waiting_for_decisions
ready
generated
validated
tested
active
failed
cancelled
```

Las sesiones se guardan con permisos `0600`. Si faltan archivos o decisiones, el estado se conserva para continuar más tarde.

## `.env` y `env_file`

### Dos usos diferentes

Docker Compose utiliza archivos de entorno de dos maneras:

- **`.env` del proyecto:** sustituye expresiones como `${APP_VERSION}` dentro del propio Compose.
- **`env_file` de un servicio:** introduce variables dentro de uno o varios contenedores.

NidoOps conserva el orden, el alcance, el formato y el carácter obligatorio u opcional de cada referencia.

### Dónde se colocan

Los ficheros reales se guardan fuera del repositorio, dentro del directorio de ejecución de la aplicación:

```text
RUNTIME_APPS/mi-aplicacion/env/
├── .env
├── database.env
└── application.env
```

El módulo fuente contiene únicamente información no secreta:

```text
apps/mi-aplicacion/
├── env.example
├── IMPORT_REPORT.md
└── IMPORT_REPORT.json
```

### Flujo interactivo

NidoOps muestra los archivos que necesita y pregunta dónde se han dejado:

```text
Esta aplicación necesita estos ficheros:

  • .env
  • database.env

Déjalos en la carpeta env de la aplicación o indica otra carpeta temporal
para estudiarlos. NidoOps no copiará sus secretos al repositorio.
```

Después comprueba:

- que el archivo obligatorio existe;
- que es un archivo regular;
- que no es un enlace simbólico;
- que permanece dentro de la carpeta permitida;
- que no supera el límite configurado;
- que está codificado en UTF-8;
- que sus nombres de variables son válidos;
- que los permisos no exponen secretos a otros usuarios.

Los valores sensibles no se escriben en informes. El snapshot conserva nombres, huellas y metadatos, pero no contraseñas ni tokens.

### Precedencia

NidoOps respeta el orden de los ficheros aportados. Al generar el `.env` final:

1. se leen los ficheros del usuario;
2. se aplican las decisiones de importación;
3. se añaden al final los valores gestionados por NidoOps.

Los valores gestionados por NidoOps tienen prioridad para impedir que una entrada antigua cambie rutas, redes o parámetros de seguridad del módulo.

### Formato `raw`

Cuando Compose declara `format: raw`, NidoOps conserva literalmente el valor situado después de `=`. En formato normal aplica las reglas compatibles de comillas, comentarios y `export`.

## Secretos y `configs`

Los secretos de Compose se validan pero nunca se copian al catálogo. El hook de configuración exige que estén disponibles en:

```text
RUNTIME_APPS/ID/env/NOMBRE_DEL_SECRETO
```

Los archivos de configuración públicos sí pueden copiarse al módulo en `external/`, después de comprobar:

- integridad SHA-256;
- tamaño;
- ausencia de enlaces;
- ausencia de entradas especiales;
- ausencia de colisiones de nombres;
- que no cambien durante la copia.

Los contextos de build se copian con un nombre ligado al servicio, por ejemplo `web-build`, y se vuelven a verificar después de copiarlos.

## Varios Compose, overrides y perfiles

Puede estudiarse un conjunto ordenado:

```bash
nidoops import-compose compose.yaml \
  --override compose.production.yaml \
  --override compose.gpu.yaml \
  --profile gpu
```

Las fuentes se combinan de forma determinista. El informe registra:

- orden de las fuentes;
- perfiles activos;
- SHA-256 combinado;
- servicios finalmente activos;
- cambios introducidos por los overrides.

Si los perfiles seleccionados no dejan servicios activos, la importación se detiene con una explicación clara.

## Decisiones graduadas

Las características especiales no se bloquean por defecto. Se presentan con opciones comprensibles.

### Transformación automática

NidoOps conoce una alternativa segura:

- volumen con nombre → bind mount gestionado;
- puerto publicado → red proxy o eliminación;
- ruta de datos → SSD o NAS según su tipo;
- imagen mutable → versión concreta;
- `container_name` → nombre administrado por Compose.

### Confirmación sencilla

Se puede conservar o retirar:

- capacidades Linux;
- DNS personalizado;
- `extra_hosts`;
- `sysctls`;
- grupos suplementarios;
- opciones de seguridad.

### Decisión avanzada

NidoOps explica el impacto y permite conservar, eliminar, remapear, dejar para revisión manual o cancelar:

- `privileged`;
- socket/API de Docker;
- dispositivos y GPU;
- `network_mode: host`;
- espacios PID/IPC del host;
- runtimes especiales;
- montajes absolutos del servidor;
- `volumes_from`.

Ejemplo:

```text
La aplicación solicita acceso al socket de Docker.

Esto permitiría controlar otros contenedores y supone un permiso muy elevado.

¿Qué quieres hacer?
  1. Eliminar este acceso
  2. Conservarlo bajo mi responsabilidad
  3. Dejar el módulo para revisión manual
  4. Cancelar
```

### Archivos adicionales

Para `build`, `include`, `extends`, `configs`, `secrets`, `label_file` y ficheros de entorno, NidoOps puede pedir que se deje el material en una carpeta de estudio. No lo obtiene de forma implícita sin mostrarlo al usuario.

### Rechazos absolutos

Solo se rechazan sin posibilidad de autorización las situaciones en las que no existe una decisión segura y reproducible:

- YAML corrupto o abusivo;
- bytes nulos o codificación inválida;
- ruta que escapa del directorio permitido;
- enlace simbólico hacia otra zona del sistema;
- archivo que cambia mientras se copia;
- caché alterada;
- redirección o dirección no pública usada para SSRF;
- inconsistencia que impida saber qué se instalará.

## Huellas y autorizaciones

Cada decisión conserva:

```text
código
servicio
campo
acción
motivo
huella SHA-256 del valor
huella SHA-256 del origen
```

En una actualización, NidoOps reutiliza una decisión únicamente cuando el código, el servicio, el campo y la huella coinciden. Si cambia `cap_add`, un montaje o cualquier permiso, vuelve a preguntar.

## Almacenamiento

Los montajes se clasifican como:

- `database`;
- `cache`;
- `config`;
- `bulk`;
- `logs`;
- `application`.

Reglas predeterminadas:

- bases de datos: SSD local obligatorio;
- cachés persistentes: SSD local;
- configuración: SSD recomendado;
- fotos, vídeos, documentos y bibliotecas: NAS recomendado;
- datos ambiguos: pregunta al usuario.

NidoOps genera bind mounts explícitos y no volúmenes Docker con nombre.

## Estrategias de backup

El importador detecta tecnologías conocidas:

| Tecnología | Estrategia propuesta |
|---|---|
| PostgreSQL | `pg_dumpall` |
| MySQL/MariaDB | `mysqldump --all-databases` |
| MongoDB | `mongodump --archive` |
| SQLite | copia consistente con la aplicación detenida |
| Datos generales | archivo de las rutas declaradas |

El informe indica que la estrategia debe contrastarse con la documentación oficial de la aplicación. Las rutas declaradas continúan incluyéndose en el backup normal de NidoOps.

## Caché y rendimiento

Los Compose remotos se almacenan por contenido SHA-256. La caché:

- evita descargas repetidas;
- comprueba la integridad antes de devolver un resultado;
- no almacena ficheros `.env` ni secretos;
- puede ignorarse con una actualización explícita.

Presupuestos predeterminados:

- hasta 20 servicios: objetivo inferior a 0,75 segundos para análisis local;
- hasta 100 servicios: objetivo inferior a 3 segundos;
- arranque de CLI: objetivo inferior a 0,75 segundos.

Estos límites se prueban en el entorno de desarrollo y pueden ajustarse cuando existan mediciones de hardware real.

## Actualizar una aplicación importada

```bash
nidoops refresh-compose ID NUEVA_URL_O_ARCHIVO
```

El proceso:

1. carga el snapshot anterior;
2. analiza el nuevo Compose;
3. compara servicios, imágenes, redes, puertos, almacenamiento y seguridad;
4. clasifica el riesgo del cambio;
5. reutiliza únicamente las decisiones con la misma huella;
6. vuelve a preguntar por decisiones modificadas;
7. genera un nuevo borrador en la caché;
8. mantiene intacto el módulo activo hasta que el usuario lo revise.

## Archivos generados

```text
apps/ID/
├── app.json
├── compose.yaml
├── versions.json
├── env.example
├── README.md
├── IMPORT_REPORT.md
├── IMPORT_REPORT.json
├── IMPORT_SNAPSHOT.json
├── BACKUP_STRATEGIES.json
├── external/
└── hooks/
    ├── configure.sh
    ├── backup.sh
    └── restore.sh
```

## Activación e instalación

```bash
nidoops validate-app ID
nidoops test-app ID local
nidoops test-app ID hybrid
nidoops apps enable ID
nidoops plan
nidoops apply
```

La activación nunca se produce de forma implícita si quedan decisiones manuales pendientes.

## Límites del análisis automático

NidoOps no puede garantizar por sí solo:

- que el código dentro de una imagen sea seguro;
- que la licencia permita el uso previsto;
- que una imagen no tenga vulnerabilidades futuras;
- que una estrategia genérica de backup sea la recomendada por el fabricante;
- que una ruta de nombre ambiguo contenga datos importantes;
- que el hardware tenga todos los dispositivos requeridos;
- que una etiqueta remota sea inmutable.

Por eso el informe, las pruebas del módulo y el plan siguen siendo obligatorios.

## Invariantes técnicas

Las pruebas comprueban permanentemente que:

- nunca se escribe fuera del staging o de las rutas gestionadas;
- nunca se copia un secreto al catálogo;
- nunca se activa un módulo incompleto;
- nunca se reutiliza una autorización después de cambiar su huella;
- nunca se instala durante el análisis;
- nunca se silencian fallos de rollback;
- nunca baja la cobertura de líneas o ramas del 100 %.
