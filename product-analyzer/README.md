# Central — Product Analyzer

Esta carpeta contiene la API, el worker y la aplicación frontend de Central.

## Componentes

- `app/`: API FastAPI, lógica de catálogo, autenticación, publicaciones, pedidos, pagos y worker.
- `frontend/`: panel administrativo, tienda, fichas, estilos, service worker y showcase de audífonos.
- `headphones/`: aplicación fuente del showcase 3D en React/Vite. Su salida compilada se publica en `frontend/headphones/`.
- `tests/`: pruebas unitarias y de regresión.
- `../docs/OPERACION-CENTRAL.md`: URLs de producción, endpoints, diagnóstico y recuperación.

## Experiencia de producto

La guía visual aprobada contempla un hero de producto grande, tienda por categorías y tarjetas con perspectiva 3D, profundidad e interacción de luz. Las referencias contemplan audífonos, zapatos, camisetas y portátiles, con variaciones de color y fondos. La tienda incluye catálogo, detalle, galería, carrito y checkout para productos propios.

La implementación existente de `frontend/tienda.html` incorpora tarjetas con interacción de perspectiva; los productos pueden activar `model-viewer` cuando `model_url` apunta a un modelo GLB/GLTF válido. Sin modelo se conserva la imagen real. El showcase de audífonos se sirve en `/headphones/`. No se simulan modelos ni se rellenan fichas con datos inventados.

Este README conserva las decisiones de diseño como especificación persistente. No sustituye el archivo fuente de Figma ni significa que sus frames se hayan sincronizado automáticamente.

## Flujo de datos

1. Panel administrativo, Telegram o CLI envían una URL y los metadatos disponibles.
2. La API valida URL, categoría, moneda, precio e imágenes HTTP/HTTPS.
3. El catálogo se almacena en PostgreSQL y conserva la fuente y los datos suministrados.
4. La capa de análisis puntúa solo productos con título, precio, moneda, imagen y categoría completos y verificados, independientemente de que cada campo proceda de la página pública, del respaldo oficial admitido o de datos manuales.
5. La publicación comercial exige los datos reales y las reglas de precio, descuento y margen.
6. La tienda consulta publicaciones y secciones; no muestra registros incompletos como si fueran productos listos para comprar.

## Integridad del catálogo

Los campos que no se recibieron se mantienen vacíos. Un registro URL-only puede tener un identificador técnico y un título interno de referencia, pero no se presenta como nombre comercial ni se publica. No se permiten valores de respaldo para precio, imagen, reseñas, calificación o ventas.

La URL es la entrada principal y la página pública se consulta primero. El enriquecedor extrae metadatos HTML/Open Graph/JSON-LD y resuelve enlaces cortos validando cada redirección. Si faltan campos esenciales, puede usar como respaldo una API oficial de detalle del mismo producto cuando exista una integración implementada y esté configurada; actualmente existe ese respaldo para AliExpress. La API es opcional: no se exige para importar, no sustituye la URL y su ausencia o fallo no detiene el proceso. Si ninguna fuente entrega los datos requeridos, el producto queda parcial y se informan los campos faltantes. No se evaden login, CAPTCHA ni controles de acceso.

## Despliegue frontend — Vercel

El proyecto central-7ykr sirve product-analyzer/frontend. El proxy Edge product-analyzer/frontend/api/[...path].js reenvía todas las rutas API a CENTRAL_API_URL. Esta variable debe contener el origen HTTPS del servicio central-api de Cloud Run, tanto en Preview como en Production.

## Despliegue backend — Google Cloud Run

La API FastAPI se ejecuta como servicio stateless central-api. Se construye con product-analyzer/app/Dockerfile y conecta a Neon mediante DATABASE_URL directa, sin -pooler y con sslmode=require. Los secretos se suministran desde Secret Manager.

El worker se ejecuta como Cloud Run Jobs mediante job_runner.py. Cloud Scheduler programa el pipeline cada 15 minutos y el envío de notificaciones cada minuto. Cada job usa un bloqueo advisory para evitar ejecuciones simultáneas. No se mantiene un worker permanente.

Telegram recibe actualizaciones por el endpoint /api/v1/telegram/webhook. El workflow configura el webhook usando el token y el secreto almacenados en Secret Manager. El proceso de long polling queda deshabilitado por defecto.

La infraestructura base se define en infra/gcp. Ejecuta Terraform una sola vez, carga las versiones de secretos y configura las variables del repositorio que requiere deploy-cloud-run.yml. El workflow despliega únicamente desde main. Los pasos completos están en infra/gcp/README.md.

## Validación de producción

- GET /api/v1/health debe devolver status=ok y database=ok.
- El frontend debe llamar a la API mediante CENTRAL_API_URL y no debe contener URLs de alojamiento antiguas.
- El login administrativo debe funcionar desde el dominio de Vercel.
- Telegram debe aceptar únicamente el chat configurado y procesar mensajes mediante webhook.
- central-pipeline debe completar una ejecución programada cada 15 minutos.
- central-notifications debe completar una ejecución programada cada minuto.
- Revisar logs de Cloud Run, Cloud Run Jobs y Cloud Scheduler.
- Las tablas operativas de Neon estaban vacías en la comprobación anterior; el despliegue no importa datos históricos.

## Desarrollo local

Desde esta carpeta, el Compose del proyecto levanta los servicios definidos en `docker-compose.yml`. Configura `.env` a partir de `.env.example`; no incluyas claves reales en Git.

## Pruebas

Desde la raíz del repositorio, el workflow `Central CI` compila el frontend, construye el showcase Headphones, compila Python, ejecuta las pruebas unitarias de `tests/` y construye la imagen Docker del backend. Ejecuta los mismos comandos del workflow antes de un cambio de arquitectura.