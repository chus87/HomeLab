---
title: "NidoOps 6"
subtitle: "Manual sencillo para preparar y cuidar tu servidor doméstico"
lang: es-ES
toc-title: "Índice"
date: "Versión 6.0.0"
---

NidoOps está pensado para que puedas instalar y mantener aplicaciones en tu servidor sin tener que comprender todos los detalles de Docker, redes o Linux.

No es una página web. Se utiliza desde una terminal mediante preguntas, menús y comandos claros.

---

# 1. Qué hace NidoOps

NidoOps puede ayudarte a:

- fijar la dirección IP del servidor;
- montar una carpeta compartida de tu NAS;
- guardar bases de datos y configuración en el SSD local;
- guardar fotos, vídeos y documentos grandes en el NAS;
- elegir e instalar varias aplicaciones;
- decidir si cada aplicación será privada, accesible desde casa o accesible desde Internet;
- crear nombres locales en Pi-hole;
- crear certificados con DuckDNS;
- crear accesos en Nginx Proxy Manager;
- hacer backups en el NAS;
- actualizar Ubuntu una vez por semana;
- reiniciar solo cuando Ubuntu indique que es necesario;
- estudiar aplicaciones nuevas a partir de uno o varios archivos Docker Compose.

La idea principal es sencilla:

```text
Preguntar → Explicar → Preparar un plan → Confirmar → Aplicar → Comprobar
```

NidoOps no debería cambiar nada importante sin enseñártelo antes.

---

# 2. Qué no hace

NidoOps no configura tu router.

Tampoco considera seguro cualquier archivo que encuentre en Internet. Cuando estudia una aplicación externa, primero la analiza, te explica los riesgos y genera un borrador. No inicia contenedores durante ese estudio.

---

# 3. Preparación

Necesitas:

- un servidor Ubuntu compatible;
- una cuenta con permisos para utilizar `sudo` cuando sea necesario;
- Docker o permiso para que NidoOps lo prepare;
- acceso a tu NAS si quieres almacenamiento híbrido;
- los datos de DuckDNS y Nginx Proxy Manager si vas a publicar aplicaciones.

Descomprime el proyecto:

```bash
unzip NidoOps-6.0.0.zip
cd NidoOps-6.0.0
chmod +x nidoops
```

Comprueba que la copia está bien:

```bash
./nidoops validate
```

Después inicia el asistente:

```bash
./nidoops guided
```

El comando antiguo `./homelab` continúa funcionando para no romper instalaciones anteriores.

---

# 4. El asistente inicial

El asistente te acompaña paso a paso. Puedes cerrarlo y continuar más tarde.

## Diagnóstico inicial

NidoOps revisa:

- configuración existente;
- Docker;
- NAS;
- estado interno;
- aplicaciones conocidas;
- backups;
- tareas pendientes.

Si encuentra un problema, intenta explicarlo con palabras sencillas y propone una acción.

## Administración

Te pide los datos mínimos necesarios para crear carpetas, permisos y avisos coherentes.

## Red

Puede preparar una IP fija. Antes de guardarla muestra el cambio propuesto.

Comprueba cuidadosamente:

- dirección IP;
- máscara;
- puerta de enlace;
- servidores DNS;
- interfaz de red.

## NAS

Puedes elegir NFS o SMB.

NidoOps comprueba:

- que la carpeta remota existe;
- que puede montarse;
- que se puede escribir cuando sea necesario;
- que el montaje sea persistente;
- que las aplicaciones no arranquen antes que el almacenamiento.

Si no tienes NAS, puedes trabajar solo con el SSD.

## Almacenamiento

NidoOps utiliza tres ideas:

### SSD local

Es rápido y adecuado para:

- bases de datos;
- configuración;
- índices;
- cachés importantes;
- archivos pequeños de uso frecuente.

### NAS

Es adecuado para:

- fotos;
- vídeos;
- documentos;
- bibliotecas grandes;
- backups.

### Modo híbrido

Mantiene la base de datos en el SSD y coloca los datos grandes en el NAS.

Ejemplo con una aplicación de fotos:

```text
Base de datos → SSD
Miniaturas e índices → SSD
Fotos y vídeos → NAS
Backup → NAS
```

NidoOps no coloca bases de datos en el NAS salvo que una futura aplicación tenga una estrategia estudiada expresamente.

## Aplicaciones

Puedes elegir una o varias. NidoOps añade las dependencias necesarias.

Las aplicaciones incluidas se han estudiado individualmente. Cada módulo declara:

- imágenes;
- versiones;
- rutas;
- almacenamiento;
- redes;
- healthchecks;
- backup;
- restauración;
- acceso local o público.

## Cómo se accede a una aplicación

Para cada aplicación puedes elegir:

1. **No publicar:** solo funciona internamente.
2. **Desde casa:** accesible únicamente desde la red local.
3. **Desde casa y desde Internet:** accesible local y públicamente.

Cuando eliges acceso local, NidoOps puede crear el nombre en Pi-hole y el Proxy Host en Nginx Proxy Manager.

Cuando eliges acceso público, también puede actualizar DuckDNS y preparar el certificado.

## Plan final

Antes de aplicar, verás:

- carpetas que se crearán;
- aplicaciones que se instalarán;
- imágenes y versiones;
- rutas del SSD y del NAS;
- dominios;
- backups;
- temporizadores;
- acciones que requieren permisos elevados.

Puedes volver atrás o cancelar.

---

# 5. Menú y comandos básicos

Abre el menú:

```bash
./nidoops menu
```

Resumen rápido:

```bash
./nidoops status
```

Diagnóstico detallado:

```bash
./nidoops doctor
```

Ver aplicaciones:

```bash
./nidoops apps list
```

Preparar un plan:

```bash
./nidoops plan
```

Aplicar un plan:

```bash
./nidoops apply
```

Crear backups:

```bash
./nidoops backup
```

NidoOps también dispone de salida JSON para automatizaciones, pero no necesitas utilizarla para el uso normal.

---

# 6. Backups

NidoOps puede utilizar:

- copia mediante archivos;
- Restic cifrado y deduplicado.

El destino habitual con NAS es:

```text
NAS/dockers/backups/
```

Antes de registrar un backup como correcto, NidoOps comprueba su integridad.

Para aplicaciones importadas puede detectar:

- PostgreSQL;
- MySQL o MariaDB;
- MongoDB;
- SQLite;
- datos generales.

Cuando reconoce una base de datos propone una copia consistente. Aun así, revisa siempre el informe de la aplicación porque algunos fabricantes recomiendan procedimientos especiales.

---

# 7. Actualizaciones y reinicios

NidoOps puede crear una tarea semanal para:

1. hacer un backup;
2. actualizar la lista de paquetes;
3. instalar actualizaciones de Ubuntu;
4. comprobar si el sistema solicita un reinicio;
5. reiniciar únicamente si es necesario.

Puedes revisar las tareas con:

```bash
./nidoops timers
```

---

# 8. Importar una aplicación externa

Esta es la función más avanzada de NidoOps 6.

Puedes darle un archivo local:

```bash
./nidoops import-compose ./compose.yaml
```

O una URL HTTPS:

```bash
./nidoops import-compose https://ejemplo.org/compose.yaml
```

NidoOps no instala inmediatamente la aplicación.

## Qué hace primero

1. Descarga o abre el archivo con límites.
2. Comprueba que el YAML sea válido.
3. Identifica servicios, imágenes, puertos, redes y montajes.
4. Busca bases de datos, cachés y datos grandes.
5. Detecta permisos especiales.
6. Te pide los archivos adicionales que falten.
7. Te pregunta qué decisiones quieres tomar.
8. Genera un módulo en borrador.

## Resultado

```text
apps/mi-aplicacion/
|-- compose.yaml
|-- app.json
|-- versions.json
|-- env.example
|-- IMPORT_REPORT.md
|-- IMPORT_REPORT.json
|-- IMPORT_SNAPSHOT.json
|-- BACKUP_STRATEGIES.json
|-- external/
`-- hooks/
```

El borrador no se instala hasta que lo valides, pruebes y actives.

---

# 9. Aplicaciones que utilizan `.env`

Muchas aplicaciones guardan su configuración en un fichero `.env` o utilizan `env_file`.

NidoOps ya los reconoce.

## Qué te pedirá

Verás un mensaje parecido a este:

```text
Esta aplicación necesita estos ficheros:

  • .env
  • database.env

