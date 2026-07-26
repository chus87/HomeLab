# TUI opcional

La interfaz avanzada es opcional y reutiliza `HomelabApplication`, sus casos de uso, modelos y repositorios. No importa handlers de CLI ni ejecuta `homelab` mediante subprocess. La versión actual proporciona un controlador headless completo y una carcasa Textual navegable; la conexión visual de todas las acciones a pantallas especializadas todavía no está terminada.

## Instalación y ejecución

```bash
python -m pip install 'homelab-installer[tui]'
homelab tui
```

Sin el extra, el resto del proyecto continúa funcionando y `homelab tui` devuelve un error `MISSING_DEPENDENCY` con el comando de instalación recomendado.

## Estructura

```text
tui/
├── app.py
├── controller.py
├── screens/
├── widgets/
├── presenters/
├── prompts/
└── state/
```

`TuiController` es independiente de Textual y concentra navegación, confirmaciones, progreso, cancelación y acceso a los casos de uso. Esto permite probar estado, doctor, aplicaciones, versiones, plan, apply, operaciones, backups, dominios, runtime y configuración sin Docker, NAS ni red reales.

Las acciones destructivas exigen confirmación. El estado de la interfaz impide dos operaciones simultáneas y conserva el último mensaje de éxito o error.
