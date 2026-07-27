# HomeLab 5 - Manual sencillo

## Para qué sirve

HomeLab te ayuda a preparar y mantener aplicaciones domésticas en un servidor con Docker. La idea es que puedas elegir qué quieres instalar sin tener que editar a mano muchos archivos.

Puede ayudarte a:

- fijar la dirección IP del servidor;
- montar una carpeta del NAS;
- guardar las bases de datos en el SSD;
- guardar fotos, vídeos y documentos grandes en el NAS;
- elegir aplicaciones;
- decidir si cada aplicación se abre solo en casa o también desde Internet;
- crear nombres locales con Pi-hole;
- preparar certificados con DuckDNS;
- crear accesos en Nginx Proxy Manager;
- hacer copias de seguridad;
- actualizar Ubuntu una vez por semana;
- reiniciar únicamente cuando Ubuntu lo pida;
- estudiar un Docker Compose externo antes de incorporarlo.


## La idea más importante

HomeLab no cambia el servidor de golpe.

Primero pregunta, después enseña un plan y solo aplica los cambios cuando lo confirmas.

```text
Preguntas -> Plan -> Confirmación -> Cambios -> Comprobación final
```

## Primera ejecución

Desde la carpeta del proyecto:

```bash
./homelab guided
```

El asistente te acompaña paso a paso. Puedes cerrar y continuar más tarde.

## Qué te preguntará

### Datos del administrador

Te pedirá información básica para crear rutas y permisos coherentes.

### Red

Podrá ayudarte a fijar la IP del servidor. Antes de guardar nada te mostrará la configuración propuesta.

### NAS

Podrás montar una carpeta compartida mediante NFS o SMB. Si no tienes NAS, HomeLab puede trabajar solo con el SSD.

### Almacenamiento

Las opciones se explican de forma sencilla:

- **SSD local:** más rápido, adecuado para bases de datos y configuración.
- **NAS:** adecuado para fotos, vídeos, documentos y datos grandes.
- **Híbrido:** usa ambos de forma automática según el tipo de dato.

Las bases de datos no se colocan en el NAS.

### Aplicaciones

Puedes elegir una o varias. HomeLab añade automáticamente las dependencias necesarias.

### Acceso

Para cada aplicación puedes elegir:

1. No publicarla.
2. Abrirla solo desde casa.
3. Abrirla desde casa y desde Internet.

Si eliges acceso local, HomeLab puede crear el nombre en Pi-hole y el acceso en Nginx Proxy Manager.

Si eliges acceso por Internet, también puede usar DuckDNS y preparar el certificado.

### Plan

Antes de instalar, verás una lista de lo que va a cambiar. Si algo no te convence, puedes volver atrás.

## Menú principal

Ejecuta:

```bash
./homelab
```

Verás categorías en lugar de una lista enorme. La opción más sencilla es:

```text
G) Preparar o revisar todo paso a paso
```

## Saber si todo está bien

```bash
homelab status
```

Muestra un resumen corto.

```bash
homelab doctor
```

Hace una revisión detallada y explica qué puedes hacer si encuentra un problema.

## Copias de seguridad

Para copiar todas las aplicaciones:

```bash
homelab backup
```

Para una sola:

```bash
homelab backup immich
```

Antes de restaurar, HomeLab comprueba la copia y protege el estado actual.

## Tareas semanales

```bash
homelab timers
```

Prepara:

- copias automáticas;
- actualización semanal de Ubuntu;
- reinicio solo si Ubuntu indica que hace falta;
- comprobación periódica del NAS;
- actualización de DuckDNS cuando esté activado.

## Incorporar una aplicación externa

### Qué necesitas

Una URL HTTPS que apunte a un archivo `compose.yaml` o `docker-compose.yml`, o una ruta local a ese archivo.

Ejemplo:

```bash
homelab import-compose https://ejemplo.org/docker-compose.yml
```

También puedes abrir el menú y elegir **Incorporar una aplicación desde un Compose**.

### Qué ocurre primero

HomeLab descarga el archivo y lo estudia. En esta fase:

- no inicia contenedores;
- no crea carpetas de datos;
- no toca Docker;
- no cambia Pi-hole;
- no cambia Nginx Proxy Manager;
- no instala nada.

### Qué revisa

Busca, entre otras cosas:

