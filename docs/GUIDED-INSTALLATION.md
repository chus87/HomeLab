# Asistente guiado

El asistente utiliza `PromptPort`, llama a la fachada de aplicación y admite entradas simuladas mediante `ScriptedPrompt`. En una terminal real usa preguntas sencillas, explica las consecuencias y conserva valores seguros en modo no interactivo.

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

## Tono de las preguntas

El asistente evita términos internos cuando existe una forma más clara de explicarlos. Por ejemplo, muestra «instalación permanente» en lugar de «runtime», «continuar una operación interrumpida» en lugar de «resume» y «deshacer cambios» cuando el contexto permite evitar «rollback». Los códigos técnicos se conservan en JSON, logs e informes para no perder precisión.
