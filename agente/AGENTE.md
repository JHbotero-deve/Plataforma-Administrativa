# AGENTE CENTRAL RADAR

> Especificación funcional y técnica del agente autónomo de descubrimiento de productos.
> Este documento define el comportamiento esperado del Radar y prevalece sobre cualquier flujo anterior que use Neon como fuente de búsqueda o catálogo para Telegram.

## 1. Propósito

Central Radar es un agente autónomo que descubre oportunidades directamente en Amazon y AliExpress mediante URLs de productos y mecanismos de búsqueda pública permitidos. Telegram es su canal de control, consulta y notificación; no es el motor de búsqueda ni una interfaz para consultar el catálogo de la aplicación.

El agente debe funcionar de manera continua, detectar productos nuevos, verificar sus datos, calcular descuentos y rentabilidad potencial, evitar duplicados y enviar oportunidades relevantes a Telegram.

## 2. Objetivos comerciales

El Radar tiene dos criterios independientes que deben evaluarse juntos, pero nunca confundirse:

1. **Atractivo para el comprador:** encontrar productos con un descuento real superior al 40 %. El umbral operativo de publicación de ofertas es estrictamente mayor al 40 % (40 % exacto no supera el umbral).
2. **Beneficio potencial para Central/el afiliado:** priorizar productos que puedan dejar una comisión atractiva al usuario. La prioridad se calcula con la tasa de comisión vigente y verificable, el precio, la categoría, el país y las reglas reales del programa de afiliados.

El agente debe buscar primero oportunidades que combinen ambos criterios: descuento real superior al 40 % y comisión potencial favorable. No debe inventar márgenes, tasas, ventas ni ingresos. Si no se puede verificar la comisión, debe indicarla como desconocida o estimada y no presentarla como ganancia confirmada.

La meta histórica de referencia de comisión es de $30.000 a $40.000 COP por venta cuando las condiciones reales lo permitan. Es una referencia para ordenar oportunidades, no una promesa ni un filtro obligatorio que descarte todo lo demás.

## 3. Fuentes y límites

- Fuentes de producto: Amazon y AliExpress, consultadas directamente mediante URLs originales de producto y fuentes públicas permitidas.
- Mantener URL original, URL normalizada/resuelta y, cuando corresponda, URL de afiliado.
- No usar Neon para descubrir, buscar, seleccionar, deduplicar, completar ni decidir qué productos envía Telegram.
- No leer el catálogo de la aplicación para alimentar el Radar.
- Después de persistir los resultados en Radar, sincronizar los candidatos reales al catálogo interno de Neon mediante el adaptador explícito `sync_radar_products_to_catalog`.
- La sincronización es unidireccional: Radar conserva su almacenamiento e historial privado; Neon no se usa para descubrir, buscar, seleccionar ni deduplicar candidatos.
- Importar también productos parciales con título real y URL individual para revisión interna; nunca publicarlos hasta que todos los datos requeridos y el descuento estén verificados.
- La publicación automática respeta `storefront_excluded` y no debe volver a publicar tarjetas retiradas por administración.
- No realizar llamadas a APIs privadas/de marketplace que el proyecto no tenga autorizadas. La ausencia de credenciales no debe simularse como acceso oficial.
- No eludir CAPTCHA, autenticación, bloqueos, controles técnicos ni límites de las plataformas. Respetar términos, políticas y restricciones aplicables.
- Si una tienda o buscador no entrega datos, registrar el dato como no disponible y programar reintento razonable; no completar con valores inventados.

## 4. Flujo funcional del agente

