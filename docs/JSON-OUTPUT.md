# Salida JSON y JSON Lines

La selección del formato se realiza una sola vez en la raíz de composición. Los casos de uso devuelven resultados tipados; `HumanPresenter`, `JsonPresenter` y `JsonLinesPresenter` deciden cómo mostrarlos.

## Documento JSON

```bash
homelab --json status
```

Una ejecución correcta produce exclusivamente un documento JSON:

```json
{
  "ok": true,
  "data": {},
  "warnings": [],
  "meta": {}
}
```

Un error conserva un código simbólico estable:

```json
{
  "ok": false,
  "error": {
    "code": "NAS_UNAVAILABLE",
    "message": "El NAS no está disponible",
    "retryable": true,
    "hint": "Ejecuta homelab doctor"
  },
  "warnings": [],
  "meta": {}
}
```

No se mezclan tablas, colores, prompts, prefijos ni trazas sin estructurar. La CLI difiere la escritura hasta disponer del resultado completo.

## JSON Lines

```bash
homelab --json-lines apply
```

Cada línea es un objeto JSON independiente. El resultado final usa `event=result`; los fallos usan `event=error`. Este formato está preparado para que operaciones largas publiquen eventos de progreso sin romper consumidores que procesan la salida línea a línea.

## Compatibilidad

Los nombres de los campos de la envolvente son parte de la interfaz pública. Los datos específicos de cada comando viven en `data`; los consumidores no deben analizar texto de la salida humana.
