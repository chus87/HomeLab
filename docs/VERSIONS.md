# Versiones

Cada módulo separa infraestructura (`app.json`, `compose.yaml`) y versiones (`versions.json`).

El núcleo maneja:

- recomendada;
- seleccionada;
- instalada;
- última estable;
- digest de imagen;
- compatibilidad mínima/máxima.

La última release no se instala automáticamente. Primero se muestra en el plan y se comprueba que sus imágenes existan.

`versions.lock.json` conserva referencias y digest exactos. Los Compose runtime utilizan digest después de la descarga.