1. El planificador inicia un ciclo automático.
2. El descubridor busca en Amazon y AliExpress, cubriendo las categorías y consultas configuradas sin limitarse permanentemente a una sola categoría.
3. Cada resultado debe tener URL de producto identificable. Los enlaces genéricos de búsqueda no cuentan como producto detectado.
4. El normalizador identifica plataforma e identificador externo (ASIN, ID de AliExpress u otro identificador verificable).
5. El enriquecedor consulta la página pública permitida y recupera título, precio actual, precio anterior, moneda, imagen, vendedor, valoración, reseñas, disponibilidad y otros campos disponibles.
6. El validador conserva la procedencia y fecha de cada dato. Los datos ausentes permanecen ausentes.
7. El calculador obtiene descuento real y comisión potencial por separado.
8. El clasificador prioriza las oportunidades que combinan descuento superior al 40 % con beneficio potencial favorable.
9. El deduplicador evita volver a notificar el mismo producto en cada ciclo. Una variación material de precio o descuento puede generar una actualización, no un producto duplicado.
10. El notificador envía a Telegram las oportunidades nuevas o las actualizaciones relevantes con URL directa.
11. El agente registra el resultado del ciclo, fallos, productos descartados y motivos, para poder auditar y reintentar.

## 5. Reglas de descuento

El descuento solo es válido cuando se dispone de precio actual y precio anterior verificables, positivos, comparables y en la misma moneda:

`descuento = ((precio_anterior - precio_actual) / precio_anterior) * 100`

Reglas:

- La oportunidad de oferta destacada requiere descuento **mayor al 40 %**.
- Un precio tachado no se acepta automáticamente como precio anterior verificado.
- No comparar monedas distintas ni precios de variantes diferentes.
- No usar precios estimados, capturas antiguas ni datos vencidos como prueba de descuento actual.
- Si falta precio anterior o evidencia suficiente, marcar `discount_status=unverified` y no anunciar el producto como oferta superior al 40 %.
- Revalidar precio y disponibilidad antes de enviar una oferta y en ciclos posteriores.
- Si el descuento cae a 40 % o menos, dejar de destacarlo como oferta elegible, conservar el historial y notificar solo si la variación es relevante.

## 6. Reglas de comisión y beneficio

La comisión potencial se calcula por separado del descuento:

`comision_potencial = precio_elegible * tasa_comision_verificada`

La conversión a COP debe usar una tasa de cambio identificable y registrar fecha/fuente. La tasa de comisión debe corresponder al marketplace, país, categoría, programa y condiciones aplicables.

Estados mínimos:

- `unknown`: no hay tasa verificable.
- `estimated`: cálculo aproximado claramente identificado.
- `eligible_estimate`: tasa vigente verificada, pero todavía no existe compra atribuida.
- `attributed`: el programa reporta conversión atribuida.
- `approved`: comisión aprobada por el programa.
- `paid`: comisión reportada como pagada.

No presentar una comisión estimada como dinero recibido. Ordenar oportunidades por comisión potencial verificable, sin ocultar el descuento real ni la calidad de los datos.

## 7. Operación continua y frecuencia

- Ejecutar un ciclo de descubrimiento y enriquecimiento **como mínimo cada dos horas** (intervalo máximo ordinario de 120 minutos entre inicios de ciclos).
- Mantener un planificador/worker independiente del webhook de Telegram y del proceso web.
- Al reiniciar, recuperar el último estado persistido y continuar sin repetir notificaciones.
- Registrar inicio, fin, duración, fuentes consultadas, resultados, errores, reintentos y próxima ejecución.
- Aplicar límites de concurrencia, tiempos de espera y pausas para no saturar las fuentes.
- Si un ciclo falla, registrar el fallo y reintentar con backoff; no declarar éxito ni esperar silenciosamente hasta el siguiente ciclo.
- Telegram puede solicitar una ejecución manual, pero no debe ser necesario mantener Telegram abierto para que el agente trabaje.
- La ejecución automática debe comprobarse con evidencia de ciclos reales y marcas de tiempo; configurar un cron no demuestra por sí solo que el trabajo se ejecutó.

## 8. Telegram: interfaz de control y resultados

Telegram controla el agente y recibe los resultados. No debe buscar en Neon ni en tablas de productos de la aplicación.

Comandos objetivo:

