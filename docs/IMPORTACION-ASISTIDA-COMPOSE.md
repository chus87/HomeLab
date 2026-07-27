# Incorporación asistida de aplicaciones externas

## Propósito

HomeLab puede recibir la URL HTTPS de un archivo Docker Compose, estudiarlo sin ejecutarlo y convertirlo en un módulo compatible con el resto del catálogo.

El importador no trata un Compose externo como una orden de instalación. Lo trata como material que debe pasar por varias revisiones antes de convertirse en una aplicación de HomeLab.

El flujo normal es:

```text
URL o archivo local
    -> descarga limitada y verificada
    -> lectura YAML segura
    -> análisis estático
    -> informe de riesgos
    -> preguntas sencillas
    -> transformación a módulo HomeLab
    -> validación del módulo
    -> estado draft o active
    -> plan normal de HomeLab
    -> aplicación explícita del plan
```

Ningún contenedor se inicia durante la descarga, el análisis o la generación del módulo.

## Principios de seguridad

1. **No ejecutar durante el estudio.** No se llama a Docker ni se evalúa el Compose como un proyecto activo.
2. **No leer archivos implícitos.** `include`, `extends`, `env_file`, `label_file`, `configs`, `secrets` y contextos de construcción quedan bloqueados.
3. **No confiar en rutas del servidor.** Las rutas absolutas, el socket de Docker y los directorios sensibles del host quedan bloqueados.
4. **No conservar volúmenes Docker.** Los datos persistentes se convierten en bind mounts administrados por HomeLab.
5. **Mantener bases de datos en SSD.** Las rutas reconocidas como bases de datos o cachés no pueden seleccionarse para una unidad de red.
6. **Preguntar cuando una decisión no es segura.** Las capacidades, `sysctls`, DNS personalizados y otras excepciones necesitan confirmación explícita.
7. **Generar primero un borrador.** El estado predeterminado es `draft`; generar un módulo no equivale a instalarlo.
8. **Conservar trazabilidad.** Se guarda el origen, SHA-256, hallazgos, decisiones y limitaciones en informes Markdown y JSON.

La política sigue el modelo de confianza documentado por Docker Compose: determinados atributos pueden leer archivos del host antes de iniciar servicios. Por ello HomeLab analiza primero el YAML original y no ejecuta `docker compose config` sobre material remoto no revisado.

## 1. Adquisición del Compose

### Orígenes admitidos

- URL HTTPS pública.
- URL HTTP solo con `--allow-http`.
- Archivo local regular.

### Controles aplicados

- HTTPS obligatorio por defecto.
- No se admiten credenciales incrustadas en la URL.
- No se admiten fragmentos.
- Solo se permiten los puertos normales del protocolo.
- Se rechazan direcciones privadas, loopback, link-local, multicast, reservadas o no especificadas.
- Cada redirección se valida de nuevo.
- Máximo de tres redirecciones útiles.
- Tiempo de conexión y lectura limitado.
- Descarga por streaming.
- Corte inmediato al superar el tamaño autorizado.
- Comprobación del tipo de contenido.
- Rechazo de archivos vacíos.
- Cálculo SHA-256 del contenido exacto.
- Rechazo de enlaces simbólicos locales.

El límite predeterminado es de 2 MiB y puede modificarse con `--max-bytes`.

### Límite conocido

El importador no es un servicio web y la URL la proporciona un administrador local. Aun así, aplica controles contra destinos internos. La resolución DNS se valida antes de cada petición; no se pretende convertir HomeLab en un descargador genérico expuesto a usuarios remotos.

## 2. Lectura segura del YAML

El parser:

- exige UTF-8;
- rechaza bytes nulos;
- admite un único documento YAML;
- utiliza `yaml.safe_load_all`;
- limita anclas y alias;
- limita profundidad;
- limita número total de nodos;
- exige claves de texto;
- solo admite tipos escalares, listas y objetos;
- exige un objeto `services` no vacío.

No se interpolan variables del entorno del servidor durante esta fase.

## 3. Análisis estático

### Elementos bloqueados

El módulo no se genera cuando aparecen elementos que necesitan estudio manual:

