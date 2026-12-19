variable "subscription_id" {
  type        = string
  description = "Subscription that holds the identities (azurerm v4 requires it explicitly)."
}

variable "location" {
  type        = string
  description = "Region for the identities."
}

variable "resource_group_name" {
  type        = string
  description = "Existing resource group that holds the CI identities (not the workload resource groups)."
}

variable "name_prefix" {
  type        = string
  description = "Prefix for identity names, e.g. <project>."
}

variable "issuer" {
  type        = string
  default     = "https://token.actions.githubusercontent.com"
  description = "OIDC issuer of the CI system."
}

variable "audience" {
  type        = string
  default     = "api://AzureADTokenExchange"
  description = "Audience the CI job requests its token for."
}

variable "repository" {
  type        = string
  description = "<org>/<repo>. Exact; no wildcards."
}

variable "environments" {
  description = <<-EOT
    One identity per environment, each with ONE federated credential bound to the CI environment of
    the same name, and role assignments at the narrowest scope that works (a resource group, not the
    subscription). Example:
      { prod = { scope = "/subscriptions/<id>/resourceGroups/<rg-prod>", roles = ["Contributor"] } }
  EOT
  type = map(object({
    scope = string
    roles = list(string)
  }))
}

variable "plan_scopes" {
  type        = list(string)
  description = "Scopes the read-only plan identity may read (Reader), one per environment."
}

variable "tags" {
  type        = map(string)
  description = "owner, environment, cost-center at minimum."
}

variable "state_container_scope" {
  type        = string
  default     = ""
  description = "Resource ID of the state blob container (from tf-bootstrap). Plan gets Blob Data Reader, deploy gets Blob Data Contributor. Empty = skip."
}