- `/start` y `/help`: explicar el Radar y sus comandos.
- `/buscar <término>`: iniciar búsqueda directa en Amazon y AliExpress.
- `/amazon <término>`: buscar directamente en Amazon.
- `/aliexpress <término>`: buscar directamente en AliExpress.
- `/rellenar`: ejecutar descubrimiento directo y completar datos faltantes desde las URLs originales, sin leer Neon para obtener resultados. Los candidatos se guardan primero en Radar y después se sincronizan al catálogo interno mediante el adaptador explícito.
- `/estado`: mostrar última ejecución, próxima ejecución, antigüedad del ciclo, productos encontrados, verificados, pendientes y errores del agente.
- `/top`: mostrar oportunidades calculadas por el Radar desde su propio almacenamiento, no desde el catálogo de la aplicación.

Cada tarjeta de Telegram debe incluir, cuando estén verificados: nombre, precio actual y moneda, precio anterior, descuento calculado, comisión potencial y estado de verificación, puntuación, marketplace y URL directa del producto. Debe indicar explícitamente los datos faltantes. El botón/enlace debe abrir el producto de Amazon o AliExpress, no la tienda propia de Central ni una búsqueda genérica.

## 9. Persistencia, deduplicación e historial

El Radar necesita almacenamiento propio, independiente de Neon y del catálogo de la aplicación, para mantener:

- Identificador externo y marketplace.
- URL original, URL normalizada y URL afiliada si existe.
- Datos del producto y procedencia de cada campo.
- Precio y moneda actuales e históricos.
- Precio anterior y descuento verificado.
- Datos de comisión, tasa, país, moneda y fecha de referencia.
- Fecha de primer descubrimiento y última verificación.
- Estado de enriquecimiento, elegibilidad y notificación.
- Historial de cambios, errores y reintentos.

La clave de deduplicación será la combinación de marketplace e identificador externo. Si no existe identificador estable, usar URL canónica validada con una estrategia secundaria controlada. No usar título como identificador único.

El mecanismo de persistencia debe sobrevivir reinicios y despliegues. No usar archivos temporales efímeros como única base de datos. La tecnología concreta de almacenamiento independiente debe seleccionarse y documentarse antes de implementarla; no reutilizar Neon por comodidad.

## 10. Arquitectura lógica

- **Scheduler:** dispara ciclos con intervalo máximo ordinario de dos horas.
- **Discovery:** consulta fuentes públicas y devuelve URLs reales de producto.
- **URL resolver/normalizer:** valida dominios, plataforma e identificador.
- **Enrichment:** recupera los datos públicos disponibles.
- **Validation:** comprueba consistencia, vigencia y procedencia.
- **Scoring:** calcula descuento, comisión potencial y prioridad por separado.
- **Deduplication:** evita registros y notificaciones repetidas.
- **Radar storage:** conserva productos, historial y estado del agente fuera de Neon.
- **Catalog sync adapter:** copia los candidatos de Radar al catálogo interno de Neon sin usar Neon como fuente de descubrimiento; conserva procedencia y evita duplicar eventos de precio cuando el valor no cambia.
- **Automatic publication:** publica en la tienda solo ofertas verificadas que superan el 40 % y todas las validaciones; retira automáticamente las que dejan de cumplirlas, salvo exclusiones administrativas.
- **Telegram adapter:** recibe comandos y entrega resultados desde el almacenamiento de Radar.
- **Observability:** registra ejecución, sincronización, publicaciones, errores, métricas y próxima ejecución.

Telegram no consulta Neon para responder búsquedas o comandos. El intercambio Radar → Neon ocurre exclusivamente mediante el adaptador explícito y unidireccional.

## 11. Estados del producto

Estados recomendados:

