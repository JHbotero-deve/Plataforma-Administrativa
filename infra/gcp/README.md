# Central en Google Cloud Run

Esta configuración sustituye los procesos alojados anteriormente en otras plataformas. La arquitectura objetivo es:

- **Vercel:** frontend estático y proxy Edge para todas las rutas /api/*.
- **Cloud Run Service:** API FastAPI sin procesos en segundo plano permanentes.
- **Cloud Run Jobs:** pipeline del catálogo cada 15 minutos y entrega de notificaciones cada minuto.
- **Cloud Scheduler:** ejecuta los dos jobs con identidad de servicio y OAuth.
- **Neon:** PostgreSQL de producción, usando DATABASE_URL con endpoint directo y TLS.
- **Telegram:** webhook HTTPS hacia la API; no se inicia un proceso de long polling.

## 1. Preparar Google Cloud

Se necesita un proyecto de Google Cloud con facturación habilitada y permisos para habilitar APIs, crear cuentas de servicio, IAM, Artifact Registry, Secret Manager, Cloud Run y Cloud Scheduler.

Copia el ejemplo y asigna el ID real del proyecto:

    cp infra/gcp/terraform.tfvars.example infra/gcp/terraform.tfvars

Antes de crear recursos, comprueba el estado de facturación del proyecto existente:

    gcloud billing projects describe amplified-hull-517705-t5 --format="value(billingEnabled)"

Si devuelve false, detente. No habilites facturación ni vincules una cuenta de pago sin autorización expresa. Antes de aplicar Terraform, revisa los precios vigentes de Cloud Run, Artifact Registry, Secret Manager y Cloud Scheduler y configura un presupuesto/alertas de facturación en Google Cloud.

Autentícate localmente con Google Cloud y valida el plan:

    gcloud auth application-default login
    terraform -chdir=infra/gcp init
    terraform -chdir=infra/gcp validate
    terraform -chdir=infra/gcp plan
    terraform -chdir=infra/gcp apply

Terraform crea Artifact Registry, las cuentas de servicio, Workload Identity Federation para GitHub Actions y los contenedores de secretos. No crea versiones de secretos ni despliega la aplicación.

## 2. Cargar secretos

Añade versiones a Secret Manager desde un entorno seguro. No guardes los valores en Git, archivos Terraform, incidencias ni conversaciones.

Secretos mínimos:

| ID en Secret Manager | Variable de aplicación |
|---|---|
| central-database-url | DATABASE_URL |
| central-admin-email | CENTRAL_ADMIN_EMAIL |
| central-admin-password | CENTRAL_ADMIN_PASSWORD |
| central-auth-secret | CENTRAL_AUTH_SECRET |
| central-ingest-api-key | CENTRAL_INGEST_API_KEY |
| telegram-bot-token | TELEGRAM_BOT_TOKEN |
| telegram-chat-id | TELEGRAM_CHAT_ID |
| telegram-webhook-secret | TELEGRAM_WEBHOOK_SECRET |

Ejemplo para cargar un secreto desde una variable local, sin escribir su valor en el comando:

    printf %s "$DATABASE_URL" | gcloud secrets versions add central-database-url --data-file=- --project "$GCP_PROJECT_ID"

Repite el proceso para los demás secretos. El endpoint de Neon debe ser directo, no usar -pooler, y exigir TLS (sslmode=require). Añade a Terraform secret_names y a CENTRAL_RUNTIME_SECRETS cualquier credencial opcional de Amazon, AliExpress, Wompi, TikTok o correo que la instalación utilice.

## 3. Configurar GitHub Actions

En Settings → Secrets and variables → Actions → Variables del repositorio, crea estas variables con los outputs de Terraform:

- GCP_PROJECT_ID
- GCP_REGION
- GCP_WIF_PROVIDER
- GCP_DEPLOYER_SERVICE_ACCOUNT

Crea también CENTRAL_RUNTIME_SECRETS con el mapa de variables a secretos. Ejemplo:

    DATABASE_URL=central-database-url:latest,CENTRAL_ADMIN_EMAIL=central-admin-email:latest,CENTRAL_ADMIN_PASSWORD=central-admin-password:latest,CENTRAL_AUTH_SECRET=central-auth-secret:latest,CENTRAL_INGEST_API_KEY=central-ingest-api-key:latest,TELEGRAM_BOT_TOKEN=telegram-bot-token:latest,TELEGRAM_CHAT_ID=telegram-chat-id:latest,TELEGRAM_WEBHOOK_SECRET=telegram-webhook-secret:latest

No incluyas valores secretos en esta variable; solo referencias a Secret Manager.

El workflow .github/workflows/deploy-cloud-run.yml construye y publica la imagen, despliega la API y los dos jobs, actualiza los horarios y configura el webhook de Telegram. Solo despliega desde main.

## 4. Conectar Vercel

Después del primer despliegue, el workflow imprime la URL HTTPS de Cloud Run. En el proyecto Vercel central-7ykr, configura CENTRAL_API_URL con ese origen HTTPS, sin rutas ni barra final, tanto en Production como en Preview. Después vuelve a desplegar el frontend.

El archivo product-analyzer/frontend/api/[...path].js reenvía los métodos, cabeceras, cookies, query strings y cuerpos al backend. Las rutas antiguas /api/* se normalizan a /api/v1/*. El frontend ya no contiene una URL de otra plataforma.

## 5. Operación y validación

- API: GET /api/v1/health debe responder status=ok y database=ok.
- Telegram: el workflow registra /api/v1/telegram/webhook con el secreto de cabecera. La API acepta únicamente el chat configurado.
- Pipeline: Cloud Scheduler ejecuta central-pipeline cada 15 minutos.
- Notificaciones: Cloud Scheduler ejecuta central-notifications cada minuto.
- Los jobs usan bloqueos advisory de PostgreSQL para impedir ejecuciones duplicadas.
- La API no inicia polling de Telegram ni ciclos de worker/notificaciones al arrancar.
- Verifica en Cloud Run y Cloud Scheduler las ejecuciones y logs; no basta con que el deployment figure como listo.

## 6. Datos y corte

Neon sigue siendo la base de datos de producción. El despliegue no copia registros históricos desde la antigua base de datos; la comprobación anterior encontró tablas operativas vacías en Neon. No borres ningún almacenamiento anterior hasta que se decida si se requiere recuperar esos datos.

El corte de tráfico solo se considera terminado cuando CENTRAL_API_URL apunta a Cloud Run, la API responde desde Vercel, Telegram entrega y recibe mensajes, ambos jobs ejecutan correctamente y las pruebas de datos pasan.
