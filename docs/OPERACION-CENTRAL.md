# Operación y recuperación de Central

## URLs de producción

| Uso | URL |
|---|---|
| Sitio principal | https://central-7ykr.vercel.app/ |
| Tienda | https://central-7ykr.vercel.app/tienda |
| Showcase 3D de audífonos | https://central-7ykr.vercel.app/headphones/ |
| Salud API + PostgreSQL | https://central-7ykr.vercel.app/api/v1/health |
| Catálogo activo (primeros 200) | https://central-7ykr.vercel.app/api/v1/products?limit=200&offset=0 |
| Publicaciones visibles | https://central-7ykr.vercel.app/api/v1/publications?limit=5000 |
| Secciones de tienda | https://central-7ykr.vercel.app/api/v1/storefront/sections |

## Infraestructura

- GitHub: `JHbotero-deve/Plataforma-Administrativa`, rama `main`.
- Frontend y API: Vercel, proyecto `central-7ykr`, configurado como Vercel Services.
- Backend: FastAPI en el servicio Vercel `backend`, desde `product-analyzer/app`.
- Worker: Vercel Daemon `central-worker`, construido con `product-analyzer/app/Dockerfile`.
- Programación: el worker ejecuta el pipeline cada 15 minutos y las notificaciones cada minuto.
- Bot: Telegram webhook HTTPS hacia `/api/v1/telegram/webhook` en el dominio de Vercel. Los comandos de descubrimiento consultan fuentes públicas permitidas y guardan primero en Radar (Vercel Blob privado). Después, el adaptador unidireccional sincroniza candidatos al catálogo interno de Neon; Telegram no consulta Neon para responder búsquedas.
- Persistencia: Neon PostgreSQL, rama `production`, endpoint pooled para consultas y endpoint directo sin `-pooler` para migraciones y bloqueos, ambos con TLS. Radar conserva su almacenamiento independiente en Vercel Blob privado.
- Secretos: variables de entorno cifradas de Vercel; no se utiliza Secret Manager ni otro proveedor de infraestructura.

El archivo raíz `vercel.json` contiene las rutas de los servicios y la configuración del Daemon. Vercel debe tener como raíz el repositorio completo y framework Services. La API y el frontend comparten dominio, por lo que el navegador consume `/api/v1/*` sin proxy ni `CENTRAL_API_URL`.

## Flujo de catálogo esperado

1. El usuario o un ayudante entrega una URL corta o larga de Amazon/AliExpress.
2. `url_import.py` valida el enlace y conserva la URL original; no consulta APIs de búsqueda de marketplaces.
3. `product_sources.py` sigue redirecciones HTTP una por una, valida los dominios permitidos y lee HTML público, Open Graph y JSON-LD.
4. El enriquecedor extrae de la página pública los campos disponibles: título, precio, moneda, imagen, galería, descripción, categoría y vendedor. Los campos ausentes no se inventan.
5. Si faltan campos esenciales, puede consultar como respaldo la API oficial de detalle del mismo producto cuando esa integración esté implementada y configurada. Actualmente existe respaldo de detalle para AliExpress. La API no es obligatoria ni reemplaza la URL; si no está disponible o falla, se conserva el resultado de la página y se marcan los campos faltantes.
6. PostgreSQL conserva URL original, URL resuelta, estado, versión, procedencia de cada campo y campos faltantes.
7. El worker vuelve a intentar registros parciales con espera y puntúa solo fichas con título real, precio positivo, moneda válida, imagen y categoría verificados. La publicación exige un descuento real verificable de al menos 40%. Central no vende productos ni calcula márgenes de reventa.
8. Los registros con más de 48 horas no se borran ni se desactivan automáticamente: se marcan como `stale` y el worker vuelve a consultar su URL. Solo una revalidación con los datos requeridos puede reactivar un registro inactivo. Si el comercio bloquea la lectura, se conserva el registro y se reintenta más tarde.
9. La tienda consulta publicaciones de Central; los productos incompletos no deben mostrarse como fichas de compra.

Las APIs internas de Central siguen siendo necesarias para el frontend. Las APIs externas de marketplaces no son requisito para importar una URL. El flujo URL-first lee primero la página pública; el detalle oficial de AliExpress puede completar campos faltantes como respaldo opcional. El descubrimiento automático consulta fuentes públicas de Amazon y AliExpress, rota las categorías y consultas configuradas, enriquece cada URL y guarda resultados en Radar (Vercel Blob privado). La deduplicación usa marketplace + identificador externo. Después, `sync_radar_products_to_catalog` importa los candidatos reales al catálogo interno de Neon; los parciales permanecen disponibles para análisis, pero no se publican. `publish_catalog_product` crea o actualiza la tarjeta únicamente cuando la oferta supera las validaciones comerciales y de procedencia. Las exclusiones administrativas se respetan. No hay pasarela de pagos ni checkout.

## Estados de importación

- `complete`: se recuperaron los datos mínimos y la ficha es utilizable.
- `partial`: la página respondió, pero faltan campos y el respaldo oficial opcional no está disponible, falló o tampoco devolvió datos suficientes.
- `paused`: estado histórico de versiones anteriores; el worker debe volver a procesarlo con la versión vigente.
- `blocked`: dominio no permitido, redirección insegura, login/CAPTCHA o política de acceso. No se intenta evadir el bloqueo.

