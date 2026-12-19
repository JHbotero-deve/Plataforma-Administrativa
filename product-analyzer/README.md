# Central — Product Analyzer

Esta carpeta contiene la API, el worker y la aplicación frontend de Central.

## Componentes

- `app/`: API FastAPI, lógica de catálogo, autenticación, publicaciones y worker.
- `frontend/`: panel administrativo, tienda, fichas, estilos, service worker y showcase de audífonos.
- `headphones/`: aplicación fuente del showcase 3D en React/Vite. Su salida compilada se publica en `frontend/headphones/`.
- `tests/`: pruebas unitarias y de regresión.
- `../docs/OPERACION-CENTRAL.md`: URLs de producción, endpoints, diagnóstico y recuperación.

## Experiencia de producto

La guía visual aprobada contempla un hero de producto grande, tienda por categorías y tarjetas con perspectiva 3D, profundidad e interacción de luz. Las referencias contemplan audífonos, zapatos, camisetas y portátiles, con variaciones de color y fondos. La tienda incluye catálogo, fichas de detalle, galerías y enlaces directos a las publicaciones originales. No contiene carrito ni checkout.

La implementación existente de `frontend/tienda.html` incorpora tarjetas con interacción de perspectiva; los productos pueden activar `model-viewer` cuando `model_url` apunta a un modelo GLB/GLTF válido. Sin modelo se conserva la imagen real. El showcase de audífonos se sirve en `/headphones/`. No se simulan modelos ni se rellenan fichas con datos inventados.

Este README conserva las decisiones de diseño como especificación persistente. No sustituye el archivo fuente de Figma ni significa que sus frames se hayan sincronizado automáticamente.

## Flujo de datos

1. Panel administrativo, Telegram o CLI envían una URL y los metadatos disponibles.
2. La API valida URL, categoría, moneda, precio e imágenes HTTP/HTTPS.
3. El catálogo se almacena en PostgreSQL y conserva la fuente y los datos suministrados.
4. La capa de análisis puntúa solo productos con título, precio, moneda, imagen y categoría completos y verificados, independientemente de que cada campo proceda de la página pública, del respaldo oficial admitido o de datos manuales.
5. La publicación exige datos reales y un descuento verificable mínimo del 40% respecto al precio anterior.
6. La tienda consulta publicaciones y secciones; no muestra registros incompletos como si fueran productos listos para comprar.

## Integridad del catálogo

Los campos que no se recibieron se mantienen vacíos. Un registro URL-only puede tener un identificador técnico y un título interno de referencia, pero no se presenta como nombre comercial ni se publica. No se permiten valores de respaldo para precio, imagen, reseñas, calificación o ventas.

La URL es la entrada principal y la página pública se consulta primero. El enriquecedor extrae metadatos HTML/Open Graph/JSON-LD y resuelve enlaces cortos validando cada redirección. Si faltan campos esenciales, puede usar como respaldo una API oficial de detalle del mismo producto cuando exista una integración implementada y esté configurada; actualmente existe ese respaldo para AliExpress. La API es opcional: no se exige para importar, no sustituye la URL y su ausencia o fallo no detiene el proceso. Si ninguna fuente entrega los datos requeridos, el producto queda parcial y se informan los campos faltantes. No se evaden login, CAPTCHA ni controles de acceso.

## Despliegue — Vercel + Neon

El proyecto Vercel `central-7ykr` se configura con raíz en el repositorio y framework Services. El archivo raíz `vercel.json` define dos servicios: frontend estático desde `frontend/` y API FastAPI desde `app/`. Las rutas `/api/*` llegan directamente a FastAPI en el mismo dominio; no hay proxy externo ni URL de backend independiente.

El mismo archivo declara el Daemon `central-worker`, construido con `app/Dockerfile` y ejecutado con `python -u vercel_worker.py`. Mantiene una instancia en `iad1`, reintenta la conexión a Neon y recupera el procesamiento tras reinicios. El pipeline corre cada 15 minutos y las notificaciones pendientes cada minuto. Los trabajos usan bloqueos advisory en PostgreSQL para evitar ejecuciones simultáneas.

Neon es la única base de datos. La API usa `DATABASE_URL` para consultas y el worker/migraciones prefieren `DATABASE_URL_UNPOOLED` para conexiones directas con TLS. Los secretos de administración, autenticación, Telegram, Amazon y AliExpress se configuran en Vercel según las integraciones habilitadas; no se guardan en el repositorio.

Telegram utiliza el webhook `/api/v1/telegram/webhook` del backend FastAPI. El endpoint valida el secreto de Telegram, restringe el chat autorizado y registra idempotencia en Neon. No se ejecuta long polling.

Vercel Services y Daemons son funciones beta de Vercel; Daemons puede generar consumo por CPU y memoria. El proyecto conectado está actualmente en Hobby, que solo permite uso personal/no comercial. Para producción comercial debe revisarse el cambio a Pro y el presupuesto antes de habilitar el Daemon. No se cambia el plan ni se inicia gasto automáticamente.

## Validación

- `GET /api/v1/health` debe devolver `status=ok` y `database=ok`.
- El frontend debe resolver `/api/v1/*` mediante el servicio FastAPI del mismo proyecto Vercel.
- El login administrativo debe funcionar desde el dominio de Vercel.
- El catálogo administrativo debe listar todos los productos activos de Amazon y AliExpress, incluso los que aún no están publicados.
- Solo deben aparecer en la tienda productos con descuento real verificado igual o superior al 40%.
- La administración debe permitir publicar, retirar, reordenar y consultar los productos y registrar comisiones afiliadas confirmadas.
- Telegram debe aceptar únicamente el chat configurado y procesar mensajes mediante webhook.
- El Daemon debe ejecutar el pipeline cada 15 minutos y las notificaciones cada minuto.
- El worker debe recuperarse tras reinicios sin duplicar ejecuciones gracias a los bloqueos advisory.
- Las tablas operativas de Neon estaban vacías en la comprobación anterior; el despliegue no importa datos históricos.

## Desarrollo local

Desde esta carpeta, el Compose del proyecto levanta los servicios definidos en `docker-compose.yml`. Configura `.env` a partir de `.env.example`; no incluyas claves reales en Git.

## Pruebas

Desde la raíz del repositorio, el workflow `Central CI` compila el frontend, construye el showcase Headphones, compila Python, ejecuta las pruebas unitarias de `tests/` y construye la imagen Docker del backend. Ejecuta los mismos comandos del workflow antes de un cambio de arquitectura.