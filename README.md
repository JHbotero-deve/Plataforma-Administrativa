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

| Componente | Plataforma | Responsabilidad |
|---|---|---|
| Frontend, panel y tienda | Vercel | Sitio estático y proxy Edge para /api/* |
| API | Google Cloud Run | FastAPI, autenticación, catálogo, pedidos e integraciones |
| Worker del catálogo | Cloud Run Jobs | Pipeline ejecutado cada 15 minutos |
| Notificaciones | Cloud Run Jobs | Entrega de correo y Telegram cada minuto |
| Programación | Cloud Scheduler | Invoca los jobs con identidad de servicio |
| Base de datos | Neon | PostgreSQL de producción, rama production |
| Bot de Telegram | Telegram webhook → Cloud Run | Recibe comandos por HTTPS; no usa long polling |

### Frontend: Vercel

El proyecto Vercel central-7ykr sirve product-analyzer/frontend. El archivo api/[...path].js reenvía las solicitudes al origen HTTPS definido en CENTRAL_API_URL. Configura esa variable en Preview y Production con la URL del servicio central-api de Cloud Run. Las rutas /api/v1/* se conservan y las rutas heredadas /api/* se normalizan a /api/v1/*.

### Backend: Google Cloud Run

La API FastAPI se construye desde product-analyzer/app/Dockerfile y se despliega como servicio stateless central-api. DATABASE_URL apunta directamente a Neon, con sslmode=require y sin -pooler. Las credenciales y claves de integraciones se leen desde Secret Manager. La API no ejecuta ciclos de worker, entrega de notificaciones ni polling de Telegram dentro del proceso web.

### Worker y notificaciones

El contenedor usa product-analyzer/app/job_runner.py como punto de entrada de trabajos finitos. Cloud Scheduler inicia central-pipeline cada 15 minutos y central-notifications cada minuto. Los trabajos adquieren bloqueos advisory en PostgreSQL para evitar ejecuciones simultáneas duplicadas. No se necesita mantener un proceso worker encendido.

### Telegram

El bot usa el endpoint /api/v1/telegram/webhook de la API. El despliegue configura setWebhook con TELEGRAM_WEBHOOK_SECRET y el token almacenado en Secret Manager. El endpoint valida la cabecera de Telegram y restringe los mensajes al chat configurado. El modo long polling queda deshabilitado por defecto para evitar que una instancia elimine accidentalmente el webhook.

### Secretos e identidad

Terraform en infra/gcp provisiona Artifact Registry, cuentas de servicio, Secret Manager y Workload Identity Federation. GitHub Actions despliega desde main sin claves JSON permanentes. No se guardan secretos en el repositorio.

## Flujo de despliegue

1. Ejecutar Central CI y CodeQL; no aceptar cambios con checks pendientes o fallidos.
2. Provisionar una sola vez los recursos de Google Cloud con infra/gcp.
3. Cargar las credenciales requeridas en Secret Manager y definir las variables de GitHub Actions descritas en infra/gcp/README.md.
4. Al integrar cambios en main, deploy-cloud-run.yml construye la imagen, despliega API y jobs, actualiza Cloud Scheduler y configura Telegram.
5. Copiar la URL de Cloud Run a CENTRAL_API_URL en Vercel Preview y Production y volver a desplegar el frontend.
6. Validar /api/v1/health, inicio de sesión, catálogo, pedidos, webhook de Telegram y ejecuciones de los dos jobs.

## GitHub Actions y validación

Central CI valida el frontend, compila Python, ejecuta las pruebas unitarias y construye la imagen Docker. CodeQL realiza el análisis de seguridad. deploy-cloud-run.yml solo despliega desde main y requiere las variables de infraestructura y referencias a Secret Manager.

Un deployment READY no demuestra por sí solo que la aplicación funcione. La migración se considera terminada cuando la API conecta a Neon, Vercel la consume sin un proxy externo, Telegram procesa mensajes por webhook y ambos jobs completan ejecuciones correctas. Las tablas operativas de Neon estaban vacías en la comprobación anterior; no se han importado registros históricos.
 
## Importación de un producto con datos reales

Desde el panel o un CLI autorizado se pueden aportar título, categoría, precio, moneda, imagen principal, galería, descripción y métricas solo cuando la fuente las confirma. Para importación CLI se usan `scripts/importar-url-central.py` y `scripts/importar-lote-central.py`; primero validar lotes con `--dry-run`. El endpoint autenticado es `/api/v1/products/import-cli` y su variante batch.

Si solo se entrega una URL, Central guarda el registro como incompleto y lo deja fuera de las publicaciones. El sistema no debe rellenarlo con una imagen por defecto, precio estimado, calificación ficticia ni un título promocional genérico.

## Desarrollo local

Desde la carpeta `product-analyzer`, copiar `.env.example` a `.env` y ejecutar `docker compose up -d --build`. Las direcciones locales y servicios definidos por Compose se documentan en `product-analyzer/README.md`. No guardar `.env` en Git.

## Documentos técnicos

- `docs/ARQUITECTURA-URL-FIRST.md`: principios URL-first, respaldo opcional de API y flujo de importación.
- `docs/OPERACION-CENTRAL.md`: URLs de producción, endpoints, diagnóstico y recuperación.
- `product-analyzer/README.md`: funcionamiento de API, worker, tienda, Telegram, base de datos y despliegue.