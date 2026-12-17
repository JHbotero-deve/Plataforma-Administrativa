# Central

Central es una plataforma full stack de catálogo, análisis de oportunidades y comercio digital. El frontend público y el panel administrativo comparten la API y PostgreSQL, pero mantienen experiencias separadas.

## Guía visual aprobada: Figma, tienda y tarjetas 3D

Esta sección conserva en el repositorio la especificación visual revisada para no perderla entre commits. Es una guía de implementación; no reemplaza el archivo fuente de Figma ni afirma que el conector haya sincronizado sus frames.

- Hero principal de producto a gran escala, con un producto protagonista y navegación visual clara.
- Tarjetas de producto con perspectiva 3D, profundidad, inclinación por puntero, respuesta de luz y reflejos; la interacción debe respetar pantallas táctiles y `prefers-reduced-motion`.
- Familias visuales de referencia: audífonos, zapatos, camisetas y portátiles, con variantes de color y fondos adecuados a cada producto.
- Recorrido de tienda: hero, navegación y categorías, catálogo por secciones, ficha de producto, galería, carrito y proceso de compra para productos propios.
- El escaparate de audífonos tiene su ruta independiente en `/headphones/`. La tienda está en `/tienda` y el panel administrativo en `/`.
- Un visor 3D real solo se habilita cuando el producto tiene una URL válida a un modelo GLB/GLTF. Sin modelo se muestra la imagen real; nunca se simula un modelo 3D ni se inventa una foto.
- Las tarjetas solo muestran información procedente del catálogo. No se deben generar precios, imágenes, reseñas, ventas, marcas ni atributos ficticios para completar un diseño.

## Funciones

- Importación de productos por URL y por CLI autenticado, con conservación del enlace original y de los metadatos suministrados.
- Catálogo en PostgreSQL, clasificación, puntuación de oportunidades, vencimiento y recuperación de registros.
- Panel administrativo para catálogo, publicaciones, ayudantes, pedidos, métricas y configuración.
- Tienda pública con búsqueda, filtros por categoría, productos destacados, fichas, tarjetas con interacción 3D y enlaces de compra externos.
- Carrito y checkout Wompi únicamente para productos propios de Central.
- Bot de Telegram para recibir enlaces, consultar catálogo y enviar avisos.
- Worker independiente para tareas del catálogo; la API y el worker no dependen de que Telegram esté conectado.

## Regla de integridad de datos

Una URL por sí sola no demuestra título, precio, imagen, calificación, reseñas ni ventas. Si el origen no proporciona datos y no se han suministrado mediante el panel o un CLI, esos campos quedan vacíos y el producto no se publica. Un título interno como `Producto Amazon ...` identifica un registro incompleto, no un nombre comercial.

El flujo de catálogo es URL-first: la URL es la entrada principal y la página pública se consulta primero para extraer metadatos HTML/Open Graph/JSON-LD. No es obligatorio disponer de una API externa para importar una URL. Si la página no entrega campos esenciales, se puede consultar como respaldo la API oficial de detalle del mismo producto cuando esa integración exista y esté configurada; actualmente está implementado ese respaldo para AliExpress. La API solo complementa datos faltantes, no reemplaza la URL ni bloquea el flujo si falla. Si ninguna fuente aporta los campos requeridos, el producto queda parcial y los datos desconocidos permanecen vacíos. No se evaden login, CAPTCHA ni controles de acceso.

Para ser elegible para análisis y publicación, una ficha necesita al menos título real, categoría, precio válido e imagen real. La publicación comercial también aplica las reglas de descuento y margen configuradas en Central. Las imágenes deben ser URLs HTTP/HTTPS válidas y accesibles o archivos alojados por Central.

## Arquitectura de producción

Central utiliza únicamente dos plataformas de infraestructura:

| Componente | Plataforma | Responsabilidad |
|---|---|---|
| Frontend, panel y tienda | Vercel | Sitio estático y rutas públicas |
| API | Vercel Services | FastAPI, autenticación, catálogo, pedidos, pagos e integraciones |
| Worker | Vercel Daemons | Pipeline de catálogo cada 15 minutos y notificaciones cada minuto |
| Programación | Vercel Daemon | Agenda persistente dentro del worker; no requiere un scheduler externo |
| Base de datos | Neon | PostgreSQL para usuarios, catálogo, pedidos, tareas e historial |
| Bot de Telegram | Vercel + Telegram | Webhook HTTPS hacia FastAPI |