| Elemento | Motivo |
|---|---|
| `include`, `extends` | Pueden cargar otros archivos no descargados ni revisados. |
| `build` o servicio sin `image` | Requeriría revisar Dockerfile, contexto y código local. |
| `env_file`, `label_file` | Leen archivos externos. |
| `configs`, `secrets` | Pueden depender de archivos o valores externos. |
| `privileged` | Amplía de forma extrema el acceso al host. |
| `devices`, `gpus`, `device_cgroup_rules` | Dan acceso directo a hardware o reglas de dispositivos. |
| `use_api_socket` | Permite controlar el motor de contenedores. |
| Socket de Docker | Equivale prácticamente a control administrativo del host. |
| `volumes_from` | Hereda montajes de otro contenedor. |
| Rutas absolutas | Dependencia no administrada del filesystem del host. |
| `/`, `/etc`, `/proc`, `/sys`, `/run`, `/dev`, etc. | Acceso a zonas sensibles del servidor. |
| `network_mode`, `pid`, `ipc`, `userns_mode`, `uts`, `cgroup` personalizados | Rompen el aislamiento esperado por HomeLab. |
| `provider`, `runtime`, `isolation`, `credential_spec` | Delegan o modifican el modelo de ejecución. |
| `develop` | Puede sincronizar archivos locales de forma implícita. |
| `external_links` | Depende de contenedores ajenos al módulo. |
| `oom_kill_disable` | Puede perjudicar la estabilidad del servidor. |
| Perfiles `unconfined` | Desactivan mecanismos de confinamiento. |
| Tipos de montaje desconocidos | No pueden transformarse de manera fiable. |

Un bloqueo no modifica el servidor. Se presenta el código del problema y el usuario debe estudiar manualmente esa aplicación.

### Elementos que requieren confirmación

Se conservan únicamente tras una respuesta afirmativa:

- capacidades añadidas con `cap_add`;
- `sysctls`;
- grupos suplementarios;
- DNS personalizados;
- dominios de búsqueda DNS;
- entradas `extra_hosts`;
- dirección MAC fijada;
- opciones de seguridad personalizadas que no sean `unconfined`.

### Elementos eliminados automáticamente

- `container_name`, para evitar colisiones;
- puertos publicados, salvo los conservados expresamente;
- `labels`, para impedir integraciones implícitas;
- `links`, por ser un mecanismo heredado;
- `profiles` y `deploy`, porque HomeLab genera un módulo único y reproducible;
- `pull_policy`, porque las versiones se gestionan desde HomeLab;
- configuración de logging original, sustituida por rotación local controlada.

### Hallazgos informativos

- volumen Docker que será convertido a carpeta;
- puerto que será retirado;
- ausencia de healthcheck;
- secreto escrito de forma literal;
- imagen fijada por etiqueta pero no por digest;
- nombre de contenedor fijo;
- etiquetas o enlaces que serán eliminados.

## 4. Clasificación de servicios

El analizador identifica de forma conservadora:

- base de datos;
- caché;
- worker o proceso en segundo plano;
- aplicación general.

La clasificación usa nombre del servicio, imagen y rutas persistentes. No pretende adivinar la arquitectura completa de una aplicación desconocida.

## 5. Clasificación del almacenamiento

Cada montaje persistente recibe:

- identificador único;
- servicio propietario;
- ruta dentro del contenedor;
- clase de datos;
- destino recomendado;
- permiso o prohibición de NAS;
- variable de entorno HomeLab.

Clases:

| Clase | Destino recomendado | NAS permitido |
|---|---|---:|
| `database` | SSD local | No |
| `cache` | SSD local | No |
| `config` | SSD local | No |
| `logs` | SSD local | No |
| `bulk` | NAS | Sí |
| `application` | SSD local | Sí, si el usuario lo decide |

Las bases de datos se fuerzan a local aunque el usuario proporcione `--storage ...=nas`.

## 6. Preguntas al usuario

El asistente utiliza frases sencillas y pregunta solo lo que no puede decidir con seguridad:

1. Nombre corto de la aplicación.
2. Nombre visible y descripción.
3. Página oficial.
4. Acceso:
   - no publicarla;
   - solo desde casa;
   - desde casa y desde Internet.
5. Servicio y puerto de la interfaz principal.
6. SSD o NAS para cada ruta que admita ambas opciones.
7. Variables obligatorias sin valor seguro.
8. Etiqueta estable cuando una imagen usa `latest` o no fija versión.
9. Confirmación individual de cada excepción de seguridad.
10. Estado `draft` o `active`.

HomeLab prepara Pi-hole, DuckDNS, certificados y Nginx Proxy Manager según el tipo de acceso elegido.

## 7. Transformación del Compose

El generador:

- crea un nombre de proyecto estable;
- fija imágenes sin `latest`;
- convierte volúmenes y rutas relativas en bind mounts;
- usa `bind.create_host_path: false`;
- crea una red `backend` interna;
- crea una red `egress` para servicios que necesitan salida;
- conecta únicamente el servicio frontal a la red externa de NPM;
- retira publicaciones directas de puertos;
- añade `init`;
- añade `no-new-privileges`;
- configura reinicio `unless-stopped` salvo que el Compose declare otro valor;
- configura logs locales rotativos;
- elimina nombres de contenedor, etiquetas y enlaces heredados;
- sustituye secretos literales por secretos gestionados;
- genera `.env` mediante el hook seguro de HomeLab.

