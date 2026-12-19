output "name" {
  description = "Convention name with '-' separators: {org}-{app}-{env}-{region}-{component}-{nn}."
  value       = local.name
}

output "name_compact" {
  description = "Same name without separators, for kinds that allow only alphanumerics (check vendor length limits)."
  value       = local.name_compact
}

output "name_snake" {
  description = "Same name with '_' separators."
  value       = local.name_snake
}

output "default_tags" {
  description = "Required tags (+ extra_tags) for AWS default_tags / Azure tags."
  value       = local.default_tags
  precondition {
    condition     = local.is_prod || var.expires != null
    error_message = "expires is required outside production environments."
  }
}

output "labels" {
  description = "default_tags sanitised to GCP label rules."
  value       = local.labels
  precondition {
    condition     = local.is_prod || var.expires != null
    error_message = "expires is required outside production environments."
  }
}
