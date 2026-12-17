variable "project_id" {
  description = "Google Cloud project ID with billing enabled."
  type        = string
}

variable "region" {
  description = "Region shared by Cloud Run, Artifact Registry and Cloud Scheduler."
  type        = string
  default     = "us-east1"
}

variable "github_repository" {
  description = "Repository allowed to deploy from its main branch."
  type        = string
  default     = "JHbotero-deve/Plataforma-Administrativa"
}

variable "secret_names" {
  description = "Secret Manager secret IDs used by Central."
  type        = list(string)
  default = [
    "central-database-url",
    "central-admin-email",
    "central-admin-password",
    "central-auth-secret",
    "central-ingest-api-key",
    "telegram-bot-token",
    "telegram-chat-id",
    "telegram-webhook-secret",
  ]
}
