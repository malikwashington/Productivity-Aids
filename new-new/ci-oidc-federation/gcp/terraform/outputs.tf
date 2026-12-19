output "workload_identity_provider" {
  value       = google_iam_workload_identity_pool_provider.ci.name
  description = "Full provider resource name for create-cred-config."
}

output "plan_service_account" {
  value = google_service_account.plan.email
}

output "apply_service_account" {
  value = google_service_account.apply.email
}
