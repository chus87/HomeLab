# HomeLab — Cambios de la fase 3

Fecha: 25 de julio de 2026
Base: resultado acumulativo de la fase 2
Objetivo: seguridad operativa de contenedores y mantenimiento del sistema

## 1. Política común de Docker Compose

Los ocho módulos activos y las cuatro plantillas incorporan:

- `init: true`;
- `security_opt: no-new-privileges:true`;
- límites de memoria configurables mediante variables;
- límites de PIDs configurables;
- ausencia de puertos publicados en bases de datos y cachés.

No se ha impuesto `read_only` ni `cap_drop: ALL` de forma indiscriminada, porque varias imágenes oficiales necesitan escribir en rutas internas o iniciar procesos auxiliares. Estas medidas deberán añadirse módulo a módulo después de pruebas reales.

## 2. Redes internas

- Nginx Proxy Manager: PostgreSQL queda exclusivamente en `npm-internal`, marcada como interna.
- Nextcloud: MariaDB y Redis quedan en `backend`, marcada como interna.
- Immich: PostgreSQL y Valkey quedan exclusivamente en `backend`, marcada como interna.
- Immich Machine Learning utiliza `backend` y una red separada `egress` para descargar modelos sin dar salida directa a los datastores.
- Los servicios web conservan la red externa de proxy cuando necesitan acceso o salida.

## 3. Nginx Proxy Manager

El puerto administrativo 81 deja de escuchar por defecto en `0.0.0.0`.

El hook escribe `NPM_ADMIN_BIND_IP` con la IP LAN configurada. Si la IP todavía no existe, el Compose utiliza `127.0.0.1`. Los puertos 80 y 443 continúan publicados para la función de proxy.

## 4. Privilegios opcionales

### Home Assistant

El Compose base:

- usa `privileged: false`;
- no monta `/run/dbus`;
- conserva la red del host por compatibilidad con descubrimiento local.

La función `hardware-access` genera un overlay `compose.features.yaml` que activa `privileged: true` y monta D-Bus. Está destinada únicamente a Bluetooth, USB/Zigbee u otro hardware que lo requiera.

### Pi-hole

El Compose base no recibe `NET_ADMIN`. La función `dhcp` genera un overlay que añade esa capacidad. El uso DNS normal no necesita la excepción.

## 5. Gestión de funciones

Se añaden:

```bash
homelab apps features APP
homelab apps feature APP FEATURE enable
homelab apps feature APP FEATURE disable
```

Las funciones se validan contra `app.json.security.optional_features`. El hook recibe una lista JSON en entorno mínimo y genera o elimina determinísticamente `compose.features.yaml`.

Docker Compose combina en este orden:

1. `compose.yaml`;
2. `compose.features.yaml`, si existe;
3. `compose.lock.yaml`, si existe.

El checksum persistido combina el checksum del módulo con las funciones activadas. Por tanto, cambiar una función produce una acción `reconfigure`, incluso sin cambiar versión.

## 6. Actualización segura de Ubuntu

`system/system-update.sh` ahora:

1. exige ejecución como root desde systemd;
2. valida usuario, rutas y binario;
3. adquiere el bloqueo de mantenimiento;
4. comprueba el estado de systemd;
5. ejecuta `homelab backup` como usuario normal;
6. ejecuta `apt-get update` y `apt-get upgrade --with-new-pkgs`;
7. no ejecuta `autoremove` salvo `HOMELAB_SYSTEM_AUTOREMOVE=1`;
8. reinicia únicamente cuando existe `/var/run/reboot-required`;
9. si no reinicia, ejecuta `homelab doctor full`;
10. si reinicia, crea un marcador protegido.

`system/post-update-check.sh` conserva el marcador hasta que el diagnóstico posterior al arranque termina con código 0 o 2. En caso de error, el marcador permanece para facilitar la investigación y el reintento de systemd.

## 7. Contrato de módulos

`app.schema.json` exige la sección `security`:

- `no_new_privileges`;
- política `privileged`;
- capacidades base;
- funciones opcionales;
- notas de riesgo.

El cargador valida esta información y rechaza funciones no declaradas.

## 8. Pruebas añadidas

La batería pasa de 90 a 106 pruebas y cubre:

- endurecimiento de todos los servicios;
- redes internas;
- panel NPM no expuesto globalmente;
- ausencia de privilegios base;
- overlays opcionales;
- orden de archivos Compose;
- validación de identificadores y funciones soportadas;
- detección de cambio de checksum;
- backup previo a actualización;
- fallo de backup antes de APT;
- `autoremove` opt-in;
- reinicio condicional;
- diagnóstico posterior y conservación del marcador.

## 9. Compatibilidad

Los módulos se reconfigurarán una vez al aplicar esta fase porque sus Compose y descriptores han cambiado. No se cambian rutas de datos, secretos ni versiones de imágenes.

Las funciones privilegiadas no se activan automáticamente. Un usuario que necesite DHCP de Pi-hole o acceso hardware de Home Assistant debe habilitarlas expresamente y aplicar el plan.
