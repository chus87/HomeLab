# Añadir un comando

1. Añade un único `CommandSpec` en `command_registry.py` con nombre, descripción, categoría, configurador del parser, ejemplos, permisos y códigos de salida.
2. Implementa un adaptador fino en `commands/` y regístralo en `cli_dispatch.py`.
3. No crees listas independientes para parser, ayuda, documentación o autocompletado. Si el comando debe aparecer en el menú, añade temporalmente su acción a `_MENU_ACTIONS` hasta que ese registro de invocaciones se elimine.
4. Regenera la documentación con `nidoops docs` o `make docs`.
5. Prueba salida humana, JSON, JSON Lines, modo no interactivo y política de privilegios.

El registro es la fuente para parser, ayuda agrupada, documentación, autocompletado, categorías del menú y listado de capacidades. Las funciones concretas del menú mantienen por compatibilidad un registro de invocaciones separado.