Los servicios de base de datos y caché solo se conectan a `backend`. Los servicios de aplicación usan `backend` y `egress`. El frontal recibe además `proxy` si se ha elegido acceso LAN o público.

## 8. Archivos generados

```text
apps/<id>/
├── app.json
├── compose.yaml
├── versions.json
├── README.md
├── IMPORT_REPORT.md
├── IMPORT_REPORT.json
└── hooks/
    ├── configure.sh
    ├── backup.sh      # si hay datos persistentes
    └── restore.sh     # si hay datos persistentes
```

### `IMPORT_REPORT.md`

Informe legible con:

- origen y SHA-256;
- acceso elegido;
- clasificación del almacenamiento;
- hallazgos;
- decisiones;
- pasos de revisión;
- límites del análisis automático.

### `IMPORT_REPORT.json`

Versión estructurada para auditoría, pruebas o futuras herramientas.

## 9. Backups y restauración

Cuando existen rutas persistentes se generan hooks conservadores:

1. detener la aplicación;
2. copiar cada ruta declarada;
3. iniciar de nuevo la aplicación;
4. restaurar el arranque incluso si se produce una interrupción.

Este método evita copiar bases de datos mientras están escribiendo, pero no sustituye la documentación oficial. Algunas aplicaciones necesitan dumps, snapshots o comandos específicos. El informe lo recuerda expresamente y el módulo debe revisarse antes de considerarse oficial.

## 10. Validación y activación

La generación se realiza en una carpeta temporal. Antes de mover el módulo al catálogo se ejecuta el mismo cargador y validador usado por las aplicaciones oficiales.

Si la validación falla:

- se elimina la carpeta temporal;
- no queda un módulo parcial;
- no se toca el catálogo existente;
- no se inicia ningún contenedor.

Flujo recomendado:

```bash
homelab import-compose URL
homelab validate-app ID
homelab test-app ID local
homelab test-app ID hybrid
homelab apps enable ID
homelab plan
homelab apply
```

El comando `--activate` permite generar el manifiesto como activo, pero tampoco instala contenedores. La instalación continúa pasando por plan y aplicación.

## 11. Uso no interactivo

Todas las decisiones pueden proporcionarse por argumentos:

```bash
homelab --non-interactive --yes import-compose URL \
  --app-id photos-app \
  --name "Photos App" \
  --description "Galería familiar" \
  --access lan \
  --proxy-service web \
  --proxy-port 8080 \
  --storage database=local \
  --storage photos=nas \
  --value APP_USER=photos \
  --image-tag web=1.4.2 \
  --accept-risk CUSTOM_SYSCTLS
```

`--dry-run` descarga, analiza y resuelve decisiones, pero no escribe el módulo.

`--json` y `--json-lines` devuelven un resultado estructurado sin mezclar tablas ni colores.

## 12. Qué no puede decidir automáticamente

El importador no afirma conocer:

- la seguridad del código dentro de las imágenes;
- la legitimidad del editor de la imagen;
- el procedimiento perfecto de backup de una aplicación desconocida;
- el significado exacto de cada directorio con nombres ambiguos;
- migraciones entre versiones;
- requisitos de hardware especiales;
- dependencias que no aparecen en el Compose;
- licencias o condiciones de uso;
- compatibilidad real con arquitectura CPU concreta;
- configuraciones de red externas que no aparecen en el Compose.

Cuando aparece una característica que cruza estos límites, se bloquea o se presenta como decisión explícita.

## 13. Pruebas

El importador se prueba sin Docker, NAS ni red reales. La suite cubre:

- archivos locales y remotos;
- redirecciones;
- redes privadas;
- límites de descarga por cabecera y streaming;
- contenido vacío o con tipo incorrecto;
- YAML inválido, profundo, masivo o con exceso de alias;
- todos los bloqueos principales;
- clasificación de servicios y datos;
- puertos cortos y largos;
- secretos y variables;
- decisiones preconfiguradas e interactivas;
- transformación de montajes;
- aislamiento de redes;
- eliminación de etiquetas y puertos;
- generación atómica;
- limpieza tras error;
- validación del módulo;
- CLI humana, JSON y JSON Lines;
- flujo del menú interactivo.

El repositorio mantiene cobertura obligatoria del 100 % de líneas y ramas.

## 14. Referencias técnicas

- Docker Compose - Trust Model: https://docs.docker.com/compose/trust-model/
- Docker Compose - Services reference: https://docs.docker.com/reference/compose-file/services/
- Docker Engine security: https://docs.docker.com/engine/security/
- Docker bind mounts: https://docs.docker.com/engine/storage/bind-mounts/
- Docker daemon socket protection: https://docs.docker.com/engine/security/protect-access/
