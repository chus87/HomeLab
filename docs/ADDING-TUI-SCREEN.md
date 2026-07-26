# Añadir una pantalla de TUI

1. Registra la pantalla y su descripción en `tui/screens/`.
2. Añade la acción reutilizable a `TuiController` llamando a `HomelabApplication`.
3. Mantén widgets y pantallas libres de lógica de negocio.
4. Usa los presentadores de TUI para transformar resultados tipados.
5. Añade confirmación para acciones destructivas, estado de progreso y cancelación segura.
6. Prueba navegación, resultado, error y ejecución sin infraestructura externa.

Una pantalla no debe importar `commands/`, construir servicios ni ejecutar subprocess para invocar la CLI.
