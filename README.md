# Central

Central es una plataforma de descubrimiento, análisis y publicación de productos de Amazon y AliExpress mediante enlaces de afiliado. Su modelo comercial tiene dos objetivos separados: atraer compradores externos con ofertas de grandes descuentos y encontrar internamente productos que generen buenas comisiones.

Central no es una tienda transaccional para productos afiliados: no vende esos productos, no procesa sus pagos, no administra sus pedidos ni recibe el dinero de la compra. El cliente consulta la ficha y continúa la compra en Amazon o AliExpress mediante el enlace correspondiente. Wompi se reserva para productos propios de Central y no debe intervenir en compras de Amazon o AliExpress.

## Objetivo comercial

### 1. Vitrina pública: atraer clientes con descuentos reales

La tienda pública debe mostrar productos de Amazon y AliExpress que tengan un descuento real, verificable y de al menos el **40 %**. El descuento alto es el principal argumento comercial para llamar la atención del cliente y motivarlo a visitar la ficha y comprar en la plataforma de origen.

Reglas de publicación pública:

- Solo publicar productos de Amazon o AliExpress con descuento real verificado igual o superior al 40 %.
- Calcular el descuento a partir de un precio anterior válido y verificable y del precio actual.
- No presentar como descuento una comparación inventada, un precio anterior no comprobado o información desactualizada.
- Mantener fichas completas y fieles a la fuente: título, marca, descripción, imágenes y galería, precio, moneda, precio anterior, porcentaje de descuento, categoría, vendedor, variantes y valoraciones, cuando esos datos estén disponibles y verificados.
- Si el producto deja de cumplir las condiciones, retirar o actualizar su publicación sin borrar el historial.
- La tienda pública debe facilitar la consulta y redirigir al cliente al marketplace mediante el enlace de afiliado válido.

### 2. Gestión interna: descubrir productos con buenas comisiones

El panel y los procesos internos deben explorar ampliamente las categorías y secciones disponibles en Amazon y AliExpress. El objetivo no es buscar únicamente descuentos: también es encontrar productos que puedan producir una comisión atractiva por cada compra atribuida.

La meta comercial de referencia es identificar oportunidades que puedan generar aproximadamente **$30.000 a $40.000 COP de comisión por producto vendido**, cuando las tasas, la categoría, el precio, el país y las condiciones reales del programa de afiliados lo permitan. Es una meta de búsqueda y priorización, no una garantía de ingresos.

Reglas del análisis interno:

- No descartar del catálogo interno un producto únicamente porque su descuento sea inferior al 40 % o porque no tenga descuento.
- Evaluar por separado el descuento para el cliente y la comisión potencial para Central.
- Considerar todas las categorías y secciones pertinentes de Amazon y AliExpress, no limitar la búsqueda a unas pocas categorías.
- Priorizar oportunidades según comisión estimada en COP, tasa de comisión aplicable y verificable, precio, categoría, disponibilidad de datos, vigencia del producto y calidad del enlace de afiliado.
- Utilizar tasas de comisión reales y vigentes obtenidas de fuentes autorizadas del programa de afiliados. No asumir una comisión fija para todas las categorías ni inventar porcentajes.
- Si la tasa, la elegibilidad o el valor de la comisión no se pueden verificar, marcar el dato como desconocido o estimado y no presentarlo como ingreso confirmado.
- Distinguir claramente entre comisión potencial/estimada, conversión atribuida, comisión aprobada y comisión efectivamente pagada.
- Conservar en el panel los productos que sirven para análisis comercial aunque todavía no sean elegibles para la vitrina pública.

## Presentación de las tarjetas públicas

La tarjeta principal de la tienda debe priorizar la exposición visual del producto y facilitar una decisión rápida. No debe funcionar como una ficha técnica ni mostrar toda la información comercial.

Reglas de diseño de la tarjeta:

- Usar una tarjeta verde claro uniforme en todos los temas y entornos, sin cambiar a fondo oscuro en modo dark.
- Dar prioridad al espacio de la imagen del producto; usar una imagen grande, clara y representativa, con recorte consistente y sin deformarla.
- Cuando la fuente proporcione varias imágenes, elegir una imagen principal de calidad para la tarjeta. La galería completa se consulta dentro del módulo de detalles.
- Mostrar solo el título breve, el precio actual y el descuento cuando esté verificado; el marketplace puede identificarse con una etiqueta discreta.
- Destacar el descuento con una etiqueta verde de alto contraste.
- No mostrar en la tarjeta principal descripción extensa, especificaciones, vendedor, reseñas, variantes, comisiones, puntuaciones ni metadatos internos.
- Mantener acciones claras y compactas para ver detalles o abrir el producto.
- Al entrar al detalle, mostrar la ficha completa disponible, galería, descripción, características, variantes, precio, procedencia de los datos y enlace de afiliado.
- Mantener la tarjeta limpia, visual y consistente en escritorio y móvil, sin sacrificar legibilidad del precio ni del descuento.

La tarjeta pública es una pieza de exposición comercial; el módulo de detalles es el lugar para consultar la información completa.

## Integración con Amazon mientras no exista acceso a API

Actualmente Central no dispone de credenciales ni acceso habilitado a Amazon Creators API/PA-API. No se debe diseñar el funcionamiento actual como si esa API estuviera disponible ni asumir que Amazon entregará credenciales antes de que la cuenta cumpla sus requisitos comerciales.

Mientras no exista acceso autorizado a la API, el flujo de Amazon debe ser **URL-first**:

- El usuario o un proceso autorizado aporta la URL real del producto de Amazon.
- Central normaliza y resuelve la URL, identifica el producto y recupera desde la página pública únicamente los datos que sean accesibles y permitidos.
- Intentar completar la ficha y la galería desde la página pública, metadatos estructurados e imágenes accesibles, sin inventar campos ni afirmar que se consultó una API.
- Conservar la URL original, la URL resuelta, la fecha de consulta y la procedencia de cada campo recuperado.
- Si Amazon bloquea la consulta o no expone un dato, registrar el campo como pendiente/no disponible y permitir reintentos; no descartar automáticamente el producto antes de intentar completar los datos disponibles.
- No automatizar eludir controles de acceso, CAPTCHA, autenticación, bloqueos ni límites de Amazon. Respetar sus condiciones de uso y políticas aplicables.
- No marcar precios, descuentos, disponibilidad, imágenes o comisiones como verificados si no existe evidencia suficiente y reciente.
- Cuando Central obtenga acceso oficial a una API de Amazon, incorporar el conector autorizado como fuente adicional y mantener URL-first como mecanismo de importación/revalidación permitido, sin duplicar productos.

La ausencia de API no significa que debamos inventar datos ni dejar de desarrollar el flujo de importación por URL. Significa que debemos ser explícitos sobre los límites de extracción pública y diseñar una recuperación progresiva y trazable.

## Separación obligatoria de criterios

El descuento mínimo del 40 % aplica a la **publicación en la tienda pública**, no a la admisión ni al análisis del catálogo interno.

| Caso | Catálogo interno | Tienda pública |
|---|---|---|
| Descuento real de 40 % o más | Analizar comisión y calidad | Elegible si también cumple las validaciones de publicación |
| Descuento inferior al 40 % | Conservar y evaluar su rentabilidad | No publicar como oferta pública |
| Sin descuento verificable | Conservar si aporta al análisis interno | No publicar |
| Comisión potencial alta, pero descuento menor al 40 % | Priorizar para análisis interno | No publicar hasta que cumpla el 40 % |
| Descuento alto, pero comisión baja o desconocida | Puede publicarse si cumple todos los controles | Elegible por descuento; no etiquetar como alta rentabilidad |

Por tanto, deben existir criterios y estados diferenciados para **calidad del producto**, **elegibilidad de publicación**, **descuento verificado** y **rentabilidad/comisión**. No reutilizar el filtro público del 40 % como filtro global de importación, descubrimiento, enriquecimiento o análisis interno.

## Cálculo y trazabilidad

El descuento se calcula con valores verificables:

`descuento = (precio_anterior - precio_actual) / precio_anterior × 100`

La comisión potencial debe calcularse usando el precio y la tasa aplicable y verificada para el producto/categoría y el programa correspondiente. La conversión a COP debe usar una tasa de cambio identificable y registrar su referencia o fecha. Cuando falten datos, el resultado debe quedar como no disponible o estimado, nunca como comisión confirmada.

Los registros deben permitir identificar, cuando la fuente lo proporcione:

- Marketplace y categoría/sección.
- Identificador y URL original del producto.
- Enlace de afiliado y estado de su generación.
- Precio actual, precio anterior y moneda.
- Descuento calculado y procedencia de ambos precios.
- Tasa de comisión, fuente y fecha de verificación.
- Comisión potencial estimada en moneda original y COP.
- Estado de atribución, aprobación y pago de la comisión.
- Estado de calidad, vigencia y publicación.

No inventar imágenes, reseñas, marcas, especificaciones, precios, descuentos, tasas de comisión ni ventas. Los campos no entregados o no verificables por la fuente se deben mostrar como no disponibles.

## Funciones

- Importación por URL y conectores autorizados de Amazon y AliExpress.
- Descubrimiento amplio de productos en las categorías y secciones de ambos marketplaces, respetando los límites y permisos de sus fuentes.
- Catálogo interno que permita analizar productos aunque no cumplan el descuento público del 40 %.
- Validación de precios, moneda, imágenes, procedencia, vigencia y calidad de datos.
- Cálculo independiente del descuento real y de la comisión potencial.
- Priorización interna de productos por oportunidad de comisión, con objetivo de referencia de $30.000–$40.000 COP cuando sea viable.
- Vitrina pública limitada a ofertas verificadas con descuento real mínimo del 40 %.
- Fichas detalladas y galerías de imágenes.
- Panel administrativo con catálogo interno completo, estado de publicación, calidad de datos, datos de comisión, edición, retiro, eliminación de tarjetas y reordenamiento. Las ediciones manuales se conservan durante las actualizaciones automáticas; las tarjetas retiradas o eliminadas quedan excluidas para evitar que Radar las vuelva a publicar.
- Seguimiento de clics y registro separado de conversiones y comisiones afiliadas atribuidas, aprobadas y pagadas cuando la fuente lo permita.
- Radar descubre productos reales de Amazon y AliExpress mediante fuentes públicas permitidas, conserva el historial en Vercel Blob privado y sincroniza los candidatos al catálogo interno de Neon mediante un adaptador unidireccional. La tienda publica automáticamente solo las ofertas que superan la validación comercial y de procedencia; los productos parciales o sin descuento suficiente permanecen en el catálogo interno.
- Worker independiente para revalidar productos, renovar datos y actualizar el catálogo.

## Administración

La administración debe permitir revisar el universo de productos importados, no solo las tarjetas públicas. Debe facilitar la comparación entre descuento y rentabilidad, identificar oportunidades de comisión alta, revisar la procedencia de los datos y decidir qué productos cumplen las reglas de publicación.

Un producto puede permanecer en el catálogo interno sin estar publicado. Retirarlo de la vitrina no debe borrar su historial ni sus datos útiles para análisis. Las comisiones estimadas nunca deben confundirse con ingresos recibidos; solo se consideran confirmadas o pagadas cuando el marketplace o el programa de afiliados informa ese estado y existe trazabilidad del registro.

## Arquitectura

- Frontend y panel: Vercel.
- API: FastAPI en Vercel Services.
- Worker: Vercel Daemons.
- Base de datos: Neon PostgreSQL.
- Fuentes: Amazon y AliExpress.
- Canal de recepción/publicación: Telegram.

Las migraciones antiguas de pagos y pedidos se conservan como historial de esquema, pero sus rutas, módulos y pantallas ya no forman parte de la aplicación activa para productos afiliados. Wompi no debe procesar compras de Amazon o AliExpress.

## Criterios de validación

Antes de integrar cambios, ejecutar Central CI y CodeQL. Validar por separado:

1. Importación y análisis interno de productos de ambas plataformas sin exigir el 40 % de descuento.
2. Cobertura de categorías/secciones, paginación, deduplicación y actualización del catálogo.
3. Verificación del precio actual, precio anterior, descuento, moneda, imágenes, procedencia y vigencia.
4. Cálculo de comisión potencial con tasas verificadas, conversión COP trazable y estados diferenciados de estimación, atribución, aprobación y pago.
5. Regla pública estricta: solo publicar productos con descuento real verificado de al menos el 40 % y con los demás controles de calidad satisfechos.
6. Fichas, galerías, catálogo administrativo, retiro y reordenamiento de tarjetas.
7. Enlaces de afiliado, seguimiento de clics y redirección al marketplace; sin checkout ni cobros Wompi para productos afiliados.
8. Publicación en Telegram únicamente de ofertas que cumplan las reglas correspondientes.

No desplegar ni modificar servicios remotos, variables de entorno o integraciones externas sin autorización explícita.
