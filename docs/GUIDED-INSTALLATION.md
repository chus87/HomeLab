# Asistente guiado

El asistente utiliza `PromptPort`, no construye `argparse.Namespace` y admite entradas simuladas mediante `ScriptedPrompt`. Para conservar compatibilidad con los comandos existentes, parte de la orquestación todavía pasa por adaptadores de `commands/`; su migración completa a llamadas directas a `HomelabApplication` queda como deuda técnica explícita. `ConsolePrompt` atiende una terminal real y `NonInteractivePrompt` aplica valores seguros.

## Pasos

1. Diagnóstico inicial.
2. Administración.
3. Red.
4. Almacenamiento.
5. Backups.
6. Aplicaciones.
7. Funciones opcionales.
8. Versiones.
9. Dominios.
10. Revisión del plan.
11. Aplicación.
12. Temporizadores.
13. Diagnóstico final.

El estado persistido contiene únicamente el paso actual y los datos necesarios para reanudar. Un paso completado puede repetirse cuando es idempotente; volver atrás se limita a decisiones que todavía no hayan materializado cambios destructivos.

En entornos no interactivos, ejecutar `homelab` sin subcomando muestra la ayuda y termina limpiamente. Para automatización explícita se usan `--non-interactive` y, cuando proceda, `--yes`.