Datos mínimos para mostrar una tarjeta: título real, precio actual, precio anterior verificable, imagen HTTP/HTTPS y URL de producto. El descuento debe ser igual o superior al 40%. La categoría mejora la navegación y se deriva solo cuando hay evidencia suficiente. Los ratings, reseñas y ventas no se rellenan por defecto. Solo se usan en el modelo si `source_metadata.field_sources` indica `public_product_page`, `aliexpress_affiliate_api` o `user`; las métricas heredadas de integraciones antiguas se muestran como N/D y no inflan el score. Los datos manuales se identifican como aportados por el usuario. Los precios antiguos de registros marcados `metadata_source=url_only` se sustituyen únicamente cuando la página pública entrega un precio verificable; los valores suministrados por el usuario se conservan.

## Diagnóstico rápido

1. Abrir `/api/v1/health`. Se espera HTTP 200 y `status=ok`, `database=ok`.
2. Consultar `/api/v1/products?limit=200&offset=0` y repetir con `offset=200`, `400`, etc. El endpoint entrega productos activos, no garantiza que todos sean publicables. Para recuperar registros antiguos, revisar `catalog_expires_at`, `is_active`, `source_metadata.catalog_status` y los logs de revalidación.
3. Consultar `/api/v1/publications?limit=5000`. Este endpoint entrega tarjetas publicadas; no es el contador del catálogo.
4. Si Radar encuentra productos pero el catálogo de Neon no aumenta, revisar el resultado `catalog_sync` del endpoint `/api/v1/radar/cron` y los logs `[radar-catalog-sync]`. Si hay productos en Neon pero no publicaciones, revisar `source_metadata.missing_fields`, procedencia de cada campo, descuento, imagen, precio, título, URL y `storefront_excluded`.
5. Si publicaciones devuelve productos pero la tienda está vacía, revisar en el navegador Network/Console, la ruta `/api/v1/publications`, el deployment de Vercel y el caché del navegador. Confirmar que `image_url` y `image_gallery` contienen URLs HTTPS accesibles y que la interfaz no esté descartando dominios de CDN de marketplace. Las imágenes remotas se cargan directamente en el navegador desde URLs HTTPS; Central no expone un proxy de servidor que reciba URLs arbitrarias. Si una imagen no carga, revisar Network/Console, la URL, la respuesta del CDN y sus reglas de hotlink. Los modelos 3D externos requieren que su servidor permita CORS; si no lo permite, alojar el archivo en almacenamiento propio.
6. Si el health falla, revisar primero los logs del servicio FastAPI en Vercel y la conexión a Neon. No cambiar variables secretas sin evidencia.
7. Si el worker no enriquece, revisar el estado y los logs del Daemon `central-worker` y confirmar que el deployment contiene la versión actual de `product_sources.py` y `main.py`. Distinguir si falló la lectura de URL, el respaldo opcional de API o la validación de campos; un fallo de API no debe impedir procesar la URL.
8. Si un enlace corto no se resuelve, revisar el destino de cada redirección y el estado parcial. No desactivar la lista de dominios permitidos ni permitir hosts arbitrarios.
9. En Telegram, `/estado` distingue total registrado, activos, inactivos, vencidos y registros con URL. `/buscar término` necesita un término; `/buscar` sin argumento solo devuelve el uso. `/modelar` primero informa que inició, revalida hasta 20 URLs pendientes y luego reporta los productos puntuados y los errores.

## Comprobaciones antes de publicar un cambio

- Comparar el SHA de GitHub `main` con el deployment de Vercel y el Daemon.
- Ejecutar Central CI y CodeQL; no aceptar fallos ni checks omitidos.
- Probar URLs cortas y largas de ambos marketplaces con respuestas HTTP/JSON-LD simuladas.
- Probar redirecciones fuera de dominios permitidos, ciclos, login, HTML sin metadatos y respuestas de error.
- Probar extracción URL-first sin credenciales externas y que la importación continúe si la API opcional no está configurada o falla.
- Probar el respaldo de detalle de AliExpress con respuesta válida, respuesta incompleta y error de credenciales.
- Probar que los campos aportados manualmente no sean sobrescritos por metadatos de menor calidad.
- Confirmar que una ficha sin precio anterior verificable o con descuento inferior al 40% no se publique.
- Verificar en producción health, catálogo, publicaciones, tienda, showcase 3D y el ciclo de ejecución del Daemon.

## Límites de seguridad

No subir claves, cookies, tokens ni credenciales al repositorio. No imprimir secretos en logs. No evadir CAPTCHA, login, paywalls o restricciones de los marketplaces. No permitir redirecciones a IP privadas, localhost, servicios de metadatos cloud o dominios arbitrarios. Los datos de una página se consideran no confiables y se validan antes de persistirlos.

## Referencias de código

- Importación y URL original: `product-analyzer/app/url_import.py`.
- Extracción pública y reintentos: `product-analyzer/app/product_sources.py`.
- Worker y publicación automática: `product-analyzer/app/main.py`, `product-analyzer/app/pricing.py`.
- API y paginación: `product-analyzer/app/api.py`.
- Tienda: `product-analyzer/frontend/tienda.html`.
- Arquitectura URL-first: `docs/ARQUITECTURA-URL-FIRST.md`.
