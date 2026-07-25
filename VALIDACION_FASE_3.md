# HomeLab — Validación de la fase 3

Fecha: 25 de julio de 2026

## Entorno

- Python 3.13.5.
- `systemd-analyze` disponible.
- Sin daemon ni cliente Docker.
- Sin NAS, Pi-hole, Nginx Proxy Manager, DuckDNS o servidor Ubuntu dedicado.
- Ruff, Mypy, Yamllint y ShellCheck no instalados en el entorno.

## Validaciones ejecutadas

Se inició la validación oficial con `make validate`. El entorno de ejecución externo agotó su límite mientras entraba en la comprobación de CLI limpia, después de completar pruebas y simulaciones. Para obtener un resultado inequívoco se repitió directamente la suite integral:

```bash
TEST_TIMEOUT=120 timeout --signal=TERM --kill-after=10s 240s ./tests/validate.sh all
```

## Resultados

- Sintaxis de todos los scripts Bash: correcta.
- Compilación de Python: correcta.
- Catálogo: 8 aplicaciones activas, 0 borradores.
- JSON Schema y validación del catálogo: correctos.
- Enlaces locales de documentación: correctos.
- 106 pruebas Python: correctas.
- Cobertura global: 62,33 %, superior al mínimo obligatorio del 60 %.
- 16 simulaciones de módulos: correctas.
- CLI limpia con un HOME nuevo: correcta.
- Contratos de seguridad Compose: correctos.
- Generación de overlays de Home Assistant y Pi-hole: correcta.
- Detección de cambios de funciones como `reconfigure`: correcta.
- Scripts de actualización y comprobación posterior: correctos mediante comandos simulados.
- Unidades systemd generadas: verificadas cuando `systemd-analyze` está disponible.

## Comprobaciones no ejecutadas

No ha sido posible comprobar en este entorno:

- `docker compose config` con el binario oficial;
- arranque de contenedores reales;
- compatibilidad en ejecución de `no-new-privileges` con cada imagen;
- límites reales de memoria y PIDs bajo carga;
- DHCP real de Pi-hole;
- Bluetooth, USB, Zigbee o D-Bus real de Home Assistant;
- acceso LAN real al panel 81 de Nginx Proxy Manager;
- actualización APT y reinicio real de Ubuntu;
- recuperación posterior al reinicio;
- comportamiento con NAS real.

## Herramientas no disponibles

La validación oficial emitió avisos, no errores, por ausencia de:

- ShellCheck;
- Ruff;
- Mypy;
- Yamllint.

Estas herramientas forman parte de la CI recomendada y deberán ejecutarse en GitHub Actions o en una estación de desarrollo que las tenga instaladas.

## Pruebas de infraestructura recomendadas

Antes de usar la fase 3 en producción:

1. ejecutar `docker compose config` para los ocho módulos;
2. desplegar primero en una máquina de prueba;
3. comprobar healthchecks y consumo de recursos;
4. activar `hardware-access` y probar hardware real solo si se necesita;
5. activar `dhcp` y probar renovación DHCP solo si Pi-hole prestará ese servicio;
6. confirmar que el puerto 81 solo es accesible desde la IP LAN prevista;
7. ejecutar una actualización controlada sin reinicio;
8. ejecutar otra que requiera reinicio y verificar el servicio postarranque;
9. confirmar que existe un backup válido antes de cada actualización.
