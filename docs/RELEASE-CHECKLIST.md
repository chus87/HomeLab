# Checklist de publicación

## Código

- [ ] `VERSION` actualizado.
- [ ] `CHANGELOG.md` actualizado.
- [ ] No hay secretos ni datos personales.
- [ ] Todos los módulos activos tienen versión recomendada.
- [ ] No se usa `latest`.
- [ ] Los hooks son idempotentes.
- [ ] Las rutas persistentes tienen fallback local.

## Pruebas

- [ ] `make syntax`, `make test-unit`, `make test-modules` y `make validate` correctos.
- [ ] ShellCheck correcto.
- [ ] Instalación local en VM.
- [ ] Instalación híbrida con NAS.
- [ ] Selección parcial de aplicaciones.
- [ ] Reanudación tras fallo.
- [ ] Backup filesystem y/o Restic verificado.
- [ ] Clave Restic exportada en la prueba.
- [ ] Restauración automática de al menos una aplicación.
- [ ] Pérdida y regreso del NAS.
- [ ] Reinicio del servidor.
- [ ] `homelab self verify` y rollback del runtime.
- [ ] Dominios LAN y públicos.

## Documentación

- [ ] `homelab docs` ejecutado.
- [ ] README actualizado.
- [ ] Módulos nuevos documentados.
- [ ] Notas de release escritas.

## Paquete

- [ ] `make package` correcto.
- [ ] ZIP extraído y validado desde limpio.
- [ ] TAR.GZ extraído y validado desde limpio.
- [ ] SHA-256 comprobados.
- [ ] `RELEASE-MANIFEST.json` correcto.
- [ ] Permisos ejecutables conservados.

## Publicación

- [ ] Tag `vX.Y.Z`.
- [ ] Archivos ZIP/TAR.GZ y sumas adjuntos.
- [ ] Cambios incompatibles destacados.
- [ ] Migraciones explicadas.
