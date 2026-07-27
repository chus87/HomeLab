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
- [ ] `nidoops self verify` y rollback del runtime.
- [ ] Dominios LAN y públicos.

## Documentación

- [ ] `nidoops docs` ejecutado.
- [ ] README actualizado.
- [ ] Módulos nuevos documentados.
- [ ] Notas de release escritas.

## Cadena de suministro

- [ ] `make verify-locks` correcto.
- [ ] Todas las acciones externas usan SHA completo.
- [ ] `make sbom` no produce diferencias inesperadas.
- [ ] `pip-audit`, CodeQL, Trivy y Gitleaks correctos o excepciones documentadas.
- [ ] La versión del tag coincide con `VERSION`.

## Paquete

- [ ] `make package` correcto.
- [ ] ZIP extraído y validado desde limpio.
- [ ] TAR.GZ extraído y validado desde limpio.
- [ ] SHA-256 comprobados.
- [ ] `RELEASE-MANIFEST.json` correcto.
- [ ] Permisos ejecutables conservados.
- [ ] SBOM CycloneDX y SPDX publicados con checksum.
- [ ] Procedencia in-toto generada y verificada.
- [ ] Construcción repetida con artefactos byte a byte idénticos.

## Publicación

- [ ] Tag `vX.Y.Z`.
- [ ] Archivos ZIP/TAR.GZ, SBOM, procedencia y sumas adjuntos.
- [ ] Attestations de GitHub disponibles para ZIP y TAR.GZ.
- [ ] Cambios incompatibles destacados.
- [ ] Migraciones explicadas.