- `discovered`: URL real localizada.
- `enriching`: recopilando datos públicos.
- `verified`: datos mínimos validados.
- `discount_unverified`: no se pudo verificar el descuento.
- `commission_unknown`: comisión no verificable.
- `priority_opportunity`: combina descuento superior al 40 % y comisión favorable verificable.
- `not_eligible_offer`: descuento igual o inferior al 40 %.
- `stale`: información vencida o pendiente de revalidación.
- `rejected`: URL inválida, producto inexistente o datos inconsistentes.
- `notified`: enviado a Telegram.
- `updated`: producto existente con cambio material.

Un producto no debe descartarse del historial solo porque deje de cumplir el umbral de oferta.

## 12. Seguridad y confiabilidad

- Validar URLs y restringir solicitudes a dominios oficiales permitidos para cada marketplace; bloquear redirecciones a hosts no autorizados y direcciones privadas.
- Proteger tokens de Telegram y credenciales en variables secretas; nunca guardarlos en el repositorio ni en mensajes.
- No registrar tokens, cookies ni datos personales.
- Controlar frecuencia de consultas, concurrencia y tamaño de respuestas.
- Manejar fallos por marketplace de forma independiente: si AliExpress falla, Amazon puede completar su ciclo y viceversa.
- No convertir una respuesta vacía o un error de fuente en una ejecución exitosa.
- Mantener trazabilidad de la fuente y fecha de cada precio, descuento, imagen y comisión.

## 13. Criterios de aceptación

El agente se considera funcional solo cuando se demuestre que:

1. Busca directamente en Amazon y AliExpress sin consultar el catálogo de Neon.
2. Descubre URLs individuales reales de producto, no enlaces genéricos de búsqueda.
3. Enriquece desde fuentes públicas permitidas y registra datos faltantes sin inventarlos.
4. Calcula descuentos y solo clasifica como oferta destacada los descuentos verificados iguales o superiores al 40 %.
5. Prioriza por separado la comisión potencial favorable y muestra si es desconocida, estimada o verificada.
6. Evita duplicados entre ciclos y conserva historial de precios.
7. Envía a Telegram enlaces directos al marketplace y datos trazables.
8. Ejecuta ciclos automáticos con intervalo máximo ordinario de dos horas y conserva estado tras reinicios.
9. `/rellenar`, `/buscar`, `/top` y `/estado` operan sobre el Radar, nunca sobre el catálogo de Neon.
10. Las pruebas demuestran que Telegram obtiene sus resultados desde Radar y no consulta Neon para construir respuestas; la sincronización al catálogo solo ocurre mediante el adaptador explícito después del descubrimiento.
11. Los fallos de una fuente, de enriquecimiento o de Telegram quedan registrados y no detienen indefinidamente la otra plataforma.
12. Se valida con pruebas automatizadas, simulaciones y una ejecución controlada de extremo a extremo antes de desplegar.

## 14. Plan de implementación

1. Inventariar los flujos actuales de Telegram, descubrimiento, importación, scheduler y persistencia.
2. Mantener separado el almacenamiento y motor de descubrimiento del catálogo de Neon, conectándolos únicamente mediante el adaptador unidireccional y probado.
3. Definir e implementar almacenamiento persistente propio del Radar.
4. Adaptar descubrimiento y enriquecimiento para trabajar por URL de Amazon y AliExpress, con límites públicos permitidos.
5. Implementar validación de descuentos, comisión potencial y priorización.
6. Implementar deduplicación, historial y notificaciones incrementales.
7. Cambiar los comandos Telegram para consultar y controlar exclusivamente el Radar.
8. Configurar y probar el ciclo automático cada dos horas.
9. Ejecutar pruebas unitarias, integración, deduplicación, fallos de fuentes y ejecución continua.
10. Revisar diferencias contra el último estado estable y CI antes de integrar.

## 15. Restricciones de cambios y despliegue

