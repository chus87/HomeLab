# Añadir una integración

1. Define DTOs inmutables para petición y respuesta.
2. Valida JSON inválido, campos obligatorios, tipos, enums, tamaños y datos inesperados en la frontera.
3. Expón un protocolo pequeño para el caso de uso.
4. Implementa el adaptador en `integrations/` o `services/` usando `Runner` o el cliente HTTP compartido.
5. Inyecta logger y secretos explícitamente; sanitiza comandos, cabeceras y salida.
6. Prueba éxito, timeout, códigos de error, respuestas truncadas, datos maliciosos y redacción de secretos.

No mantengas una segunda ruta basada en diccionarios cuando exista un DTO para el mismo contrato.