Déjalos en la carpeta env de la aplicación y continúa cuando estén listos.
```

La ubicación normal es:

```text
carpeta-de-ejecución/mi-aplicacion/env/
```

Por ejemplo:

```text
mi-aplicacion/env/.env
mi-aplicacion/env/database.env
```

## Qué comprueba

NidoOps verifica:

- que los ficheros obligatorios existen;
- que no son enlaces simbólicos;
- que no salen de la carpeta permitida;
- que no son demasiado grandes;
- que se pueden leer como UTF-8;
- que las variables tienen nombres válidos;
- que los permisos no dejan contraseñas visibles para otros usuarios.

## Qué no hace

No copia tus contraseñas ni tokens dentro del repositorio.

El módulo contiene `env.example`, que muestra los nombres necesarios pero deja los valores vacíos:

```dotenv
DATABASE_USER=
DATABASE_PASSWORD=
APP_SECRET=
```

## Orden de los valores

NidoOps lee primero tus ficheros y aplica después los valores que administra, como las rutas y redes. Esto evita que un `.env` antiguo cambie accidentalmente una ruta del SSD, del NAS o del proxy.

---

# 10. Archivos de configuración, secretos y builds

Una aplicación puede necesitar:

- archivos de configuración;
- secretos de Compose;
- un Dockerfile;
- un contexto de build;
- varios Compose;
- perfiles para GPU o hardware especial.

NidoOps te pedirá que dejes los archivos en una carpeta de estudio.

Los archivos públicos se pueden copiar al borrador después de comprobar su integridad.

Los secretos no se copian. Deben permanecer en la carpeta `env` de ejecución.

Si dos archivos producirían el mismo nombre, NidoOps se detiene y te pide resolverlo. También se detiene si un archivo cambia mientras se está copiando.

---

# 11. Aplicaciones especiales y riesgos

NidoOps no bloquea automáticamente una aplicación solo porque sea especial.

Puede preguntarte por:

- modo privilegiado;
- acceso a dispositivos;
- GPU;
- socket de Docker;
- red del host;
- capacidades Linux;
- montajes absolutos;
- procesos o memoria compartida con el host.

Ejemplo:

```text
Esta aplicación solicita acceso al socket de Docker.

Este permiso le permitiría controlar otros contenedores.
¿Qué quieres hacer?

1. Eliminarlo
2. Conservarlo bajo mi responsabilidad
3. Dejarlo para revisión manual
4. Cancelar
```

La decisión queda guardada con una huella del contenido exacto.

Si una actualización cambia ese permiso, NidoOps vuelve a preguntar. No reutiliza una autorización antigua para un valor diferente.

## Cuándo no permite continuar

NidoOps sí se detiene ante errores que no representan una necesidad legítima de la aplicación:

- YAML corrupto;
- archivo que intenta salir de la carpeta permitida;
- enlace simbólico peligroso;
- archivo modificado durante la copia;
- caché alterada;
- descarga que intenta acceder a direcciones internas;
- contenido imposible de interpretar con seguridad.

---

# 12. Varios Compose y perfiles

Algunas aplicaciones incluyen archivos separados:

```text
compose.yaml
compose.production.yaml
compose.gpu.yaml
```

Puedes combinarlos:

```bash
./nidoops import-compose compose.yaml \
  --override compose.production.yaml \
  --override compose.gpu.yaml \
  --profile gpu