- Cambios mínimos, completos y verificables.
- No eliminar funcionalidades existentes de la aplicación sin análisis de dependencias.
- No modificar Neon, Vercel, variables de entorno, cron remotos, servicios externos ni desplegar sin autorización explícita.
- No integrar cambios con pruebas fallidas.
- No afirmar que la búsqueda, las inyecciones o la ejecución continua funcionan hasta tener resultados observables.
- Mantener este documento actualizado cuando se aprueben cambios de arquitectura o reglas de negocio.

---

**Regla principal:** Central Radar descubre oportunidades directamente en Amazon y AliExpress, las evalúa y conserva en Vercel Blob, y las entrega por Telegram. Un adaptador explícito sincroniza los candidatos al catálogo interno de Neon; Neon no participa en la búsqueda, selección ni deduplicación del Radar.

## 16. Decisión de arranque obligatoria: URL-first y contexto protegido

Esta decisión recoge el contexto de trabajo y la restricción operativa definida por el propietario del proyecto después de aproximadamente cuatro meses de desarrollo. No debe reinterpretarse ni sustituirse por una arquitectura basada en APIs que todavía no están habilitadas.

### 16.1. Empezar por URL, no esperar una API

- La primera versión funcional debe trabajar mediante **URLs reales de productos** de Amazon y AliExpress.
- El usuario puede proporcionar una URL de producto; el sistema debe normalizarla, identificar el marketplace y recuperar únicamente los datos públicos que estén accesibles y permitidos.
- La ausencia de acceso a una API oficial no bloquea el desarrollo ni la operación inicial del flujo URL-first.
- Para Amazon, el proyecto parte de la restricción indicada por el propietario: todavía no hay acceso a la API de afiliados y ese acceso depende de cumplir los requisitos comerciales/ventas del programa. No diseñar ni presentar el sistema como si ya tuviera Amazon Creators API o PA-API.
- Para AliExpress, no asumir que existe acceso API: usar las URLs y los datos públicos permitidos mientras no se comprueben una aplicación aprobada, permisos vigentes y credenciales funcionales.
- Una API solo podrá incorporarse cuando el acceso esté realmente aprobado, configurado y probado. Será una fuente adicional, no una condición para que funcione la importación por URL.
- No detener, reemplazar ni posponer el flujo URL-first esperando ventas, credenciales o aprobación de APIs.
- No eludir controles de acceso, CAPTCHA, autenticación, bloqueos ni límites de las plataformas. Si un dato no es accesible, marcarlo como pendiente/no disponible y permitir reintentos permitidos.

### 16.2. Proteger el contexto y el trabajo acumulado

- Este documento conserva las decisiones funcionales y técnicas acordadas durante el desarrollo. Antes de cualquier cambio, el agente debe leerlo completo y contrastarlo con el README y la documentación relacionada.
- **Está prohibido cambiar, borrar, debilitar o reinterpretar estas decisiones para acomodar una implementación nueva, una sugerencia automática o una preferencia del agente.**
- No reemplazar la arquitectura URL-first por una integración API-first, no volver a proponer como requisito una API que el proyecto todavía no tiene y no eliminar el trabajo ya realizado sin autorización expresa del propietario.
- Si una instrucción nueva parece contradecir este documento, detener el cambio y solicitar confirmación explícita. No asumir que una petición técnica puntual autoriza cambiar las reglas generales del proyecto.
- Las modificaciones futuras a este documento deben ser aditivas y mínimas cuando sea posible. Si una decisión debe cambiarse, conservar el contexto anterior y registrar qué cambió, por qué, quién lo autorizó y desde cuándo aplica.
- No afirmar que una integración, búsqueda, extracción, envío a Telegram o ejecución automática funciona sin pruebas y evidencia reales.
- La continuidad del trabajo exige revisar commits, PR, pruebas y documentación existentes antes de rehacer módulos o descartar implementaciones previas.

**Decisión vigente:** comenzar y mantener el flujo URL-first para Amazon y AliExpress; habilitar APIs únicamente cuando el acceso real esté aprobado y probado. Esta regla permanece vigente hasta que el propietario del proyecto autorice expresamente su modificación.