- imágenes y versiones;
- bases de datos;
- carpetas persistentes;
- puertos;
- secretos;
- acceso al hardware;
- permisos especiales;
- rutas del servidor;
- acceso al motor Docker;
- otros archivos que el Compose intente cargar.

### Los tres tipos de resultado

#### Información

Es algo que HomeLab sabe transformar, por ejemplo un volumen Docker que pasará a ser una carpeta normal.

#### Conviene revisar

Es una excepción que puede ser válida, pero necesita tu confirmación, por ejemplo una capacidad adicional.

#### Necesita estudio manual

HomeLab se detiene. No genera el módulo porque hacerlo automáticamente no sería seguro.

Ejemplos:

- contenedor privilegiado;
- acceso al socket de Docker;
- montaje de `/etc` o `/dev`;
- construcción de una imagen desde un Dockerfile;
- lectura de archivos externos;
- uso de dispositivos o GPU;
- herencia de volúmenes de otro contenedor.

### Las preguntas

Si no hay bloqueos, HomeLab preguntará:

- cómo quieres llamar a la aplicación;
- dónde guardar cada grupo de datos;
- desde dónde quieres acceder;
- cuál es el servicio web principal;
- qué versión usar cuando aparece `latest`;
- si aceptas una excepción concreta.

### SSD o NAS

HomeLab intenta reconocer el tipo de dato:

- bases de datos y cachés: SSD obligatorio;
- configuración: SSD recomendado;
- fotos, vídeos y documentos: NAS recomendado;
- carpetas ambiguas: te pregunta.

### Resultado generado

El nuevo módulo queda en:

```text
apps/NOMBRE-DE-LA-APLICACION/
```

Incluye un informe llamado:

```text
IMPORT_REPORT.md
```

Léelo antes de activar la aplicación.

### Borrador o aplicación disponible

Por defecto se crea como borrador. Un borrador no aparece como una aplicación lista para instalar.

Cuando lo hayas revisado:

```bash
homelab validate-app NOMBRE
homelab test-app NOMBRE local
homelab test-app NOMBRE hybrid
homelab apps enable NOMBRE
homelab plan
homelab apply
```

### Importante sobre las copias

HomeLab genera una copia conservadora: detiene la aplicación, copia sus carpetas y vuelve a iniciarla.

Para una aplicación nueva debes comprobar en su documentación oficial si necesita además un comando especial de exportación o un dump de base de datos.

## Qué significa cada palabra

### Docker Compose

Archivo que describe los contenedores de una aplicación y cómo se conectan.

### Contenedor

Proceso aislado que ejecuta una parte de la aplicación.

### SSD local

Disco rápido conectado directamente al servidor.

### NAS

Almacenamiento compartido por red.

### Pi-hole

Servicio que puede asociar un nombre fácil con la IP del servidor dentro de casa.

### DuckDNS

Servicio que mantiene un nombre de Internet apuntando a tu conexión.

### Nginx Proxy Manager

Servicio que recibe una dirección web y la envía al contenedor correcto.

### Certificado

Permite abrir una dirección mediante HTTPS.

### Plan

Lista previa de cambios. Ver un plan no modifica el servidor.

### Borrador

Aplicación generada pero todavía no aprobada para instalar.

## Problemas habituales

### No encuentra el NAS

Ejecuta:

```bash
homelab nas
homelab doctor
```

Comprueba que el NAS esté encendido y que la carpeta compartida sea accesible.

### Una aplicación no arranca

```bash
homelab status
homelab doctor
homelab operations list
```

No borres carpetas manualmente antes de leer el diagnóstico.

### Una importación queda bloqueada

No es un error del asistente. Significa que el Compose utiliza una opción que no se puede transformar de forma fiable.

Lee el código del bloqueo en el informe y estudia la documentación oficial de esa aplicación.

### Elegí algo incorrecto

Antes de aplicar, vuelve atrás y genera otro plan. Si la operación ya empezó y se interrumpió, usa el historial para continuar o deshacer de forma controlada.

## Recomendación final

Para el uso diario bastan cuatro comandos:

```bash
homelab status
homelab doctor
homelab backup
homelab guided
```

Y para incorporar una aplicación nueva:

```bash
homelab import-compose URL
```

HomeLab debe ayudarte a decidir, no obligarte a entender todos los detalles internos de Docker.
