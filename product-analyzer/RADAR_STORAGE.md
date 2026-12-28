# Central Radar: almacenamiento y operación

## Fuente de datos

Central Radar mantiene su catálogo propio en el almacén privado de **Vercel Blob** conectado al proyecto `central-7ykr`. El almacén se llama `central-radar-data`, es privado y está en la región `gru1`.

Neon sigue siendo la base de datos del catálogo de Central. No se utiliza para descubrir, seleccionar ni deduplicar productos del Radar. Después de guardar cada ciclo en Blob, el adaptador `sync_radar_products_to_catalog` copia los candidatos reales al catálogo interno de Neon; los productos parciales se conservan para revisión y solo las ofertas verificadas se publican.

## Estructura

- `radar/catalog.json`: catálogo persistente de productos encontrados por URL.
- `radar/state/latest.json`: última ejecución, resultados por tienda y errores.
- `radar/runs/`: historial de ejecuciones.
- `radar/locks/catalog.json`: bloqueo de escritura para evitar que dos ejecuciones sobrescriban el catálogo al mismo tiempo.

El catálogo conserva productos parciales cuando la tienda solo expone una URL o parte de sus metadatos. Los precios, monedas, imágenes, vendedores, rating y reseñas solo se presentan como verificados cuando tienen procedencia verificable. El descuento anunciado por la tienda se distingue del descuento observado por Radar: el score usa únicamente cambios de precio observados en al menos dos lecturas separadas por dos horas. El score de oportunidad queda como N/D mientras falten métricas necesarias. Cada registro incluye `source_metadata.catalog_sync` con estado `synced`, `failed` o `skipped`; los pendientes y fallidos se reintentan en ciclos posteriores. El backlog previo al adaptador también se drena por lotes, sin depender solo de los productos descubiertos en el ciclo actual.

## Descubrimiento

- Bing RSS es el primer proveedor público.
- DuckDuckGo HTML es el segundo proveedor público.
- La página pública de cada marketplace es el último recurso para obtener el identificador del producto.
- No se usan claves de API de marketplace para descubrir.
- CAPTCHA, verificación humana, errores HTTP y bloqueos se reportan; no se intentan eludir.
- La ejecución automática rota una de las 13 familias de categoría configuradas cada dos horas y distribuye la búsqueda entre hasta seis consultas por categoría, con un máximo objetivo de 50 candidatos por marketplace y ciclo. `/rellenar categoría` permite forzar una categoría. El ciclo completo de las familias configuradas tarda aproximadamente 26 horas.

## Comandos de Telegram

- `/agregar URL`: importa una ficha y la guarda en el Radar, aunque quede pendiente de verificación.
- `/rellenar [categoría]`: descubre productos en Amazon y AliExpress.
- `/buscar término`: busca el catálogo privado del Radar y, si no hay coincidencias, consulta las tiendas.
- `/descubrir categoría|término`: consulta ambas tiendas y guarda los candidatos.
- `/top`: muestra los mejores candidatos almacenados en Radar.
- `/estado`: muestra conteos, última ejecución y errores.

## Programación

Vercel ejecuta `GET /api/v1/radar/cron` cada dos horas. La ruta exige `Authorization: Bearer CRON_SECRET`, descubre por categoría rotativa, persiste en Blob, sincroniza candidatos al catálogo Neon y publica automáticamente las ofertas elegibles. El cron del catálogo continúa separado y revalida los productos ya importados.
