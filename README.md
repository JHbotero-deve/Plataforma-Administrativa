# Central

Central es una plataforma de descubrimiento, verificación, consulta y publicación de ofertas de Amazon y AliExpress. No es una tienda transaccional: no vende productos, no procesa pagos, no administra carritos ni recibe pedidos.

## Objetivo

Reunir en un solo catálogo productos de Amazon y AliExpress con descuentos reales verificados de al menos el 40%. Cada ficha muestra los datos que las fuentes autorizadas proporcionen: nombre, marca, descripción, imágenes, galería, precio actual, precio anterior, descuento, categoría, vendedor, variantes y valoraciones cuando estén disponibles.

## Funciones

- Importación por URL y conectores autorizados de Amazon y AliExpress.
- Validación de precios, moneda, imágenes y procedencia de los datos.
- Filtro obligatorio de descuento real mínimo del 40%.
- Fichas detalladas y galerías de imágenes.
- Panel administrativo con catálogo completo, estado de publicación, retiro de productos y reordenamiento de tarjetas.
- Seguimiento de clics y registro de comisiones afiliadas confirmadas por la fuente.
- Telegram para recibir enlaces y publicar ofertas.
- Worker independiente para revalidar productos y actualizar el catálogo.

## Reglas de integridad

El descuento se calcula usando un precio anterior verificable y el precio actual:

`descuento = (precio_anterior - precio_actual) / precio_anterior × 100`

No se publica un producto si falta alguno de esos precios, si el descuento es inferior al 40%, si el precio está desactualizado o si la información no tiene procedencia verificable. No se inventan imágenes, reseñas, marcas, especificaciones ni precios. Los campos no entregados por la fuente se muestran como no disponibles.

## Administración

La administración consulta el catálogo de productos, no solo las tarjetas publicadas. Permite revisar detalles, publicar ofertas elegibles, retirar productos sin borrar su historial, reordenar tarjetas y consultar clics. Las comisiones solo se consideran confirmadas cuando Amazon o AliExpress las reportan y se registran en Central; no se presentan estimaciones como ingresos recibidos.

## Arquitectura

- Frontend y panel: Vercel.
- API: FastAPI en Vercel Services.
- Worker: Vercel Daemons.
- Base de datos: Neon PostgreSQL.
- Fuentes: Amazon y AliExpress.
- Canal de recepción/publicación: Telegram.

Las migraciones antiguas de pagos y pedidos se conservan como historial de esquema, pero sus rutas, módulos y pantallas ya no forman parte de la aplicación activa.

## Validación y despliegue

Ejecutar Central CI y CodeQL antes de integrar cambios. Validar la importación de ambas fuentes, el filtro del 40%, las fichas, la galería, el catálogo administrativo, el retiro y reordenamiento de tarjetas, los clics y la publicación en Telegram. No desplegar ni modificar servicios remotos sin autorización explícita.
