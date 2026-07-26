# Estrategia de pruebas

La validación del proyecto se divide en varias capas. Ninguna capa sustituye a las siguientes: las pruebas estáticas encuentran errores de contrato, las pruebas de resiliencia fuerzan fallos y las pruebas con infraestructura real comprueban el comportamiento del servidor definitivo.

## Comandos principales

```bash
make syntax
make test-unit
make test-coverage
make test-resilience
make test-modules
make validate
make supply-chain
```

`make validate` es la comprobación oficial antes de empaquetar. Ejecuta sintaxis, esquemas, catálogo, enlaces de documentación, higiene del repositorio, cobertura Python, simulaciones de módulos y una ejecución limpia de la CLI.

## Umbral de cobertura

La cobertura combinada mínima global es del **100 %**, con cobertura de ramas activada. No se utiliza como sustituto de pruebas significativas: las operaciones destructivas y de recuperación deben tener escenarios de éxito, fallo y rollback aunque el porcentaje global ya se cumpla.

Las áreas de mayor riesgo son:

- `operations/apply/executor.py`;
- `operations/backup.py`;
- `operations/restore.py`;
- `operations/domains/manager.py`;
- `operations/history.py`;
- `planning/planner.py`;
- `storage.py`;
- `runner.py`;
- `self_runtime.py`.


## Pruebas de mutación

`make mutation` ejecuta `tools/run_mutations.py`, un runner determinista sin dependencias externas. La campaña base aplica 30 mutaciones reales sobre migraciones, validación, unidad de trabajo y planificación, restaura cada fuente incluso cuando falla pytest y exige que no sobreviva ninguna mutación. El objetivo obligatorio es un **mutation score del 100 % en esa campaña crítica**.

`pyproject.toml` conserva además la configuración de Mutmut para campañas ampliadas cuando la herramienta esté instalada. Las mutaciones sobrevivientes deben convertirse en pruebas de comportamiento o documentarse como equivalentes; nunca se corrigen alterando la funcionalidad para satisfacer la herramienta.

## Pruebas de resiliencia

`make test-resilience` ejecuta las regresiones de integridad, tolerancia a fallos, planes persistentes, historial, reanudación y rollback. La suite completa añade los contratos de seguridad de contenedores y cadena de suministro. La matriz de instalación fuerza fallos en estos límites:

1. precheck;
2. validación de Compose;
3. hook `configure`;
4. hook `pre_apply`;
5. hook `pre_install`;
6. descarga de imágenes;
7. generación del lock de imágenes;
8. despliegue;
9. healthcheck;
10. hook `post_install`;
11. hook `post_apply`;
12. escritura de `versions.lock.json`;
13. escritura del estado SQLite.

En cada punto se comprueba que vuelven al estado anterior:

- `config.json`;
- `versions.lock.json`;
- SQLite;
- secretos;
- ficheros del proyecto;
- almacenamiento creado durante la operación.

También se prueban restauraciones filesystem reales con:

- restauración correcta;
- fallo del hook y rollback desde backup de seguridad;
- fallo simultáneo de restauración y rollback;
- fallo de healthcheck;
- modo `--verify-only`;
- manipulación de contenido y checksums.

## Secretos y diagnósticos

Las pruebas verifican que no aparezcan secretos en:

- salida de consola;
- logs JSONL;
- trazas de excepciones;
- comandos externos;
- errores HTTP;
- cabeceras `Authorization`;
- query strings;
- JSON y ficheros dotenv.

Todo cambio en logging, HTTP, hooks o ejecución de procesos debe incorporar un caso de regresión con un valor secreto reconocible.

## Compose

Cada módulo se prueba en modo local e híbrido. La simulación:

- ejecuta el hook `configure`;
- renderiza todas las variables;
- analiza el YAML resultante;
- comprueba rutas locales/NAS;
- valida contratos de imágenes, binds y almacenamiento de bases de datos.

Cuando el comando `docker compose` está disponible, también ejecuta:

```bash
docker compose --env-file .env -f compose.yaml config --quiet
```

Esta comprobación no necesita arrancar contenedores ni acceder al daemon.

## systemd

Las unidades generadas se validan con `systemd-analyze verify` cuando la herramienta está disponible. Las pruebas incluyen rutas de configuración con espacios y caracteres `%` para detectar errores de quoting o expansión de especificadores.

## NAS

Las pruebas controladas verifican:

- ausencia del montaje;
- tipo de filesystem incorrecto;
- sentinela ausente, directorio o enlace simbólico;
- raíz fuera del montaje;
- espacio libre insuficiente;
- creación y eliminación de la sonda de escritura;
- rechazo de rutas instaladas cuando desaparece el NAS.

Una prueba simulada no puede garantizar el comportamiento de un servidor NFS/SMB real. Antes de producción deben probarse desconexión, reconexión, permisos, ACL, latencia y falta de espacio contra el NAS definitivo.

## Infraestructura real pendiente

Estas verificaciones requieren un entorno dedicado y no forman parte de la suite local obligatoria:

- despliegue de los ocho stacks;
- migraciones reales entre versiones;
- backup y restore de PostgreSQL/MariaDB/Redis;
- emisión de certificados en Nginx Proxy Manager;
- actualización de Pi-hole y DuckDNS;
- desconexión física del NAS;
- reinicio completo mediante systemd;
- recuperación en un servidor vacío.

Los resultados de estas pruebas deben registrarse en una checklist de release, indicando versiones de Ubuntu, Docker, NAS y aplicaciones utilizadas.

## Seguridad operativa

Las pruebas de seguridad operativa verifican:

- `init`, `no-new-privileges`, memoria y PIDs en todos los servicios;
- ausencia de puertos publicados en bases de datos y cachés;
- redes internas de datastores;
- bind seguro del puerto 81 de Nginx Proxy Manager;
- ausencia de `privileged`, D-Bus y `NET_ADMIN` en los Compose base;
- generación y retirada determinista de `compose.features.yaml`;
- orden de combinación base → funciones → lock de imágenes;
- cambio de checksum y acción `reconfigure` al variar una función;
- backup previo, `autoremove` opt-in, reinicio condicional y diagnóstico postarranque.

## Cadena de suministro

Las pruebas de cadena de suministro verifican:

- pins exactos y hashes SHA-256 en ambos locks;
- inclusión completa de dependencias directas y transitivas;
- instalación con `--require-hashes`, `--only-binary` y `--no-deps`;
- SHA completo y comentario de versión en todas las GitHub Actions;
- generación determinista de SBOM CycloneDX 1.6 y SPDX 2.3;
- inventario de dependencias Python e imágenes Compose;
- correspondencia exacta entre paquete, manifiesto y checksums;
- procedencia cuyos subjects coinciden con los artefactos reales;
- matriz CI de Python y workflows de seguridad.

Los análisis de vulnerabilidades necesitan red y bases externas actualizadas. Por ello `pip-audit`, Trivy, CodeQL y Gitleaks se ejecutan en GitHub Actions y no forman parte de una validación local sin conectividad.


## Higiene del árbol

La validación rechaza cachés, bytecode, informes temporales, manifiestos, SBOM y checksums en la raíz. Los artefactos generados se mantienen fuera del árbol fuente durante la validación y se eliminan antes de construir el ZIP del repositorio. Las pruebas se nombran por el comportamiento que cubren, no por iteraciones internas de desarrollo.
