# Central

Central es una plataforma de descubrimiento, verificación, consulta y publicación de ofertas de Amazon y AliExpress. No es una tienda transaccional: no vende productos, no procesa pagos, no administra carritos ni recibe pedidos.

## Objetivo

Reunir en un solo catálogo productos de Amazon y AliExpress con descuentos reales verificados de al menos el 40 %. Cada ficha muestra únicamente los datos entregados por fuentes autorizadas (nombre, marca, descripción, imágenes, galería, precio actual, precio anterior, descuento, categoría, vendedor, variantes y valoraciones cuando estén disponibles).

## Reglas de integridad

El cálculo de elegibilidad exige `precio_anterior` y `precio_actual` verificables:

descuento = (precio_anterior - precio_actual) / precio_anterior * 100

No se publica una oferta si falta alguno de los precios, si el descuento es menor al 40 %, si la moneda/precio está desactualizado o si falta procedencia verificable. No se inventan campos ni se presentan estimaciones como comisiones confirmadas.

## Arquitectura y flujo

- Frontend y panel: Vercel (`central-7ykr.vercel.app`, escaparate y administración).
- API: FastAPI (`app/api.py`) en Vercel Services.
- Worker: Vercel Daemons (revalidación y actualización de catálogo).
- Base de datos: Neon PostgreSQL (las tablas/migraciones históricas de pagos y pedidos quedan solo como archivo).
- Fuentes y canal: conectores/enlaces de Amazon y AliExpress, más Telegram (`@CentralApp_bot`) para recepción y publicación.

## Variables de entorno esperadas

| Variable | Uso | Obligatoria |
| :--- | :--- | :--- |
| `DATABASE_URL` | Conexión a Neon PostgreSQL | Sí |
| `CENTRAL_INGEST_API_KEY` | Autenticación para lotes CLI / ingesta | Sí (si usas ingesta) |
| `TELEGRAM_BOT_TOKEN` | Recepción de enlaces y publicación en Telegram | Si usas el bot |
| `TELEGRAM_CHANNEL_ID` | Canal destino de ofertas elegibles | Si usas el bot |
| `AMAZON_PARTNER_TAG` | Tag de afiliado en URLs de Amazon | Recomendada |
| `ENABLE_TELEGRAM_BOT` | Control de arranque del bot en API/worker | Opcional (`false` en API) |
| `ENABLE_BACKGROUND_WORKER` | Control del worker en procesos HTTP | Opcional (`false` en API) |

## Endpoints principales (FastAPI)

| Método y ruta | Propósito |
| :--- | :--- |
| `GET /publications` | Consulta catálogo/publicaciones y filtros |
| `POST /products/import-url` | Importación individual por URL |
| `POST /products/import-cli` | Ingesta individual desde CLI |
| `POST /products/import-cli/batch` | Ingesta por lotes con credencial |

## Validación y despliegue

- Ejecutar Central CI y CodeQL antes de integrar cambios.
- Validar importación de Amazon y AliExpress, filtro del 40 %, fichas/galería, catálogo administrativo (retiro sin borrar historial y reordenamiento), clics y publicación en Telegram.
- Limpiar residuos de comercio transaccional (como enlaces de Wompi o rutas heredadas de pagos) y no desplegar ni modificar servicios remotos sin autorización explícita.

## Descubrimiento automático de marketplaces

Central Radar busca candidatos públicos de Amazon y AliExpress mediante resultados RSS públicos, sin requerir credenciales de Amazon Creators API ni AliExpress API. Cada enlace encontrado se visita y se valida antes de guardarlo en Neon; si la tienda bloquea la consulta o no expone título, precio, moneda e imagen verificables, el candidato queda sin publicar.

El cron de Vercel ejecuta `/api/v1/pipeline/cron` cada dos horas y rota por las categorías del catálogo. Configura `CRON_SECRET` como variable de entorno en Vercel para proteger la ejecución programada. Telegram permite ejecutar una búsqueda inmediata con `/rellenar` o limitarla con `/rellenar tecnologia`, `/rellenar hogar`, etc. `/buscar término` consulta el catálogo y, si no hay coincidencias, intenta descubrir productos públicos.

La búsqueda pública depende de la indexación y disponibilidad de Bing y de las páginas públicas de cada tienda; no garantiza resultados en cada ciclo. No se inventan precios, descuentos, reseñas ni ventas cuando la fuente no los publica.