### Vercel

El proyecto `central-7ykr` despliega el frontend estático y la API FastAPI en el mismo dominio mediante Vercel Services. El archivo raíz `vercel.json` enruta `/api/*` al backend y el resto de rutas al frontend. No se utiliza un proxy hacia un servidor externo ni la variable `CENTRAL_API_URL` para conectar el frontend con la API.

Vercel Daemons ejecuta un único worker Python desde el Dockerfile existente. El worker recupera tareas y estados desde Neon. Ejecuta el pipeline cada 15 minutos y procesa notificaciones pendientes cada minuto en hilos independientes, de modo que un análisis largo no retrase los avisos. Usa bloqueos advisory de PostgreSQL para evitar ejecuciones duplicadas y reintenta la conexión a Neon al iniciar.

### Neon

Neon es la única base de datos de la aplicación. La API utiliza `DATABASE_URL` con TLS; migraciones y bloqueos advisory usan `DATABASE_URL_UNPOOLED` para mantener conexiones directas a Neon. La configuración de producción debe apuntar al proyecto Central ya existente; no se crea otra base de datos ni se ejecutan migraciones en producción durante el despliegue del código.

### Telegram e integraciones

Telegram envía las actualizaciones a `/api/v1/telegram/webhook` en el dominio de Vercel. El backend valida el secreto del webhook, restringe el chat autorizado y registra los identificadores procesados en Neon. Las integraciones de Amazon, AliExpress, Wompi, correo y TikTok siguen ejecutándose desde la API o el worker según su flujo.

### Variables y despliegue

Los secretos se configuran como variables de entorno cifradas en Vercel; nunca se guardan en Git ni se imprimen en logs. Se requieren las credenciales de Neon, administración, autenticación, ingesta y las integraciones que estén habilitadas.

1. Configurar el proyecto Vercel con raíz del repositorio y framework Services.
2. Configurar las variables de entorno de Preview y Production sin copiar secretos a los archivos del repositorio.
3. Validar el build del frontend, FastAPI y la imagen del Daemon mediante Central CI.
4. Probar en Preview el health, inicio de sesión, catálogo, pedidos, webhook y worker.
5. Integrar a `main` solo después de aprobar CI, CodeQL y las pruebas funcionales.
6. Validar en producción las ejecuciones del Daemon y la conexión a Neon.

Vercel Services y Vercel Daemons son funciones de la propia plataforma Vercel. El Daemon está en beta pública y su uso genera consumo según CPU y memoria. El proyecto actual está en plan Hobby; ese plan no admite uso comercial. Antes de habilitar producción comercial debe revisarse el plan y el presupuesto de Vercel. No se actualiza el plan ni se habilita gasto automáticamente.

La migración no importa registros históricos. Las tablas operativas de Neon estaban vacías en la comprobación anterior; cualquier recuperación de datos debe planificarse y validarse por separado.

## Importación de un producto con datos reales

Desde el panel o un CLI autorizado se pueden aportar título, categoría, precio, moneda, imagen principal, galería, descripción y métricas solo cuando la fuente las confirma. Para importación CLI se usan `scripts/importar-url-central.py` y `scripts/importar-lote-central.py`; primero validar lotes con `--dry-run`. El endpoint autenticado es `/api/v1/products/import-cli` y su variante batch.

Si solo se entrega una URL, Central guarda el registro como incompleto y lo deja fuera de las publicaciones. El sistema no debe rellenarlo con una imagen por defecto, precio estimado, calificación ficticia ni un título promocional genérico.

## Desarrollo local

Desde la carpeta `product-analyzer`, copiar `.env.example` a `.env` y ejecutar `docker compose up -d --build`. Las direcciones locales y servicios definidos por Compose se documentan en `product-analyzer/README.md`. No guardar `.env` en Git.

## Documentos técnicos

- `docs/ARQUITECTURA-URL-FIRST.md`: principios URL-first, respaldo opcional de API y flujo de importación.
- `docs/OPERACION-CENTRAL.md`: URLs de producción, endpoints, diagnóstico y recuperación.
- `product-analyzer/README.md`: funcionamiento de API, worker, tienda, Telegram, base de datos y despliegue.