```

NidoOps muestra qué servicios quedan activos y registra el orden de los archivos.

---

# 13. Continuar una importación más tarde

Puedes asignar un nombre a la sesión:

```bash
./nidoops import-compose compose.yaml --session-id fotos
```

Si te falta un `.env`, un secreto o una decisión, cierra el asistente.

Después continúa:

```bash
./nidoops import-compose compose.yaml --session-id fotos --resume
```

NidoOps comprobará que el Compose no ha cambiado desde que se guardó la sesión.

---

# 14. Actualizar una aplicación importada

Cuando el proyecto original publique otro Compose:

```bash
./nidoops refresh-compose mi-aplicacion nuevo-compose.yaml
```

NidoOps compara:

- servicios;
- imágenes;
- puertos;
- redes;
- montajes;
- variables;
- permisos;
- riesgos.

Las decisiones que continúan siendo exactamente iguales pueden reutilizarse.

Las decisiones cuyo contenido haya cambiado vuelven a preguntarse.

El resultado es otro borrador. La aplicación activa no se reemplaza automáticamente.

---

# 15. Revisar y activar el borrador

Ejecuta:

```bash
./nidoops validate-app mi-aplicacion
./nidoops test-app mi-aplicacion local
./nidoops test-app mi-aplicacion hybrid
```

Lee también:

```text
apps/mi-aplicacion/IMPORT_REPORT.md
```

Cuando estés conforme:

```bash
./nidoops apps enable mi-aplicacion
./nidoops plan
./nidoops apply
```

No actives un módulo que indique decisiones manuales pendientes.

---

# 16. Consejos de seguridad

- No copies secretos dentro de `apps/`.
- Protege los ficheros `.env` con permisos para tu usuario.
- Utiliza etiquetas de imagen concretas.
- Revisa especialmente `privileged`, dispositivos, GPU y socket de Docker.
- Conserva backups antes de actualizar.
- Lee la documentación oficial de la aplicación importada.
- Comprueba el plan antes de aplicarlo.
- Ejecuta `nidoops doctor` después del primer despliegue.

---

# 17. Consejos de velocidad y estabilidad

- Mantén las bases de datos en SSD.
- Utiliza el NAS para datos grandes y backups.
- Evita montar el NAS sobre una red inestable.
- No concedas más permisos de los necesarios.
- Mantén versiones concretas de imágenes.
- Actualiza una aplicación cada vez cuando sea crítica.
- Comprueba los backups periódicamente.

NidoOps utiliza caché por contenido para evitar descargar y estudiar varias veces el mismo Compose. Los secretos y `.env` no entran en esa caché.

---

# 18. Si algo falla

Resumen:

```bash
./nidoops status
```

Diagnóstico detallado:

```bash
./nidoops doctor
```

Validar configuración:

```bash
./nidoops config validate
```

Validar catálogo:

```bash
./nidoops catalog validate
```

Ver operaciones recientes:

```bash
./nidoops operations list
```

Los errores incluyen un código, una explicación y, cuando es posible, una acción recomendada.

---

# 19. Dónde guarda NidoOps sus datos

Para mantener compatibilidad con instalaciones anteriores, algunas rutas internas conservan el nombre histórico `homelab`:

```text
~/.config/homelab/
~/.local/state/homelab/
/opt/homelab-installer/
```

Esto es normal. El nombre visible del producto y el comando principal son NidoOps.

Las aplicaciones suelen desplegarse en:

```text
~/dockers/
```

Y los datos grandes o backups pueden ir a:

```text
NAS/dockers/
NAS/dockers/backups/
```

---

# 20. Resumen rápido

Primera preparación:

```bash
./nidoops guided
```

Estado:

```bash
./nidoops status
```

Importar una aplicación:

```bash
./nidoops import-compose compose.yaml
```

Continuar una sesión:

```bash
./nidoops import-compose compose.yaml --session-id nombre --resume
```

Actualizar un módulo importado:

```bash
./nidoops refresh-compose ID nuevo-compose.yaml
```

Preparar cambios:

```bash
./nidoops plan
```

Aplicarlos:

```bash
./nidoops apply
```

Crear backup:

```bash
./nidoops backup
```

Diagnóstico:

```bash
./nidoops doctor
```

---

# 21. La regla más importante

Cuando NidoOps muestre una decisión que no comprendes, elige **dejar el módulo para revisión manual**.

No perderás el trabajo realizado. La sesión y el borrador permiten continuar después de consultar la documentación de la aplicación.
