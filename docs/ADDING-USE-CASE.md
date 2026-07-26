# Añadir un caso de uso

1. Define una petición y un resultado tipados en `src/homelab/use_cases/`.
2. Recibe protocolos o fábricas concretas; no dependas de `argparse`, Rich, consola o variables globales.
3. Devuelve modelos y lanza errores de aplicación; no imprimas.
4. Añade el caso de uso a `HomelabApplication` y constrúyelo en `composition.py`.
5. Prueba éxito, entradas inválidas, fallos externos, idempotencia y compensación cuando proceda.
6. Expón el nuevo tipo en `use_cases/__init__.py` y documenta la operación.

Un handler debe limitarse a convertir argumentos en una petición, ejecutar el caso de uso, presentar el resultado y traducir el error a código de salida.
