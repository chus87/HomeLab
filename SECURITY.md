# Política de seguridad

No publiques tokens, contraseñas, `.env`, claves Restic ni logs sin revisar.

## Controles

- Núcleo ejecutado como usuario normal.
- Elevación limitada a tareas del sistema.
- Estado SQLite y configuración atómica.
- Secretos con permisos restrictivos y fuera de SQLite.
- Parser `.env` sin ejecución de shell.
- Rutas confinadas a raíces gestionadas.
- Bloqueos de mantenimiento y aplicación.
- Imágenes fijadas por digest.
- Dependencias Python exactas con hashes y wheels binarios obligatorios.
- GitHub Actions fijadas por SHA completo.
- SBOM CycloneDX/SPDX, manifiesto de release, checksums y procedencia in-toto.
- Contenedores con `no-new-privileges`, proceso init y límites configurables de memoria/PIDs.
- Bases de datos y cachés aisladas en redes Docker internas.
- Privilegios excepcionales activados únicamente mediante funciones explícitas del módulo.
- Backup previo a actualización/restauración y rollback.
- Recursos manuales de Pi-hole/NPM preservados.
- Runtime versionado con rollback.

## Responsabilidad del operador

Mantén firewall IPv4/IPv6, SSH con claves, 2FA, SAI y una copia externa cifrada. No expongas Pi-hole ni el puerto 81 a Internet. El panel 81 de Nginx Proxy Manager queda ligado por defecto a la IP LAN configurada o a `127.0.0.1`.

Los hooks se ejecutan con un entorno mínimo y los procesos externos se cancelan por grupo. Los backups verifican el montaje real y Restic nunca se inicializa de forma implícita.

## Informes de vulnerabilidades

No abras una incidencia pública con un secreto o una vulnerabilidad explotable. Utiliza el canal privado de seguridad del repositorio. Incluye versión, módulo afectado, impacto, reproducción mínima y cualquier medida temporal aplicada.

Las alertas automatizadas de CodeQL, pip-audit, Trivy y Gitleaks deben revisarse antes de publicar una release; una alerta no debe silenciarse sin justificación documentada.
