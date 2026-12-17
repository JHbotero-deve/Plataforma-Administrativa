output "artifact_registry" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/central"
}

output "workload_identity_provider" {
  value = google_iam_workload_identity_pool_provider.github.name
}

output "github_deployer_service_account" {
  value = google_service_account.deployer.email
}

output "runtime_service_account" {
  value = google_service_account.runtime.email
}

output "scheduler_service_account" {
  value = google_service_account.scheduler.email
}

output "secret_ids" {
  value = sort(var.secret_names)
}
